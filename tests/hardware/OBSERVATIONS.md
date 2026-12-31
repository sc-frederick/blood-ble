# How BlueZ behaves with the test board

Everything here was observed on 2026-12-30 with real hardware: BlueZ 5.88 on Arch Linux, kernel 7.3.11, an Intel adapter, and the ESP32-C6 test board less than a meter away. BlueZ ran with `Experimental = true` and `Privacy = device`. Times are single measurements unless a range is given.

## Scanning

- **New device:** one `InterfacesAdded` with `Device1` and `Bearer.LE1`. It already has `RSSI`, `UUIDs`, `ManufacturerData`, `ServiceData`, `AdvertisingFlags` and `Connectable`, and `Name` if one was sent.
- **Known device:** a new scan sends `PropertiesChanged` with `RSSI`, not `InterfacesAdded`. A scanner must also look at the objects that already exist.
- **Changed advertisement:** `PropertiesChanged` with the changed properties. Repeated identical advertisements sent nothing, not even `RSSI`, in 3 to 4 seconds with the board still. With `DuplicateData` set, devices that advertise manufacturer or service data sent about 8 updates a second, and devices without such data still sent none.
- **Removed fields:** dropping the name from the advertisement did not remove `Name`.
- **Types:** `ManufacturerData` is `a{qv}` and `ServiceData` is `a{sv}`, each with `ay` inside the variant. `AdvertisingFlags` is `ay`.
- **`RSSI` is invalidated when discovery stops.** The signal lists it as invalidated and the property is gone afterwards.
- **Without a name, `Alias` is the address with dashes.**
- **A `UUIDs` filter hides devices that advertise a service only in `ServiceData`.**
- **`StopDiscovery` while `StartDiscovery` is unanswered** fails with `org.bluez.Error.InProgress`, and discovery continues.
- **Discovery ends when its D-Bus connection closes.** `Discovering` was false within 0.5 s.
- `Discovering` also changed when another program scanned, so it does not describe one's own session.

| Call | Result |
| --- | --- |
| `StartDiscovery` twice on one connection | `org.bluez.Error.InProgress` |
| `StopDiscovery` without a session | `org.bluez.Error.Failed`, "No discovery started" |
| `SetDiscoveryFilter` during discovery | Succeeds |
| `SetDiscoveryFilter` with an unknown key, transport or malformed UUID | `org.bluez.Error.InvalidArguments` |

## How long an unpaired device object lasts

| Situation | Removed |
| --- | --- |
| Found by a scan, never connected | 30 s after the scan stops. During a 40 s scan it stayed. |
| Found, but not connectable | As soon as the scan stops |
| After `Disconnect` | 30 s |
| Disconnected by the peer | Still there after 240 s |
| A `Connect` failed or was cancelled | Within 20 ms |

Services, characteristics and descriptors stay on the bus after a disconnect, until the device object goes.

## Connecting

- `Connect` returned after 0.2 to 1.2 s. `Connected` changes on `Device1` and `Bearer.LE1` just before the reply. `ServicesResolved` follows 0.7 to 1.7 s later.
- **Service discovery can take much longer than connecting.** For a bonded commercial wearable, `ServicesResolved` came 24 to 34 s after `Connected`, through either interface.
- **Connecting while discovering works.** `Discovering` stayed true.
- **`Connect` when connected** returns success at once. `Bearer.LE1.Connect` returns `org.bluez.Error.AlreadyConnected`.
- **A second `Connect` while one is pending** fails with `org.bluez.Error.InProgress`, also from another client.
- **A peer that is not advertising, or not connectable:** `Connect` fails after 43 to 44 s with `org.bluez.Error.Failed`, "le-connection-abort-by-local". The device object is then removed, so a retry needs a new scan. If the peer starts advertising while `Connect` is pending, it succeeds.
- **Cancelling:** `Device1.Disconnect` returns success at once and the device object is removed. A pending `Device1.Connect` fails with `org.bluez.Error.Failed`, "br-connection-canceled", although the link is LE.
- **A cancelled `Bearer.LE1.Connect` never gets a reply.** Treat the reply to `Disconnect` as the end of the attempt.
- **`Bearer.LE1.Disconnect` does not cancel.** It returns `org.bluez.Error.NotConnected` and the attempt goes on.
- **Leaving the bus does not cancel.** BlueZ kept trying after the caller's connection closed, and later connected with nobody waiting.
- **`RemoveDevice` during a pending `Connect`** succeeds, but `Connect` got no reply in 30 s. Cancel with `Disconnect` first.
- `Connect` on a removed object fails with `org.freedesktop.DBus.Error.UnknownObject`. `RemoveDevice` on one fails with `org.bluez.Error.DoesNotExist`.
- BlueZ did not reconnect by itself, neither to the unpaired board in 240 s nor to the paired board in 3 s.

## Disconnecting

- `Disconnect` took 1.8 to 2.5 s. The `Connected` change arrives at the end of that, not at the start. A read already in progress still finished.
- `Disconnect` when not connected returns success. `Bearer.LE1.Disconnect` returns `org.bluez.Error.NotConnected`.
- **`Bearer.LE1.Disconnect` fails silently for a random address.** BlueZ logged "Disconnecting failed: already disconnected", sent no reply and kept the connection. A later `Device1.Disconnect` sometimes hung too. This happened every time with a commercial wearable and with the board using a random address. It never happened with the board's public address. `Device1.Disconnect` works for both.
- `RemoveDevice` on a connected device disconnects it first and took 1.9 s.
- The signal order was the same every time: `ServicesResolved` false, `Bearer.LE1.Connected` false, `Disconnected`, `Device1.Connected` false.
- `Disconnected(reason, message)` arrives twice, once each for `Device1` and `Bearer.LE1`.

| Cause | Reason | Time until `Connected` was false |
| --- | --- | --- |
| Local `Disconnect` | `org.bluez.Reason.Local` | 1.8 to 2.5 s |
| Peer disconnects | `org.bluez.Reason.Remote` | 0.1 s |
| Peer vanishes (reset) | `org.bluez.Reason.Timeout` | 0.5 to 0.8 s |
| Pairing key lost by the peer | `org.bluez.Reason.Authentication` | see Pairing |

## Bearer interface

`org.bluez.Bearer.LE1` was present on the board from the first scan, with `Paired`, `Bonded`, `Connected` and `Connectable`, plus `Role` while connected. `Interval`, `Latency` and `SupervisionTimeout` are in the manual page but were absent. Behavior without `Experimental = true` was not tried.

### Other versions

These come from the real BlueZ of each distribution with [virtual controllers](../bluez/README.md), not from hardware.

- **Before 5.84** there is no bearer interface.
- **In 5.85 without `-E`,** which is how Ubuntu 26.04 runs it, `Bearer.LE1` is listed on the device but has no properties. Its presence says nothing about the connection.
- **In 5.85 with `-E`,** `Bearer.LE1` shows `Connected` correctly, but its `Connect` and `Disconnect` never answer and do nothing. `Device1.Connect` works. It has no `Connectable`. The manual pages list `Connectable` from 5.88, and stop calling the interface experimental there.
- **`Device1.Connect` beside a Classic connection** fails at once in 5.85 with `org.bluez.Error.BREDR.ProfileUnavailable`. It does not try Low Energy.
- **5.64 can keep `Discovering` true after its client is gone.** One full run showed this twice: after a scan was closed, and 5 seconds after the program that scanned had been killed. A second run showed the first case again. Then 46 repeats of that step in fresh containers did not, nor did about 55 scans that alternated between this library and plain D-Bus calls. The cause is unknown.
- **A cancellation can lose a race.** On 5.82, `Connect` was cancelled with `Device1.Disconnect` while the board began to advertise. In 3 of 10 rounds `Connect` failed with "br-connection-canceled", `Disconnect` succeeded and the link came up anyway. It stayed up. In two of those rounds BlueZ did not show it as connected. This was seen without the library, with the board answering within about 2 ms of the cancellation.
- **In 5.88, a Classic connection can leave a Low Energy attempt stuck.** After `Bearer.LE1.Connect` started beside Classic and Classic then dropped, `Device1.Disconnect` succeeded but did not cancel the attempt. `Bearer.LE1.Connect` kept failing with `org.bluez.Error.InProgress` until the attempt ended by itself. In one try `Device1.Connect` was accepted, and both calls then succeeded.

## GATT objects

- Characteristics have `MTU` (517, or 23 when the board allowed only that) and `Handle`. `Value` is present and empty before the first read.
- Descriptors have `Handle`, `UUID`, `Characteristic` and `Value`, but no `Flags`. The library cannot learn from BlueZ whether a descriptor is writable.
- The client configuration descriptor (0x2902) appears as an object. Service Changed and the other GATT service characteristics appear too.
- Encryption requirements are not visible in `Flags`.
- The Battery Service also appears as `Battery1` on the device, and as ordinary GATT objects.
- **The table changed between connections:** BlueZ kept the old objects at first. Between `Connect` returning and `ServicesResolved`, it removed the changed services, then added them, including one that had not changed, at the same paths.
- **Service Changed with an unchanged table:** BlueZ confirmed the indication and sent no D-Bus signal. A table that changes during a connection was not tried, because the board cannot do it.

## Reads and writes

- 512-byte reads and writes work with an MTU of 517 and with 23. At 23 they took 2.4 and 2.9 s.
- A command longer than MTU - 3 fails with `org.bluez.Error.Failed`, "Failed to initiate write".
- BlueZ did not refuse a 513-byte write at MTU 517. The board received all 513 bytes. At MTU 23, the peer refused it and the error was `org.bluez.Error.InvalidArguments`, "Invalid Length".
- A command that the peer refuses still succeeds, because the peer cannot answer.
- 100 commands sent without waiting arrived complete and in order.
- **Two writes to one characteristic at once:** the second fails with `org.bluez.Error.InProgress`. Two reads at once both succeed and get the same reply.
- Without a `type` option, a write used a request.

| ATT error | D-Bus error | Message |
| --- | --- | --- |
| 0x02 | `org.bluez.Error.NotPermitted` | Read not permitted |
| 0x03 | `org.bluez.Error.NotPermitted` | Write not permitted |
| 0x05, 0x0F | No reply. See Pairing. | |
| 0x06 | `org.bluez.Error.NotSupported` | Operation is not supported |
| 0x07 | `org.bluez.Error.InvalidArguments` | Invalid offset |
| 0x08 | `org.bluez.Error.NotAuthorized` | Operation Not Authorized |
| 0x0C | `org.bluez.Error.NotPermitted` | Not paired |
| 0x0D | `org.bluez.Error.InvalidArguments` | Invalid Length |
| 0x01, 0x0A, 0x0E, 0x11, 0x13, 0x80, 0x81, 0x9F, 0xFD | `org.bluez.Error.Failed` | Operation failed with ATT error: 0x81 |
| Link lost during the call | `org.bluez.Error.Failed` | Operation failed with ATT error: 0x0e |
| Not connected | `org.bluez.Error.Failed` | Not connected |

A lost link and a peer that returns 0x0E give the same error. Only the signals tell them apart, and BlueZ sent them before the error in all four tries.

## Notifications

- 500 notifications of 20 bytes in about 1 s, and 50 of 512 bytes in about 0.4 s, arrived with no gap. BlueZ confirmed every indication, about 11 per second.
- Two identical values in a row send two signals.
- A notification longer than MTU - 3 arrives cut to MTU - 3.
- `StartNotify` twice on one connection succeeds. `StopNotify` without a session fails with `org.bluez.Error.Failed`, "No notify session started".
- On a characteristic without notifications, `StartNotify` fails with `org.bluez.Error.NotSupported`.
- **`StartNotify` on a disconnected device succeeds.** `Notifying` stays false. After the next connection BlueZ subscribed by itself and values arrived.
- **A session survives a disconnect.** `Notifying` stayed true while the link was down, and values arrived after the reconnect without a new call.
- A session ends when its D-Bus connection closes.

## Pairing

- **BlueZ reacts to ATT errors 0x05 and 0x0F by trying to raise security, and `ReadValue` or `WriteValue` never answers.** The caller waited up to 60 s. The board reported that encryption failed, and BlueZ dropped the link after 2 to 3 s with reason `Local`. The device stayed unpaired. This happened with no agent and with a registered `NoInputNoOutput` agent, which received no calls.
- **`Pair` works.** It took 0.7 s with no agent registered by the test. Encrypted reads then succeed. `Paired` and `Bonded` change on both `Device1` and `Bearer.LE1`.
- **The board forgot the pairing:** `Connect` returned success after 0.8 s, but the link dropped with reason `Authentication`. BlueZ connected a second time, that link dropped the same way, and the device stayed marked as paired. `ServicesResolved` never became true.
- `RemoveDevice` deletes the pairing.
