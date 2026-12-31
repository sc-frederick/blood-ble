# blood-ble

A Bluetooth Low Energy central library for [Blood](https://blood-lang.org/). It runs on Linux with BlueZ.

It can scan, connect and disconnect, list GATT services, read and write characteristics and descriptors, and receive notifications and indications. It leaves pairing to the system.

- **Test without hardware.** Your code asks for `ble.Central`. The program gives it BlueZ, and a test gives it simulated peripherals.
- **Nothing is left open.** The compiler rejects code that can forget to close a session, scan or subscription.
- **No stale data.** After a reconnect, ids from the old connection fail. A read never returns a value from a later connection.

This is an early version, and Blood itself is pre-alpha, so expect breaking changes. The [roadmap](docs/roadmap.md) lists known gaps, and [hardware testing](docs/hardware-testing.md) says what has been tried on real devices.

To add it to a project, see [Install](docs/install.md). To try it first, see [the examples](#try-the-examples).

## Use it

```blood
fn first_battery_level(device: ble.DeviceId) -> Option<u8> needs { ble.Central } fails { ble.Error } {
    let session = ble.attach(device, std.time.seconds(10))?
    defer session.close()
    let found = ble.find_characteristics(session.services()?, ble.uuid16(0x180f), ble.uuid16(0x2a19))
    if found.is_empty() { return .None }
    session.read(found[0].id, std.time.seconds(10))?.get_cloned(0)
}
```

### Find and connect to a device

```blood
let scan = ble.scan(ble.ScanFilter { services: [ble.uuid16(0x180f)] }, 32, std.time.seconds(10))?
defer scan.close()
let seen = scan.next(std.time.seconds(30))?
let session = ble.connect(seen.device, std.time.seconds(60))?
defer session.close()
```

Give `connect` a generous timeout. It includes service discovery, which took over 30 seconds on one commercial device. `connect` also joins a connection that already exists. If it fails, times out or is cancelled, it undoes the attempt. Closing the session leaves the device connected. `ble.disconnect` drops the link for every program that uses it.

The library does not reconnect by itself. `ble.Backoff` gives growing delays, and `error.is_transient()` tells you whether trying again can help. If BlueZ has forgotten the device, `connect` fails with `DeviceNotFound` and you need a new scan. [`follow`](examples/follow/main.blood) shows the whole loop.

### Write a characteristic

Choose one mode for each write. This example uses two different characteristics on a simulated peripheral.

```blood
session.write(loss, [1], .WithResponse, timeout)?
session.write(immediate, [2], .WithoutResponse, timeout)?
```

| Mode | Required property | What success tells you |
| --- | --- | --- |
| `.WithResponse` | `write` | The peripheral acknowledged the write. |
| `.WithoutResponse` | `write_without_response` | The backend accepted the command for delivery. The peripheral sends no acknowledgement. |

Use a positive timeout for either mode. The library rejects unsupported modes with `Unsupported`. An attribute value can hold up to 512 bytes. Commands must also fit within `properties.max_write_without_response`, which defaults to 20 bytes when BlueZ omits the MTU. The peripheral may impose a smaller limit. An invalid size can produce `InvalidValueLength`.

**A failed wait can still leave the device changed.** After a timeout, cancellation or lost connection, check the device state if possible before deciding whether to repeat a write. The library never retries it automatically.

The [`writes`](examples/writes/main.blood) example does this without hardware. Tests can inspect accepted writes with `ble.testing.Control.take_writes()` and inject a failure with `ble.testing.Control.fail_next_write(error)`.

### Subscribe to a characteristic

To receive notifications or indications, subscribe and take values as they arrive:

```blood
let stream = session.subscribe(id, 64, std.time.seconds(10))?
defer stream.close()
while true {
    let value = stream.next(std.time.seconds(30)) catch {
        ble.Error.TimedOut => continue                             // Nothing arrived. Keep waiting.
        ble.Error.Overflow { lost } => { resync(lost); continue }  // The 64-value buffer filled up.
        e => fail e
    }
    handle(value)
}
```

### Use several tasks

Sessions and subscriptions belong to the task that opened them. Give other tasks their ids, which can be copied:

```blood
let values = stream.id()
let (answer, sent) = scope {
    let waiting = fork { try ble.Central.next(values, std.time.seconds(30)) }
    let sent = try session.write(command, [1], .WithResponse, std.time.seconds(5))
    (waiting.join_ok(), sent)
}
sent?
handle(answer?)
```

Cancelling a task's scope ends its call with `Cancelled`.

Use `fork` for calls that should wait at the same time. `std.tasks.par_map` runs only a few at once on a machine with few cores.

### Handle errors

Every operation fails with `ble.Error`. Match on the cases you can handle and show `error.message()` for the rest. If the device answers with an error code of its own, you get `Rejected { code }`.

BlueZ can report `Rejected { code: 0x0e }` when the link drops or when the device returns the ATT code “Unlikely Error”. For this code, `is_transient()` returns true so you can try reconnecting. Check whether a write took effect before repeating it.

A session ends if the device disconnects, and its ids then fail with `StaleHandle`, even after a reconnect. The library never pairs a device. If a characteristic needs encryption and the device is not paired, BlueZ may not answer a read and may drop the link. Pair the device with your system's Bluetooth settings first.

## Packages

| Package | Purpose |
| --- | --- |
| [`ble`](ble/) | The API, types and errors. Pure Blood. |
| [`ble.bluez`](ble/bluez/) | The Linux backend. Calls BlueZ through libsystemd's sd-bus. |
| [`ble.testing`](ble/testing/) | Simulated peripherals for tests without hardware. |

Your code asks for `needs { ble.Central }`. The program's `main` picks the backend with `provide { ble.bluez.Live }`, and a test uses `provide { std.sys.Clock.Fixed, ble.testing.Sim(peripherals) }`.

A program that uses the Linux backend must approve what it needs. If the program lists its own `caps`, add `.Clock` and `.Net` there too.

```blood
Dep { name: "ble.bluez", caps: [.Clock, .Net], allow_ffi: true }
```

Blood requires `.Net` to wait on the D-Bus socket. The library makes no network connections.

## Try the examples

You need Linux on x86-64 or arm64, BlueZ, libsystemd, Clang 16 or newer and [Blood 0.0.28](https://github.com/anomalyco/blood/releases/tag/v0.0.28). On arm64, only the tests without Bluetooth hardware have been run. The first example uses a simulated peripheral:

```sh
git clone https://github.com/sc-frederick/blood-ble
cd blood-ble
blood run --dev writes.main
```

For the next one, connect a peripheral that has the standard Battery Service:

```sh
blood run --dev battery.main                       # the only connected device with a battery
blood run --dev battery.main -- C0:00:00:00:00:01  # a device by address or name
```

Two more scan for devices themselves:

```sh
blood run --dev nearby.main                        # list devices that advertise nearby
blood run --dev follow.main -- C0:00:00:00:00:01   # connect, print battery changes, reconnect
```

Run `blood map 'ble.*' --docs` to list the whole API. `--dev` avoids an optimizer bug in Clang 23.1.0 to 23.1.6. See [upstream limitations](docs/upstream.md) before making a release build.

## Develop

`tools/check.sh` runs every check that needs no Bluetooth hardware. [CONTRIBUTING.md](CONTRIBUTING.md) says how to send a change, [AGENTS.md](AGENTS.md) has the repository rules, [DESIGN.md](DESIGN.md) explains the architecture, and [hardware testing](docs/hardware-testing.md) covers real devices. [`tests/bluez`](tests/bluez/README.md) runs the hardware suite against other BlueZ versions on a throwaway virtual machine.

The hardware results come from runs on real devices.

## License

[MIT](LICENSE). `ble.bluez` links dynamically to the system's libsystemd, which is LGPL-2.1-or-later. This repository contains no third-party code.

The tests of `ble.bluez` use [`verify`](https://github.com/anomalyco/blood/tree/v0.0.28/pkg/verify) from the Blood repository, which is MIT licensed (Copyright (c) 2026 Anomaly). `package.lock` pins it. Programs that add these packages from Git do not download it. The hardware tests run [MicroPython](https://micropython.org/) (MIT) on the board and use pyserial (BSD-3-Clause). The [tests with a virtual radio](tests/bluez/README.md) use [Bumble](https://github.com/google/bumble) (Apache-2.0) and BlueZ's `btvirt` (GPL-2.0-or-later) as separate programs. The tests with a fake BlueZ use dbus-daemon (AFL-2.1 or GPL-2.0-or-later) and PyGObject (LGPL-2.1-or-later) from the system. None of these is included here.
