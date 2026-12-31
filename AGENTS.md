# Working on blood-ble

Read [DESIGN.md](DESIGN.md) first. For Blood itself, use `blood guide` and the skill in `~/.blood/toolchains/v0.0.28/share/skill/`.

## Commands

```sh
export PATH="$HOME/.blood/bin:$PATH"
blood test             # inner loop
tools/check.sh         # before every commit
tools/check.sh --release  # optimized builds, needs a safe Clang (docs/upstream.md)
```

`workspace.blood` pins the compiler. When you change the version, update `BLOOD_VERSION` in `.github/workflows/check.yml` and recheck every entry in [docs/upstream.md](docs/upstream.md).

## Boundaries

- `ble` has no platform code, host access or FFI.
- Only `ble/bluez/sd_bus.blood` calls C. Keep pointers and messages inside that file, and copy borrowed data before releasing its message.
- `ble/bluez/objects.blood` and `ble/bluez/signals.blood` are pure. Test BlueZ behavior there with fixtures when you can.
- A change to what `ble.Central` promises must reach `ble.bluez`, `ble.testing` and both test suites.
- Do not shell out to `bluetoothctl` or other tools from library code.
- Vendor-specific UUIDs, commands and protocols belong in applications.

## Independence

Write everything here from the Bluetooth specifications and the BlueZ, systemd and Blood documentation. Do not copy, translate or adapt code from other Bluetooth libraries, wearable projects or BlueZ's source. Record any new dependency and its license in the README.

## Hardware and privacy

- Follow [docs/hardware-testing.md](docs/hardware-testing.md). Never pair, unpair, disconnect, reset or write to a device without the owner's permission for that action.
- Run `tests/bluez/run.sh` only on a throwaway virtual machine. It takes over the machine's Bluetooth.
- Never commit real addresses, device names, serial numbers or captures. Use `C0:00:00:00:00:01` in examples.
- Say which of these a result comes from: unit tests, the simulator, the fake BlueZ, the real BlueZ with a virtual radio, or real hardware. Simulated results do not prove hardware behavior.

## Blood conventions

- Mark every item `pub` or `priv`. A `priv fn T.method` is visible only in its file, so share helpers between files as `priv` free functions.
- Declare `needs { Sys }` on functions that reach C. Only a program's entry can grant it.
- Document public items with `///`.
