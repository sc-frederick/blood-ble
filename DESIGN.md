# Bluetooth Low Energy central for Blood

`blood-ble` lets a Linux app act as a Bluetooth Low Energy central. An app can find a peripheral, connect to it, and read, write or subscribe to its GATT characteristics. The first release targets Linux and BlueZ. The scope excludes Bluetooth Classic, audio, peripheral mode, mobile backends and vendor-specific commands.

| Package | Responsibility |
| --- | --- |
| `ble` | Public Blood types, operations, events, cancellation, deadlines and errors. No platform dependencies. |
| `ble.bluez` | Linux implementation using the system D-Bus and BlueZ. Keep native handles and all foreign calls here. |
| `ble.testing` | Deterministic fake peripheral, virtual clock and scripted connection failures. Runs without Bluetooth hardware. |

**First implementation choice.** Bind the fixed-signature parts of libsystemd's [sd-bus API](https://www.freedesktop.org/software/systemd/man/latest/sd-bus.html) through [Blood's C interface](https://github.com/anomalyco/blood/blob/v0.0.28/docs/guide/ffi.md). Test event delivery and cancellation early. If a callback or ABI limitation requires C, keep the shim private to the Linux package. An application should never need to parse D-Bus messages or invoke a shell command.

## Public behavior

1. List available adapters and known devices. Support an optional time-limited LE scan with service filters. Recheck matches locally because BlueZ can combine filters from multiple clients.
2. Attach to an existing connection or request one. Wait for service discovery to finish before giving the caller a usable session. Return an actionable error if pairing or permission is required. Leave pairing to the OS initially.
3. Enumerate services and characteristics, including their properties and instance identities. A UUID alone can match multiple characteristics. Expose opaque handles scoped to a connection.
4. Read bytes, write with or without a response, and subscribe to a bounded stream of owned byte buffers. Surface an explicit error on overflow. Losing data silently would make reliable history sync impossible.
5. Release only the caller's subscriptions and scan sessions on cancellation. Closing a session must not disconnect an already connected device. Make physical disconnect explicit because BlueZ can drop every profile on that device.
6. On link loss or a BlueZ restart, invalidate all affected handles and wake pending callers. Let the application choose when to reconnect and which operations are safe to repeat. Never automatically replay a write whose result is unknown.

Reference contracts come from [BlueZ GATT](https://bluez.readthedocs.io/en/latest/gatt-api/), [adapter](https://bluez.readthedocs.io/en/latest/adapter-api/) and [device](https://bluez.readthedocs.io/en/latest/device-api/) interfaces. Pin the first experiment to [Blood v0.0.28](https://github.com/anomalyco/blood/releases/tag/v0.0.28) so a compiler update cannot silently change the result.

## First milestone

The example app should work with any paired peripheral exposing the standard Battery Service. Select a device, wait for service resolution, find service `180F`, read characteristic `2A19`, validate the percentage and exit without disturbing the existing connection. A successful battery read proves the basic binding, but leaves asynchronous traffic untested.

Next, verify asynchronous behavior and portability.

- Receive a sequence of known notifications from a test peripheral, perform a write with a response, and confirm the intended bytes arrive in order. Exercise overflow and cancellation.
- Simulate delayed discovery, duplicate UUIDs, adapter disappearance and BlueZ restart. Confirm stale handles fail and a new session can subscribe again.
- Exercise the same public API on a second device or a standard test peripheral. Keep vendor commands, real device identifiers, recordings and personal data outside this repository.
