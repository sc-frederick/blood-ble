# Hardware testing

These steps only read from a device that is already connected.

1. Connect a paired peripheral that has the Battery Service.
2. In a second terminal, watch for side effects: `gdbus monitor --system --dest org.bluez`.
3. Run `blood build --dev battery.main -o out/battery && out/battery`.
4. Compare the result with `bluetoothctl info ADDRESS`, which shows BlueZ's own battery reading.
5. Check the monitor. A `Value` change on the Battery Level characteristic is expected. A change to `Connected`, `Paired` or `ServicesResolved` caused by the run is a bug.

Do not commit the output. It contains addresses and device names.

## Results

| Date | System | Peripheral | Result |
| --- | --- | --- | --- |
| 2026-12-30 | Arch Linux x86-64, BlueZ 5.88, systemd 262.2, Blood 0.0.28, `--dev` build | Commercial LE wearable, bonded | Three runs each read 100%, matching BlueZ. The monitor showed three `Value` changes and no connection changes. A Bluetooth Classic headset stayed connected. |
