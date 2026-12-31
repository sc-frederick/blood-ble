# Hardware testing

## Read a battery level

These steps only read from a device that is already connected.

1. Connect a paired peripheral that has the Battery Service.
2. In a second terminal, watch for side effects: `gdbus monitor --system --dest org.bluez`.
3. Run `blood build --dev battery.main -o out/battery && out/battery`.
4. Compare the result with `bluetoothctl info ADDRESS`, which shows BlueZ's own battery reading.
5. Check the monitor. A `Value` change on the Battery Level characteristic is expected. A change to `Connected`, `Paired` or `ServicesResolved` caused by the run is a bug.

Do not commit the output. It contains addresses and device names.

## Test link loss

This disconnects the peripheral. Get its owner's permission first.

1. Run `blood build --dev bus_probe.main -o out/bus_probe && out/bus_probe watch ADDRESS`. It reads three standard characteristics at once, then prints `ready` and reads the battery repeatedly for up to 60 seconds.
2. After `ready`, run `bluetoothctl disconnect ADDRESS`, then `bluetoothctl connect ADDRESS`.
3. Expect `StaleHandle` and `attached: false` after the loss, then `old id stale: true` and a battery level from the new session.
4. Check that the peripheral is connected and paired, and that other devices stayed connected.

## Test notifications

Subscribing writes the standard setting that turns a characteristic's notifications on, and closing turns it off. Get the owner's permission first. The probe uses the standard Battery Level and Heart Rate Measurement characteristics, and prints counts instead of values.

1. Start `gdbus monitor --system --dest org.bluez`.
2. Run `out/bus_probe listen ADDRESS`. It cancels a read, overlaps several, then listens for 20 seconds.
3. Check that the number of heart rate notifications matches the monitor's `Value` changes, and that `Notifying` returns to its earlier state.
4. To include link loss, run `out/bus_probe listen_loss ADDRESS`. Disconnect and reconnect the device after `ready`. Expect `StaleHandle`, then five notifications in a new session.

## Test writes

Use a dedicated test peripheral with a documented, reversible value. Get permission for the specific characteristic, payload and any restoration write first. The `writes.main` example uses the simulator, and the write probes target only the private fake BlueZ.

1. Record the starting state. Confirm which modes the characteristic advertises.
2. For each permitted mode, send one approved value with `session.write`. Verify the exact bytes and count at the peripheral. A successful command alone cannot confirm delivery.
3. If the call fails, inspect the peripheral before deciding what to do. Avoid automatically repeating a write.
4. Restore the initial state if authorized. Verify that other devices stayed connected. Keep any captures and identifiers out of the repository.

## Results

| Date | System | Peripheral | Result |
| --- | --- | --- | --- |
| 2026-12-30 | Arch Linux x86-64, BlueZ 5.88, systemd 262.2, Blood 0.0.28, `--dev` build | Commercial LE wearable, bonded | Three runs each read 100%, matching BlueZ. The monitor showed three `Value` changes and no connection changes. A Bluetooth Classic headset stayed connected. |
| 2026-12-30 | Same system, Clang 22.1.8 release build, with session signals | Same peripheral | Three runs each read 100%. The monitor showed three `Value` changes and no connection changes. |
| 2026-12-30 | Same system, `--dev` build, with cancellation and concurrency | Same peripheral | One link-loss run. Three simultaneous reads succeeded. After 13 more reads the peripheral was disconnected, and the next read failed with `StaleHandle`. After it reconnected, the old id still failed and a new session read 100%. The peripheral stayed paired, and the headset was connected before and after. |
| 2026-12-30 | Same system, `--dev` build, with notifications | Same peripheral | A cancelled read ended after 5 ms and the next read succeeded. Four overlapping reads of one characteristic succeeded. In 20 seconds, 23 heart rate notifications arrived, matching the monitor's 23 `Value` changes. The monitor showed no connection changes to paired devices, and `Notifying` returned to false. In a second run the stream ended with `StaleHandle` on a disconnect, and a new session received notifications after the reconnect. |

## Not yet tested on hardware

- Writes with and without response.
- Indications.
- Losing the link by going out of range. The runs above used an explicit disconnect. Shutting the peripheral in a metal box would test this without walking away.
- A Bluetooth daemon restart, which would drop every connected device.
