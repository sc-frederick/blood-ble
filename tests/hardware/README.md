# Hardware test rig

A scriptable Bluetooth LE peripheral for testing against real BlueZ and a real radio. It needs an ESP32 with [MicroPython](https://micropython.org/download/ESP32_GENERIC_C6/) on USB. It was built with an ESP32-C6 and MicroPython 1.29.0.

| File | Purpose |
| --- | --- |
| `peripheral.py` | The firmware. Installed on the board as `main.py`. |
| `board.py` | Finds the board, installs the firmware and sends commands. |
| `selftest.py` | Checks the board through BlueZ without using this library. Takes about 30 seconds. |
| `run.py` | Checks this library against the board, through the `probe` program. |
| `OBSERVATIONS.md` | How BlueZ behaved with this board. |

`board.py` needs pyserial and `selftest.py` also needs the system's PyGObject. This runs either one in a single interpreter:

```sh
hw() { uv run --no-project --python /usr/bin/python3 --with pyserial python "$@"; }
hw tests/hardware/board.py install
hw tests/hardware/board.py info
hw tests/hardware/board.py send '{"cmd": "advertise"}'
hw tests/hardware/selftest.py
```

`run.py out/hw_probe daemon_restart` is separate, because it stops the machine's Bluetooth service for three seconds and drops every device. Get the owner's permission first.

To test the library, build the probe first. Name steps such as `scanning` or `connecting` to run only those.

```sh
blood build --dev hw_probe.main -o out/hw_probe
hw tests/hardware/run.py out/hw_probe
```

The self-test connects to, pairs with and removes only the board. `run.py` never pairs. Both check that other connected devices stay connected. It reads the board's address over USB. Never commit that address.

From Python:

```python
with Board() as board:          # updates the firmware if its hash differs
    board.send("advertise")
    # connect to board.address and subscribe to "notify"
    board.send("notify", characteristic="notify", count=100, size=20)
    board.wait_event("sent", timeout=30)
    board.reset()               # drops the link without a goodbye
```

`board.py install` is the only command that writes to a device that does not already run this firmware. It overwrites `main.py` there, so check that no other Espressif device is on USB. `reset` works even when the firmware is stuck. Only one process can use the board at a time.

## Commands

Send one JSON object per line. The board answers with one line that has the same `id`, and either `"ok": true` or `"ok": false` with an `error`.

| Command | Arguments (defaults) | Effect |
| --- | --- | --- |
| `info` | | Address, firmware hash, connection state and handles. |
| `advertise` | `on` (true), `name` ("Test board", "" for none), `services` (the test service), `manufacturer` `[company, hex]`, `service_data` `[uuid, hex]`, `interval_ms` (100), `connectable` (true) | Starts or stops advertising. Fields that do not fit in 31 bytes go in the scan response. Resumes after a disconnect, but not after a reset. |
| `disconnect` | | Ends the connection cleanly. |
| `reset` | | Restarts at once with no goodbye. The board then stays silent until `advertise`, like a device out of range. |
| `notify`, `indicate` | `characteristic`, `count` (1), `interval_ms` (0), `size` (4) | Sends values that each start with a number from 0, 32-bit little-endian. Byte `j` of value `i` is then `(i + j) % 256`. Sends even if the peer has not subscribed. |
| `set` | `characteristic`, `hex`, `update` (false) | Sets a value. With `update`, also sends it, but only to a subscriber. |
| `writes` | | Returns and clears every write received, in order. |
| `behave` | `characteristic`, `delay_ms` (0), `read_error` (0) | Delays reads and writes, and fails reads with an ATT error code. |
| `mtu` | `mtu` | Largest MTU to accept in the next connection. |
| `address` | `random` (false) | Uses a random static address, or the chip's own. Disconnect and stop advertising first. A restart brings back the chip's own. |
| `table` | `extra` (false) | Rebuilds the GATT table with or without an extra service. Fails while connected, and for a moment after. Stop advertising first and wait for the `disconnect` event. |
| `service_changed` | `start` (1), `end` (65535) | Sends a Service Changed indication for a handle range. |

Events have an `event` key: `ready`, `connect`, `disconnect`, `mtu`, `encryption`, `write`, `confirmed` (an indication was acknowledged) and `sent` (a `notify` or `indicate` command ended).

## GATT table

The base UUID was generated at random for this project: `92a1NNNN-f154-4916-8c7e-fcdfdd97f959`.

| Name | NNNN | Access | Value |
| --- | --- | --- | --- |
| Test service | 0001 | | |
| `value` | 0010 | read, write, write without response | `hello` |
| `write_only` | 0011 | write, write without response | |
| `pattern` | 0012 | read | 512 bytes. Byte `i` is `(7 * i + i // 256) % 256`. |
| `twin_a`, `twin_b` | 0013, twice | read | `A` and `B` |
| `notify` | 0014 | read, notify | |
| `indicate` | 0015 | read, indicate | |
| `both` | 0016 | read, notify, indicate | |
| `denied` | 0017 | read, write | Always fails with ATT error 0x08. |
| `encrypted` | 0018 | read, write, encrypted only | `secret` |
| `described` | 0019 | read | `described` |
| `description` | 0x2901 on 0019 | read | `Test value` |
| `custom` | descriptor 001a on 0019 | read, write | `custom` |
| `battery` | 0x2A19 in 0x180F | read, notify | 87% |
| Extra service | 0020 | | Only after `table` with `extra`. |
| `extra` | 0021 | read | `extra` |

## Limits

- MicroPython does not report subscriptions, so there is no subscribe event. `set` with `update` shows whether a peer is subscribed.
- MicroPython cannot fail a write with a chosen error. `denied` always returns 0x08.
- At MTU 517 the board accepts and logs a 513-byte write, which is over the specification's limit. At MTU 23 it refuses one.
- The GATT table cannot change during a connection, so the board cannot reproduce a live change.
- The board forgets pairings when it restarts.
- Ctrl-C on the serial port stops the firmware and gives the MicroPython prompt.
