# blood-ble

A Bluetooth Low Energy central library for [Blood](https://blood-lang.org/). Linux with BlueZ is the first target.

This repository currently contains the [design and acceptance criteria](DESIGN.md). The first milestone is a read-only example that gets the battery level of a paired peripheral and leaves its existing connection intact.

## Planned packages

- `ble` exposes discovery, connection management and GATT operations.
- `ble.bluez` implements those operations over the Linux system bus.
- `ble.testing` simulates peripherals and connection failures without physical hardware.

Keep device-specific protocols in downstream applications. Use synthetic fixtures in this repository and keep local device captures private.

## License

[MIT](LICENSE)
