# blood-ble

A Bluetooth Low Energy central library for [Blood](https://blood-lang.org/). It runs on Linux with BlueZ.

This is an early version. It can scan, connect and disconnect, list GATT services, read and write characteristics and descriptors, and receive notifications and indications. It leaves pairing to the system. The [roadmap](docs/roadmap.md) lists known gaps, and [hardware testing](docs/hardware-testing.md) says what has been tried on real devices. Blood itself is pre-alpha, so expect breaking changes.

To add it to a project, see [Install](docs/install.md).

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

Run `blood run --dev writes.main` to try the [simulator example](examples/writes/main.blood) without hardware. Tests can inspect accepted writes with `ble.testing.Control.take_writes()` and inject a failure with `ble.testing.Control.fail_next_write(error)`.

### Subscribe to a characteristic

To receive notifications or indications, subscribe and take values as they arrive:

```blood
let stream = session.subscribe(id, 64, std.time.seconds(10))?
defer stream.close()
while true {
    match try stream.next(std.time.seconds(30)) {
        .Ok(value) => handle(value)
        .Err(.TimedOut) => {}                     // Nothing arrived. Keep waiting.
        .Err(.Overflow { lost }) => resync(lost)  // The 64-value buffer filled up.
        .Err(error) => fail error
    }
}
```

Several tasks can use the library at once. Cancelling a task's scope ends its call with `Cancelled`.

A session ends if the device disconnects, and its ids then fail with `StaleHandle`, even after a reconnect. The library never pairs a device. If a characteristic needs encryption and the device is not paired, BlueZ may not answer a read and may drop the link. Pair the device with your system's Bluetooth settings first.

## Packages

| Package | Purpose |
| --- | --- |
| [`ble`](ble/) | The API, types and errors. Pure Blood. |
| [`ble.bluez`](ble/bluez/) | The Linux backend. Calls BlueZ through libsystemd's sd-bus. |
| [`ble.testing`](ble/testing/) | Simulated peripherals for tests without hardware. |

Your code asks for `needs { ble.Central }`. The program's `main` picks the backend with `provide { ble.bluez.Live }`, and a test uses `provide { std.sys.Clock.Fixed, ble.testing.Sim(peripherals) }`.

A program that uses the Linux backend lists `.Clock` and `.Net` in its own `caps` and allows the C calls:

```blood
Dep { name: "ble.bluez", caps: [.Clock, .Net], allow_ffi: true }
```

Blood requires `.Net` to wait on the D-Bus socket. The library makes no network connections.

## Try the examples

You need Linux on x86-64 or arm64, BlueZ, libsystemd, Clang 16 or newer and [Blood 0.0.28](https://github.com/anomalyco/blood/releases/tag/v0.0.28). Arm64 has been tested only in emulation, without Bluetooth hardware. Connect a peripheral that has the standard Battery Service, then run:

```sh
blood run --dev battery.main                       # the only connected device with a battery
blood run --dev battery.main -- C0:00:00:00:00:01  # a device by address or name
```

Two more examples scan for devices themselves:

```sh
blood run --dev nearby.main                        # list devices that advertise nearby
blood run --dev follow.main -- C0:00:00:00:00:01   # connect, print battery changes, reconnect
```

`--dev` avoids an optimizer bug in Clang 23.1.0 to 23.1.6. See [upstream limitations](docs/upstream.md) before making a release build.

## Develop

`tools/check.sh` runs every check that needs no Bluetooth hardware. [AGENTS.md](AGENTS.md) has the repository rules, [DESIGN.md](DESIGN.md) explains the architecture, and [hardware testing](docs/hardware-testing.md) covers real devices. [`tests/bluez`](tests/bluez/README.md) runs the hardware suite against other BlueZ versions on a throwaway virtual machine.

## License

[MIT](LICENSE). `ble.bluez` links dynamically to the system's libsystemd, which is LGPL-2.1-or-later. This repository contains no third-party code.

The tests of `ble.bluez` use [`verify`](https://github.com/anomalyco/blood/tree/v0.0.28/pkg/verify) from the Blood repository, which is MIT licensed (Copyright (c) 2026 Anomaly). `package.lock` pins it. Programs that add these packages from Git do not download it. The hardware tests run [MicroPython](https://micropython.org/) (MIT) on the board and use pyserial (BSD-3-Clause). The [tests with a virtual radio](tests/bluez/README.md) use [Bumble](https://github.com/google/bumble) (Apache-2.0) and BlueZ's `btvirt` (GPL-2.0-or-later) as separate programs. None of these is included here.
