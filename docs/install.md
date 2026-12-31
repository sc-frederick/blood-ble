# Install

Use blood-ble in your own Blood project. These steps were run in a new project on Ubuntu 24.04 x86-64 with Blood 0.0.28 and Clang 18.

## Requirements

- Linux with BlueZ, on x86-64 or arm64. See [the README](../README.md) for what has been tested.
- [Blood 0.0.28](https://github.com/anomalyco/blood/releases/tag/v0.0.28).
- Clang 16 or newer. Avoid 23.1.0 to 23.1.6 for release builds. See [upstream limitations](upstream.md).
- libsystemd with its development files. On Ubuntu and Debian: `sudo apt-get install clang libsystemd-dev`. On Arch they are part of `systemd-libs`.

Tests need libsystemd too if the project depends on `ble.bluez`, but never a Bluetooth adapter. A project that adds only `ble` and `ble.testing` does not need libsystemd.

## Add the packages

The repository holds three packages, so add each one by its path. Replace `OWNER` with the account that hosts this repository, and `v0.1.0` with the version you want. No version is tagged yet. Until one is, use a full commit hash in place of the tag.

```sh
blood new app
cd app
blood pkg add github:OWNER/blood-ble@v0.1.0 --path ble
blood pkg add github:OWNER/blood-ble@v0.1.0 --path ble/bluez --name ble.bluez --caps Clock,Net --allow-ffi
blood pkg add github:OWNER/blood-ble@v0.1.0 --path ble/testing --name ble.testing --caps Clock --test
```

`--name` is required for the last two, because the package name differs from the folder name. `--caps` and `--allow-ffi` approve what each package needs. The simulator uses a clock. The Linux backend uses a clock, waits on the D-Bus socket and calls libsystemd, but makes no network connections. If a later version needs more, `blood pkg add` lists it and changes nothing.

Commit `package.lock`. It pins each package to a commit and a content hash.

## Write a program

Replace `main.blood`:

```blood
namespace app

/// Reads the first Battery Level characteristic of a connected device.
pub fn battery_level(device: ble.DeviceId) -> Option<u8> needs { ble.Central } fails { ble.Error } {
    let session = ble.attach(device, std.time.seconds(10))?
    defer session.close()
    let found = ble.find_characteristics(session.services()?, ble.uuid16(0x180f), ble.uuid16(0x2a19))
    if found.is_empty() { return .None }
    session.read(found[0].id, std.time.seconds(10))?.get_cloned(0)
}

pub fn main() -> u8 {
    provide { std.sys.Host } {
        try {
            provide { ble.bluez.Live } {
                for device in ble.Central.devices()? {
                    if !device.link.is_attachable() { continue }
                    if battery_level(device.id)? is .Some(level) {
                        std.sys.Stdio.write_out("${device.address}: $level%\n")?
                    }
                }
            }
            0
        } catch {
            std.sys.IoError { .. } => 1
            e => { std.sys.Stdio.eprintln("app: $e"); 1 }
        }
    }
}
```

Test it against a simulated peripheral in `main_tests.blood`:

```blood
namespace app

test "reads a simulated battery" {
    let level = ble.testing.Characteristic { uuid: ble.uuid16(0x2a19), value: [57] }
    let battery = ble.testing.Service { uuid: ble.uuid16(0x180f), characteristics: [move level] }
    let sensor = ble.testing.Peripheral { address: "C0:00:00:00:00:01", services: [move battery] }
    provide { std.sys.Clock.Fixed, ble.testing.Sim([move sensor]) } {
        assert battery_level(ble.Central.devices()?[0].id)? == .Some(57)
    }
}
```

## Check and build

```sh
blood check
blood test
blood build --dev app.main -o app   # unoptimized
blood build app.main -o app         # optimized, needs a safe Clang
```

Running `./app` reads the battery level of every connected device that has one. This program does not pair, connect or disconnect anything.

## Use a local copy

To change the library alongside your project, clone it inside a workspace and list the packages as members:

```blood
Workspace { members: ["app", "blood-ble/ble", "blood-ble/ble/bluez", "blood-ble/ble/testing"], toolchain: "0.0.28" }
```

Put that in `workspace.blood` next to `app/` and `blood-ble/`. In `app/package.blood`, name the packages without a source:

```blood
Package {
    name: "app"
    entry: "app.main"
    deps: [Dep { name: "ble" }, Dep { name: "ble.bluez", caps: [.Clock, .Net], allow_ffi: true }]
    test_deps: [Dep { name: "ble.testing", caps: [.Clock] }]
}
```

Run `blood pkg lock` once, then `blood check` and `blood test`. The lock step downloads `verify`, a package from the Blood repository that the library's own tests use. Projects that add the packages from Git do not download it.

To fetch from a clone through a `file://` URL instead, set `BLOOD_PKG_ALLOW_LOCAL=1`. Blood otherwise refuses it, because `ble.bluez` and `ble.testing` depend on `ble` in the same repository.
