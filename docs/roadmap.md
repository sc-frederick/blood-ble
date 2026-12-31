# Roadmap

## Done

**Milestone 1: read a battery level.** List adapters and devices, attach to an existing connection, wait for service discovery, list GATT attributes and read a characteristic. Covered by unit tests, the simulator, a fake BlueZ and one real peripheral.

**Session lifetime.** The BlueZ backend listens for signals and ends a session when its link drops, its services or device disappear, or the daemon restarts. Old ids then fail with `StaleHandle`, and a blocked read fails at once. Covered by unit tests, a `verify` model of the protocol, the fake BlueZ and one disconnect and reconnect of a real peripheral.

**Cancellation and concurrency.** Any number of tasks can use the backend at once, and a slow call delays only its own caller. Cancelling a task's scope ends its call with `Cancelled`. Covered by the fake BlueZ, including a stress run that drops the link during overlapping calls. Simultaneous reads of three different characteristics also worked on a real peripheral. Cancelling a read and overlapping reads of one characteristic also worked there.

**Notifications and indications.** A subscription delivers values in order from a bounded buffer and reports how many were lost if the application falls behind. It ends with its session, after the values that had already arrived. Closing it leaves other programs' subscriptions alone. Covered by unit tests, the simulator, the fake BlueZ with a stress run that drops the link, and heart rate notifications from a real peripheral across one disconnect. Indications work with the test board.

**Simulated delays.** The simulator can stop a device from answering, so an application can test timeouts, cancellation and link loss during a call.

**Writes.** Applications choose whether to wait for a peripheral response. The simulator records accepted writes and can reject or stall them. Fake BlueZ tests check the exact mode, bytes and number of calls, including during link loss, daemon restarts and late replies. Both modes also work on a test board, which checked every byte.

**Scanning.** A scan reports devices in range with their advertised data, filtered by service, address, name or signal strength. Each device takes one place in a bounded buffer. A scan leaves other programs' scans alone and ends if the program does.

**Connecting.** `connect` and `disconnect` are explicit. A failed, late or cancelled attempt is undone. `ble.Backoff` and `Error.is_transient` help an application reconnect, and the [`follow`](../examples/follow/main.blood) example shows how.

**Descriptors.** List, read and write them.

**Test board.** An ESP32 with [scriptable firmware](../tests/hardware/README.md) checks the library over a real radio, including indications, refused operations, bursts, sudden silence, small packets, changed services and random addresses.

## Known gaps

- Signals are handled only while the application is using the backend. An idle application learns that a session ended at its next call. If signals pile up for too long, the bus may close the connection, which ends every session.
- If the connection to the system bus itself fails, every session, scan and subscription ends. The next call that needs no session opens a new connection.
- A device can have a Classic connection as well. Only BlueZ 5.88 and later handle that properly:
  - On 5.88, giving up a connection attempt to such a device takes effect when BlueZ finishes the attempt, and only if the application is still using the backend. Until then `connect` can fail with `Busy`, even if the Classic connection has ended. This took 31 seconds in one test. `disconnect` may time out if the device has a random address.
  - Before 5.88, `connect` cannot add a Low Energy connection beside a Classic one. It fails, or returns a session on the Classic connection if BlueZ does not show the two separately. Either way it leaves the Classic one alone. BlueZ also chooses the transport there, so for a device that supports both, `connect` can end up trying Classic and fail. `disconnect` ends both, or times out if BlueZ runs with experimental features.
- If a device answers at the very moment an attempt is given up, BlueZ can report the attempt as cancelled and connect anyway. The library cannot see that, so the link can stay up until something disconnects it. A later `connect` normally joins it.
- BlueZ 5.64 (Ubuntu 22.04) can rarely go on scanning after the program that asked for it has stopped or ended. This failed in 2 of about 50 test runs, once after the program had been killed. It was never seen on newer versions.
- BlueZ does not say why a connection failed beyond a short text, or whether a read failed because the device is not paired. Such a read can end in `TimedOut` or `StaleHandle`.
- A service that changes during a connection ends the session, but this has only been tested with the fake BlueZ.
- Cancelling a read or write stops the wait. BlueZ or the peripheral may still finish the operation.
- BlueZ reports a read and a notification the same way, so a read by any program may add a value to a subscription.
- Two parts of a program cannot subscribe to the same characteristic separately. The second attempt fails with `Busy`.
- The CI workflow has not run yet, because the repository has not been published.

## Next

1. **Arm64.** Run on real hardware, such as a Raspberry Pi 5 with the test board on USB. It has been tested only in emulation.
2. **More systems.** Try real devices with a BlueZ other than 5.88, and with experimental features off. The [tests with a virtual radio](../tests/bluez/README.md) already cover versions 5.64 to 5.88.

The simulator, the fake BlueZ and the examples grow with each step.
