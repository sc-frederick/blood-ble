# Changelog

All three packages share one version and one tag. Before 1.0, a new minor version can break your code and a patch version does not.

## 0.1.0 (unreleased)

The first release. Tested with Blood 0.0.28 on Linux, with BlueZ 5.64 to 5.88. Only 5.88 has been tested with real devices.

- `ble`: scan, connect, disconnect, attach to an existing connection, list GATT attributes, read and write characteristics and descriptors, and receive notifications and indications. Every call has a deadline and can be cancelled.
- `ble.bluez`: the Linux backend, over BlueZ and libsystemd's sd-bus.
- `ble.testing`: simulated peripherals for tests without hardware.

It does not pair devices or act as a peripheral. The [roadmap](docs/roadmap.md#known-gaps) lists the known gaps.
