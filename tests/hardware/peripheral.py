"""A scriptable GATT server for hardware tests. Runs on an ESP32 with MicroPython as main.py.

It reads one JSON command per line on USB serial and answers each with one JSON line, repeating the
command's "id". Lines with an "event" key are unsolicited. Ctrl-C stops it and leaves the normal
MicroPython prompt. README.md lists the commands and events.
"""

import binascii
import bluetooth
import hashlib
import json
import machine
import select
import struct
import sys
import time

READ, COMMAND, WRITE, NOTIFY, INDICATE = 0x02, 0x04, 0x08, 0x10, 0x20
# NimBLE takes these permissions in the bits above the characteristic properties.
READ_ENCRYPTED, READ_AUTHORIZED, WRITE_ENCRYPTED, WRITE_AUTHORIZED = 0x200, 0x800, 0x1000, 0x4000

CONNECT, DISCONNECT, GATT_WRITE, GATT_READ, INDICATE_DONE, MTU, ENCRYPTION = 1, 2, 3, 4, 20, 21, 28

LIMIT = 512  # The longest attribute value the Bluetooth specification allows.
BUFFER = 600  # Longer than the limit, so an oversized write shows in the log instead of being cut short.
SERVICE_CHANGED = 8  # The handle NimBLE gives this characteristic, ahead of the services below.


def uuid(n):
    return bluetooth.UUID("92a1%04x-f154-4916-8c7e-fcdfdd97f959" % n)


# Name, UUID, flags and starting value. A "/" marks a descriptor of the characteristic above it.
TEST_SERVICE = (
    ("value", uuid(0x10), READ | WRITE | COMMAND, b"hello"),
    ("write_only", uuid(0x11), WRITE | COMMAND, b""),
    ("pattern", uuid(0x12), READ, bytes((i * 7 + (i >> 8)) & 0xFF for i in range(LIMIT))),
    ("twin_a", uuid(0x13), READ, b"A"),
    ("twin_b", uuid(0x13), READ, b"B"),
    ("notify", uuid(0x14), READ | NOTIFY, b""),
    ("indicate", uuid(0x15), READ | INDICATE, b""),
    ("both", uuid(0x16), READ | NOTIFY | INDICATE, b""),
    ("denied", uuid(0x17), READ | WRITE | READ_AUTHORIZED | WRITE_AUTHORIZED, b""),
    ("encrypted", uuid(0x18), READ | WRITE | READ_ENCRYPTED | WRITE_ENCRYPTED, b"secret"),
    ("described", uuid(0x19), READ, b"described"),
    ("/description", bluetooth.UUID(0x2901), READ, b"Test value"),
    ("/custom", uuid(0x1A), READ | WRITE, b"custom"),
)
BATTERY_SERVICE = (("battery", bluetooth.UUID(0x2A19), READ | NOTIFY, b"\x57"),)
EXTRA_SERVICE = (("extra", uuid(0x21), READ, b"extra"),)

ble = bluetooth.BLE()
handles = {}  # name -> value handle
names = {}  # value handle -> name
connection = None
events = []  # Filled by the interrupt handler and printed by the main loop.
writes = []  # (name, bytes) in arrival order
delays = {}  # value handle -> milliseconds before a read or write is answered
errors = {}  # value handle -> ATT error for reads
advertisement = None  # Arguments for gap_advertise while advertising is on.
stream = None  # The notify or indicate command in progress.
confirmed = None  # Status of the last indication, or None while one is outstanding.


def on_event(event, data):
    global connection, confirmed
    if event == GATT_READ:
        time.sleep_ms(delays.get(data[1], 0))
        return errors.get(data[1], 0)
    if event == GATT_WRITE:
        # Take the bytes now, before a later write can replace them.
        value = ble.gatts_read(data[1])
        writes.append((names[data[1]], value))
        events.append({"event": "write", "characteristic": names[data[1]], "size": len(value)})
        time.sleep_ms(delays.get(data[1], 0))
    elif event == CONNECT:
        connection = data[0]
        events.append({"event": "connect"})
    elif event == DISCONNECT:
        connection = None
        events.append({"event": "disconnect"})
    elif event == INDICATE_DONE:
        confirmed = data[2]
        events.append({"event": "confirmed", "characteristic": names.get(data[1]), "status": data[2]})
    elif event == MTU:
        events.append({"event": "mtu", "mtu": data[1]})
    elif event == ENCRYPTION:
        events.append({"event": "encryption", "encrypted": data[1], "bonded": data[3]})


def register(extra):
    services = [(uuid(1), TEST_SERVICE), (bluetooth.UUID(0x180F), BATTERY_SERVICE)]
    if extra:
        services.append((uuid(0x20), EXTRA_SERVICE))
    table = []
    for service, rows in services:
        characteristics = []
        for name, id, flags, _ in rows:
            if name[0] == "/":
                characteristics[-1][2].append((id, flags))
            else:
                characteristics.append((id, flags, []))
        table.append((service, characteristics))
    registered = ble.gatts_register_services(table)
    handles.clear()
    names.clear()
    delays.clear()
    errors.clear()
    for (_, rows), group in zip(services, registered):
        for (name, _, flags, value), handle in zip(rows, group):
            name = name.lstrip("/")
            handles[name] = handle
            names[handle] = name
            ble.gatts_set_buffer(handle, BUFFER)
            ble.gatts_write(handle, value)


def handle_of(command):
    name = command["characteristic"]
    if name not in handles:
        raise ValueError("unknown characteristic " + name)
    return handles[name]


def info(command):
    kind, address = ble.config("mac")
    with open(__file__, "rb") as file:
        digest = hashlib.sha256(file.read()).digest()
    return {
        "address": binascii.hexlify(address, ":").decode().upper(),
        "address_type": "random" if kind else "public",
        "sha256": binascii.hexlify(digest).decode(),
        "connected": connection is not None,
        "advertising": advertisement is not None and connection is None,
        "mtu": ble.config("mtu"),
        "handles": handles,
        "reset_cause": machine.reset_cause(),
    }


def advertise(command):
    """Fills the advertisement, then the scan response with the fields that did not fit."""
    global advertisement
    if not command.get("on", True):
        advertisement = None
        ble.gap_advertise(None)
        return {}
    fields = [(0x01, b"\x06")]  # LE only, generally discoverable.
    for text in command.get("services", [str(uuid(1))[6:-2]]):
        id = bytes(bluetooth.UUID(int(text, 16) if len(text) == 4 else text))
        fields.append((0x03 if len(id) == 2 else 0x07, id))
    if "manufacturer" in command:
        company, data = command["manufacturer"]
        fields.append((0xFF, struct.pack("<H", company) + binascii.unhexlify(data)))
    if "service_data" in command:
        text, data = command["service_data"]
        id = bytes(bluetooth.UUID(int(text, 16) if len(text) == 4 else text))
        fields.append((0x16 if len(id) == 2 else 0x21, id + binascii.unhexlify(data)))
    if command.get("name", "Test board"):
        fields.append((0x09, command.get("name", "Test board").encode()))
    packets = [b"", b""]
    for kind, data in fields:
        field = bytes((len(data) + 1, kind)) + data
        i = 0 if len(packets[0]) + len(field) <= 31 else 1
        packets[i] += field
        if len(packets[i]) > 31:
            raise ValueError("advertisement too long")
    advertisement = (command.get("interval_ms", 100) * 1000, packets[0], packets[1], command.get("connectable", True))
    ble.gap_advertise(None)
    if connection is None:
        start_advertising()
    return {"advertisement": binascii.hexlify(packets[0]).decode(), "scan_response": binascii.hexlify(packets[1]).decode()}


def start_advertising():
    interval, data, response, connectable = advertisement
    ble.gap_advertise(interval, data, resp_data=response, connectable=connectable)


def disconnect(command):
    return {"disconnected": connection is not None and ble.gap_disconnect(connection)}


def reset(command):
    # The radio stops without telling the peer, and stays off the air until the next "advertise".
    return machine.reset


def start_stream(command):
    global stream, confirmed
    if connection is None:
        raise ValueError("not connected")
    if stream:
        raise ValueError("a stream is already running")
    size = command.get("size", 4)
    if not 4 <= size <= LIMIT:
        raise ValueError("size must be 4 to 512")
    stream = {
        "kind": command["cmd"],
        "characteristic": command["characteristic"],
        "handle": handle_of(command),
        "count": command.get("count", 1),
        "interval": command.get("interval_ms", 0),
        "size": size,
        "sent": 0,
        "next": time.ticks_ms(),
        "start": time.ticks_ms(),
    }
    confirmed = 0
    return {}


def step_stream():
    """Sends the next value if it is due. Every value starts with its number, little-endian."""
    global stream, confirmed
    s = stream
    done = s["sent"] == s["count"] and confirmed is not None
    if done or connection is None:
        stream = None
        events.append({"event": "sent", "characteristic": s["characteristic"], "count": s["sent"], "complete": done, "ms": time.ticks_diff(time.ticks_ms(), s["start"])})
        return
    if confirmed is None or time.ticks_diff(time.ticks_ms(), s["next"]) < 0:
        return
    n = s["sent"]
    value = struct.pack("<I", n) + bytes((n + i) & 0xFF for i in range(4, s["size"]))
    try:
        if s["kind"] == "indicate":
            confirmed = None
            ble.gatts_indicate(connection, s["handle"], value)
        else:
            ble.gatts_notify(connection, s["handle"], value)
    except OSError:
        # The radio's buffers are full, or the link just dropped. Try the same value again.
        confirmed = 0
        s["next"] = time.ticks_add(time.ticks_ms(), 5)
        return
    s["sent"] += 1
    s["next"] = time.ticks_add(s["next"], s["interval"])


def set_value(command):
    """With "update", also sends the value, but only to a peer that subscribed."""
    ble.gatts_write(handle_of(command), binascii.unhexlify(command["hex"]), command.get("update", False))
    return {}


def get_writes(command):
    taken = writes[:]
    del writes[: len(taken)]
    return {"writes": [{"characteristic": name, "hex": binascii.hexlify(value).decode()} for name, value in taken]}


def behave(command):
    handle = handle_of(command)
    delays[handle] = command.get("delay_ms", 0)
    errors[handle] = command.get("read_error", 0)
    return {}


def set_mtu(command):
    ble.config(mtu=command["mtu"])
    return {}


def set_address(command):
    """Uses a random static address, or the chip's own. A restart also brings that one back."""
    ble.config(addr_mode=1 if command.get("random") else 0)
    kind, address = ble.config("mac")
    return {"address": binascii.hexlify(address, ":").decode().upper()}


def table(command):
    register(command.get("extra", False))
    return {"handles": handles}


def service_changed(command):
    # MicroPython has no call for this, but the indication is an ordinary one on a known handle.
    if connection is None:
        raise ValueError("not connected")
    ble.gatts_indicate(connection, SERVICE_CHANGED, struct.pack("<HH", command.get("start", 1), command.get("end", 0xFFFF)))
    return {}


COMMANDS = {
    "info": info,
    "advertise": advertise,
    "disconnect": disconnect,
    "reset": reset,
    "notify": start_stream,
    "indicate": start_stream,
    "set": set_value,
    "writes": get_writes,
    "behave": behave,
    "mtu": set_mtu,
    "address": set_address,
    "table": table,
    "service_changed": service_changed,
}


def answer(line):
    """Runs one command. Returns what to do after the answer has left the board, if anything."""
    after = None
    try:
        command = json.loads(line)
        reply = {"id": command.get("id"), "ok": True}
    except (ValueError, AttributeError):
        print(json.dumps({"id": None, "ok": False, "error": "not a JSON object"}))
        return None
    try:
        if command.get("cmd") not in COMMANDS:
            raise ValueError("unknown command")
        result = COMMANDS[command["cmd"]](command)
        if callable(result):
            after = result
        else:
            reply.update(result)
    except Exception as error:
        reply = {"id": command.get("id"), "ok": False, "error": repr(error)}
    print(json.dumps(reply))
    return after


def main():
    ble.active(True)
    ble.config(mtu=517, gap_name="Test board")
    ble.irq(on_event)
    register(False)
    poll = select.poll()
    poll.register(sys.stdin, select.POLLIN)
    print(json.dumps({"event": "ready", "reset_cause": machine.reset_cause()}))
    line = ""
    while True:
        while events:
            event = events.pop(0)
            print(json.dumps(event))
            if event["event"] == "disconnect" and advertisement:
                start_advertising()
        if stream:
            step_stream()
        if poll.poll(0 if stream else 5):
            char = sys.stdin.read(1)
            if char != "\n":
                line += char
            elif line.strip():
                after = answer(line)
                line = ""
                if after:
                    time.sleep_ms(100)  # Let the answer leave the USB buffer.
                    after()


if __name__ == "__main__":
    try:
        main()
    finally:
        ble.active(False)
