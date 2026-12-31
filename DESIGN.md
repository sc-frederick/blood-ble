# Bluetooth Low Energy central for Blood

`blood-ble` lets a Linux app act as a Bluetooth Low Energy central. An app can find a peripheral, connect to it, and read, write or subscribe to its GATT characteristics. The first release targets Linux and BlueZ. The scope excludes Bluetooth Classic, audio, peripheral mode, mobile backends and vendor-specific commands.

| Package | Responsibility |
| --- | --- |
| `ble` | Public Blood types, operations, events, cancellation, deadlines and errors. No platform dependencies. |
| `ble.bluez` | Linux implementation using the system D-Bus and BlueZ. Keep native handles and all foreign calls here. |
| `ble.testing` | Deterministic fake peripheral, virtual clock and scripted connection failures. Runs without Bluetooth hardware. |

**Backends are layers.** `ble.Central` is a Blood `service`. `ble.bluez.Live` and `ble.testing.Sim` are layers that implement it. A library or application function declares `needs { ble.Central }`, and the program's entry chooses the backend. A new platform adds a package without changing `ble` or its users.

**Sessions are linear.** `ble.attach` returns a `linear` `Session`, so the compiler refuses code that can forget to close it. Characteristic and descriptor ids carry their session's number. A number is never reused within a process, even by another backend, so an id from a closed session fails with `StaleHandle`.

**sd-bus without callbacks or a C shim.** `ble.bluez` binds the fixed-signature parts of libsystemd's [sd-bus API](https://www.freedesktop.org/software/systemd/man/latest/sd-bus.html) through [Blood's C interface](https://github.com/anomalyco/blood/blob/v0.0.28/docs/guide/ffi.md). `sd_bus_process` returns each message that has no registered handler, including replies. The backend sends a call, pulls messages and matches the reply by its cookie. C never calls into Blood, every call has a deadline, and signals arrive through the same loop. Calls ask D-Bus not to start the Bluetooth daemon.

**Link loss ends sessions.** BlueZ can reuse every object path after a reconnect, so a path alone cannot tell two connections apart. `attach` subscribes to the device's signals before it takes a snapshot, so no later change is missed. D-Bus keeps each sender's messages in order, and the backend handles them in order. A drop that happens before a read is answered is therefore seen before the answer, and the read fails with `StaleHandle`. `ble/bluez/session_model_tests.blood` checks every interleaving of this protocol for up to three connections, and `ble/bluez/signals.blood` holds the rules for which signals end a session.

**Concurrent calls share one connection.** A lock protects the bus connection and the table of waiting calls, and no call holds it while blocked. Each waiting call polls the bus socket and its own wake signal. The first to wake handles the pending messages in order, records results for all waiting calls and wakes those that finished. After 128 messages it lets others have the lock, so heavy traffic cannot hold a call past its deadline. Cancelling a task's scope ends its poll, and a reply that arrives later is ignored.

`attach` takes its snapshot without holding the lock, so another call may handle a disconnect in the meantime. `attach` therefore registers its interest in the device first and starts over if any relevant signal arrived before the session is recorded. The model covers this race too.

**Losing the bus ends everything, once.** If the bus connection fails, or a call that must clean up cannot be sent, signals may have been missed. The backend then ends every session, subscription and scan. The next call that needs no session opens a new connection. The bus and BlueZ release everything the old connection held.

The backend also tracks each match rule until the bus answers. The bus counts identical rules, so withdrawing one it had refused would take away another session's copy.

**Writes have an explicit mode.** Both backends check the characteristic flags and the 512-byte attribute limit ([Bluetooth Core Specification, Vol 3, Part F](https://www.bluetooth.com/wp-content/uploads/Files/Specification/HTML/Core-61/out/en/host/attribute-protocol--att-.html), §3.2.9). A Write Command must fit in one ATT packet, so its payload is limited to the MTU minus three bytes for the opcode and handle (§3.4.5.3). The backend uses the MTU in the session snapshot or the LE minimum of 23 bytes. It never splits a command or changes the requested mode.

The BlueZ backend checks for pending link changes, resolves the characteristic and sends one `WriteValue` call under the same lock. It passes the bytes and a `type` option of `request` or `command`. Both wait for a D-Bus reply. Only a request gets a response from the peripheral. BlueZ handles any long write procedure for a request.

A disconnect can race with delivery after the final check. BlueZ has no atomic operation to check a session id and write. Cancelling or timing out removes the waiter, and a late reply cannot complete another call. A failure after sending leaves the effect uncertain, so the backend never replays a write.

**Subscriptions use `StartNotify`.** BlueZ then sends each value as a D-Bus signal, in order with its link loss signals, so the same rules keep values from different connections apart. Other programs can subscribe to the same characteristic. The alternative, `AcquireNotify`, would give a private socket but lock those programs out. The cost is that BlueZ reports a read in the same way as a notification.

Values collect in a `ble.Inbox`, which both backends share so that overflow behaves the same. Collection starts before BlueZ is asked, because the first value can arrive before its reply. A value leaves the inbox only when `next` returns it, so cancelling `next` loses nothing. BlueZ may keep a notification session across a reconnect, so the backend stops it whenever a session ends. After a stop, values for that characteristic are ignored until BlueZ answers, so a new subscription never starts with a leftover value.

**Scans combine a snapshot with signals.** BlueZ announces a new device once and then only what changes. A scan first subscribes to those signals, then takes a snapshot, and merges each change into what it knows about the device. A device counts as seen when it appears with a signal strength or when its signal strength or advertised data changes. Known devices that are out of range are therefore not reported.

BlueZ combines the filters of every program that scans, so each sighting is checked against the application's filter again. The backend does not send service filters to BlueZ, because BlueZ then hides devices that advertise a service only with its data. `ble.Sightings`, which both backends share, keeps one entry for each device until the application takes it.

Each scan starts discovery on a bus connection of its own, and closing that connection ends it. BlueZ refuses `StopDiscovery` while a scan is starting, so stopping any other way could leave the radio scanning. A backend runs one scan for each adapter and refuses another with `Busy`.

**Connecting undoes itself.** BlueZ continues to connect after its caller gives up. If `connect` fails, times out or is cancelled after it asked for a connection, it asks BlueZ to disconnect, unless another session in the same backend uses the device. BlueZ may never answer a cancelled `Connect`, so its answer to the `Disconnect` ends the attempt, and the next `connect` waits for that. Only a disconnect of every link can cancel an attempt. If the device also has a Classic connection, the backend instead waits for the attempt to finish and then drops only the Low Energy link. BlueZ 5.88 can go on with such an attempt even after the Classic connection drops and a `Disconnect` succeeds. The next `connect` can then fail with `Busy`, and the backend undoes the connection if the old attempt succeeds. If the device was already connected, a failure leaves it alone. Reconnecting is left to the application, with `ble.Backoff` for the delays and `Error.is_transient` to tell which failures can pass.

**A narrow foreign boundary.** Only `ble/bluez/sd_bus.blood` calls C. It exchanges ordinary Blood values with the rest of the package. Turning BlueZ's objects into `ble` values is pure code.

**Transport detection.** BlueZ's `Device1.Connected` covers Low Energy and Classic together. When BlueZ exposes its per-transport `Bearer` interfaces, the backend uses them to tell the two apart. It connects through them only if BlueZ also shows `Connectable`, which arrived in 5.88. In 5.85 these interfaces are experimental. They have no properties unless experimental features are on, and even then their methods never answer. It disconnects through `Device1`, because BlueZ 5.88 ignores a bearer disconnect for a device with a random address. If the device also has a Classic connection, it uses the bearer interface instead, to leave that connection alone. Without them, a random address proves Low Energy and anything else is reported as `Link.Unspecified`.

[Upstream limitations](docs/upstream.md) lists the compiler problems this design works around.

## Public behavior

This section describes the first release. The [roadmap](docs/roadmap.md) says which parts exist.

1. List available adapters and known devices. Support an optional time-limited LE scan with service filters. Recheck matches locally because BlueZ can combine filters from multiple clients.
2. Attach to an existing connection or request one. Wait for service discovery to finish before giving the caller a usable session. Return an actionable error if pairing or permission is required. Leave pairing to the OS initially.
3. Enumerate services and characteristics, including their properties and instance identities. A UUID alone can match multiple characteristics. Expose opaque handles scoped to a connection.
4. Read bytes, write with or without a response, and subscribe to a bounded stream of owned byte buffers. Surface an explicit error on overflow. Losing data silently would make reliable history sync impossible.
5. Release only the caller's subscriptions and scan sessions on cancellation. Closing a session must not disconnect an already connected device. Make physical disconnect explicit because BlueZ can drop every profile on that device.
6. On link loss or a BlueZ restart, invalidate all affected handles and wake pending callers. Let the application choose when to reconnect and which operations are safe to repeat. Never automatically replay a write whose result is unknown.

Reference contracts come from [BlueZ GATT](https://bluez.readthedocs.io/en/latest/gatt-api/), [adapter](https://bluez.readthedocs.io/en/latest/adapter-api/) and [device](https://bluez.readthedocs.io/en/latest/device-api/) interfaces. Pin the first experiment to [Blood v0.0.28](https://github.com/anomalyco/blood/releases/tag/v0.0.28) so a compiler update cannot silently change the result.

## First milestone (done)

The example app should work with any paired peripheral exposing the standard Battery Service. Select a device, wait for service resolution, find service `180F`, read characteristic `2A19`, validate the percentage and exit without disturbing the existing connection. A successful battery read proves the basic binding, but leaves asynchronous traffic untested.

This milestone is done. See the [hardware results](docs/hardware-testing.md#results).

The [roadmap](docs/roadmap.md) tracks what followed.
