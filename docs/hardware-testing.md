# Hardware testing

## Read a battery level

These steps only read from a device that is already connected.

1. Connect a paired peripheral that has the Battery Service.
2. In a second terminal, watch for side effects: `gdbus monitor --system --dest org.bluez`.
3. Run `blood build --dev battery.main -o out/battery && out/battery`.
4. Compare the result with `bluetoothctl info ADDRESS`, which shows BlueZ's own battery reading.
5. Check the monitor. A `Value` change on the Battery Level characteristic is expected. A change to `Connected`, `Paired` or `ServicesResolved` caused by the run is a bug.

Do not commit the output. It contains addresses and device names.

## Test with the board

A test board covers most behavior without risk to anyone's device. [Its README](../tests/hardware/README.md) explains how to install and run it. `tests/hardware/run.py` checks scanning, reads, writes, descriptors, notifications, indications, refusals, link loss, connecting, cancellation, small packets, changed services and random addresses. It takes about three minutes.

## Test another device

The board's probe also works with any other device. It obeys one command per line, as listed in `tests/hardware/probe/main.blood`. Disconnecting, connecting and subscribing need the owner's permission. Subscribing writes the standard setting that turns a characteristic's notifications on.

1. Start `gdbus monitor --system --dest org.bluez` in a second terminal.
2. Run `blood build --dev hw_probe.main -o out/hw_probe && out/hw_probe ADDRESS`.
3. Enter `connect 60000`, then `read_kind UUID 10000` with a readable standard characteristic. `read_kind` does not print the value.
4. Enter `remember UUID`, `disconnect 15000` and `read_old`. Expect `StaleHandle`.
5. Enter `connect 60000` again. Check that a new read works.
6. Check that the device is still paired and that other devices stayed connected.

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
| 2026-12-30 and 31 | Same system, `--dev` build, with scanning and connecting | ESP32-C6 test board, not paired | The board suite passed three times with 105 checks, and once more after further changes with 115. This includes ten reconnects, 500 notifications in order, confirmed indications, 512-byte values, a burst of 100 commands and cancelled connections. Two other devices stayed connected. |
| 2026-12-31 | Same system and build | Same board, random address | Connecting, disconnecting and giving up an attempt all worked. These checks are part of the 115. |
| 2026-12-31 | Same system and build | The board | `follow` printed battery changes, survived a board reset and printed again after reconnecting. |
| 2026-12-31 | Same system and build | Commercial LE wearable, bonded | The battery level matched BlueZ. One cancelled read and four overlapping reads worked. 45 heart rate notifications arrived in 20 seconds. Three cycles of disconnect and reconnect, one through a scan, each ended the old ids and gave a working session. Reconnecting took 24 to 40 seconds, mostly BlueZ's service discovery. The device stayed paired and the headset stayed connected. |
| 2026-12-31 | Same system and build | The board and the wearable, during one restart of the Bluetooth service | A waiting notification call and a waiting scan ended with `StaleHandle` on both devices. The same programs then scanned, reconnected, read and received notifications. A call made while the service was stopping wrongly reported `TimedOut`. It now reports `Unavailable`, which has been tested only with the fake BlueZ. |
| 2026-12-31 | Same system and build, after the fixes for other BlueZ versions | The board | Two more full runs of 115 checks passed. In an earlier run one connection attempt timed out after 30 seconds, and the next nine then failed because BlueZ had forgotten the board. That step passed in all six repeats and every full run since, so the cause is unknown. |
| 2026-12-31 | Same system and build, with the changes for 0.1.0 | The board | The full suite of 115 checks passed. |

## Results with a virtual radio

[`tests/bluez`](../tests/bluez/README.md#results) has the results for BlueZ 5.64 to 5.88. They do not count as hardware results.

## Not yet tested on hardware

- A release build with scanning and connecting. The release build passes every test against the fake BlueZ.
- Losing the link by going out of range. Resetting the board drops the link without a goodbye, which is close.
- A device with Low Energy and Classic connections at once. This has been tested only with a [virtual radio](../tests/bluez/README.md).
- Services that change during a connection.
- Two test peripherals at once.
- BlueZ versions other than 5.88, and BlueZ without `Experimental = true`. These too have been tested only with a virtual radio.
- Arm64.
