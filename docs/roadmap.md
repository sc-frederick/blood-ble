# Roadmap

## Done

**Milestone 1: read a battery level.** List adapters and devices, attach to an existing connection, wait for service discovery, list GATT attributes and read a characteristic. Covered by unit tests, the simulator, a fake BlueZ and one real peripheral.

**Session lifetime.** The BlueZ backend listens for signals and ends a session when its link drops, its services or device disappear, or the daemon restarts. Old ids then fail with `StaleHandle`, and a blocked read fails at once. Covered by unit tests, a `verify` model of the protocol and the fake BlueZ. No real peripheral has been disconnected to test it.

## Known gaps

- Signals are handled only while the application is using the backend. An idle application learns that a session ended at its next call.
- If the connection to the system bus itself fails, every later call fails with `Unavailable`. Provide the layer again to recover.
- A blocked operation ends at its timeout or when its session ends, but the application cannot cancel it.
- One lock covers the whole backend, so a slow read delays every other caller.
- The CI workflow has not run yet, because the repository has not been published.

## Next

1. **Cancellation and concurrency.** Wait on the bus file descriptor together with a wake signal, and let several calls wait at once.
2. **Notifications and indications.** Deliver a bounded stream that reports overflow, and release only the caller's subscription.
3. **Writes.** With and without response. Never repeat a write whose result is unknown.
4. **Scanning.** Time limits and filters, with each match rechecked locally.
5. **Connecting.** Explicit connect and disconnect, then reconnection helpers.
6. **Release.** Arm64, a second real peripheral, API docs and a tagged version.

The simulator, the fake BlueZ and the examples grow with each step.
