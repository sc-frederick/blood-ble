# Roadmap

## Done

**Milestone 1: read a battery level.** List adapters and devices, attach to an existing connection, wait for service discovery, list GATT attributes and read a characteristic. Covered by unit tests, the simulator, a fake BlueZ and one real peripheral.

## Known gaps

- A session does not notice link loss. If the device reconnects, BlueZ can reuse the same object paths, so an old id may read from the new connection instead of failing with `StaleHandle`. The simulator already ends sessions on link loss.
- A blocked operation ends at its timeout but cannot be cancelled.
- One lock covers the whole backend, so a slow read delays every other caller.
- The CI workflow has not run yet, because the repository has not been published.

## Next

1. **Signals and session lifetime.** Subscribe to BlueZ signals, end sessions on link loss or a daemon restart, and wake blocked callers. Replace the service discovery poll. Model the session states with `pkg/verify`.
2. **Cancellation and concurrency.** Wait on the bus file descriptor together with a wake signal, and let several calls wait at once.
3. **Notifications and indications.** Deliver a bounded stream that reports overflow, and release only the caller's subscription.
4. **Writes.** With and without response. Never repeat a write whose result is unknown.
5. **Scanning.** Time limits and filters, with each match rechecked locally.
6. **Connecting.** Explicit connect and disconnect, then reconnection helpers.
7. **Release.** Release builds with a safe Clang, arm64, a second real peripheral, API docs and a tagged version.

The simulator, the fake BlueZ and the examples grow with each step.
