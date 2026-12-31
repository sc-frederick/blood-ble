# Roadmap

## Done

**Milestone 1: read a battery level.** List adapters and devices, attach to an existing connection, wait for service discovery, list GATT attributes and read a characteristic. Covered by unit tests, the simulator, a fake BlueZ and one real peripheral.

**Session lifetime.** The BlueZ backend listens for signals and ends a session when its link drops, its services or device disappear, or the daemon restarts. Old ids then fail with `StaleHandle`, and a blocked read fails at once. Covered by unit tests, a `verify` model of the protocol, the fake BlueZ and one disconnect and reconnect of a real peripheral.

**Cancellation and concurrency.** Any number of tasks can use the backend at once, and a slow call delays only its own caller. Cancelling a task's scope ends its call with `Cancelled`. Covered by the fake BlueZ, including a stress run that drops the link during overlapping calls. Simultaneous reads of three different characteristics also worked on a real peripheral. Cancellation has not been tried on hardware.

## Known gaps

- Signals are handled only while the application is using the backend. An idle application learns that a session ended at its next call.
- If the connection to the system bus itself fails, every session ends and later calls to attach or list devices fail with `Unavailable`. Provide the layer again to recover.
- Cancelling a read stops the wait. It does not stop BlueZ or the peripheral from finishing the read.
- Overlapping reads of the same characteristic have not been tried on hardware. BlueZ may refuse one of them.
- The simulator answers at once, so it cannot test an application's handling of slow or cancelled calls.
- The CI workflow has not run yet, because the repository has not been published.

## Next

1. **Notifications and indications.** Deliver a bounded stream that reports overflow, and release only the caller's subscription.
2. **Writes.** With and without response. Never repeat a write whose result is unknown.
3. **Scanning.** Time limits and filters, with each match rechecked locally.
4. **Connecting.** Explicit connect and disconnect, then reconnection helpers.
5. **Release.** Arm64, a second real peripheral, API docs and a tagged version.

The simulator, the fake BlueZ and the examples grow with each step.
