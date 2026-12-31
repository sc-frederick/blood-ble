# Roadmap

## Done

**Milestone 1: read a battery level.** List adapters and devices, attach to an existing connection, wait for service discovery, list GATT attributes and read a characteristic. Covered by unit tests, the simulator, a fake BlueZ and one real peripheral.

**Session lifetime.** The BlueZ backend listens for signals and ends a session when its link drops, its services or device disappear, or the daemon restarts. Old ids then fail with `StaleHandle`, and a blocked read fails at once. Covered by unit tests, a `verify` model of the protocol, the fake BlueZ and one disconnect and reconnect of a real peripheral.

**Cancellation and concurrency.** Any number of tasks can use the backend at once, and a slow call delays only its own caller. Cancelling a task's scope ends its call with `Cancelled`. Covered by the fake BlueZ, including a stress run that drops the link during overlapping calls. Simultaneous reads of three different characteristics also worked on a real peripheral. Cancelling a read and overlapping reads of one characteristic also worked there.

**Notifications and indications.** A subscription delivers values in order from a bounded buffer and reports how many were lost if the application falls behind. It ends with its session, after the values that had already arrived. Closing it leaves other programs' subscriptions alone. Covered by unit tests, the simulator, the fake BlueZ with a stress run that drops the link, and heart rate notifications from a real peripheral across one disconnect. Indications have not been tried on hardware.

**Simulated delays.** The simulator can stop a device from answering, so an application can test timeouts, cancellation and link loss during a call.

**Writes.** Applications choose whether to wait for a peripheral response. The simulator records accepted writes and can reject or stall them. Fake BlueZ tests check the exact mode, bytes and number of calls, including during link loss, daemon restarts and late replies. Both modes still need hardware validation.

## Known gaps

- Signals are handled only while the application is using the backend. An idle application learns that a session ended at its next call. If signals pile up for too long, the bus may close the connection, which ends every session.
- If the connection to the system bus itself fails, every session ends and later calls to attach or list devices fail with `Unavailable`. Provide the layer again to recover.
- Cancelling a read or write stops the wait. BlueZ or the peripheral may still finish the operation.
- BlueZ reports a read and a notification the same way, so a read by any program may add a value to a subscription.
- Two parts of a program cannot subscribe to the same characteristic separately. The second attempt fails with `Busy`.
- The CI workflow has not run yet, because the repository has not been published.

## Next

1. **Scanning.** Time limits and filters, with each match rechecked locally.
2. **Connecting.** Explicit connect and disconnect, then reconnection helpers.
3. **Release.** Arm64, a second real peripheral, API docs and a tagged version.

The simulator, the fake BlueZ and the examples grow with each step.
