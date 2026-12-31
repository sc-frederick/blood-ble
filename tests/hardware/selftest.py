#!/usr/bin/env python3
"""Checks that the test board behaves, using BlueZ over D-Bus and none of this library.

Needs a powered adapter, pyserial and the system's PyGObject:
    uv run --no-project --python /usr/bin/python3 --with pyserial python tests/hardware/selftest.py

It connects to, pairs with and removes only the board, whose address it asks for over USB.
"""

import sys
import time

from gi.repository import Gio, GLib

from board import Board

UUID = "92a1{:04x}-f154-4916-8c7e-fcdfdd97f959"
SERVICE = UUID.format(1)
SIG = "0000{:04x}-0000-1000-8000-00805f9b34fb"
# These repeat the firmware's table on purpose, so a mistake there shows up here.
VALUE, WRITE_ONLY, PATTERN, TWIN, NOTIFY, INDICATE, BOTH, DENIED, ENCRYPTED, DESCRIBED, CUSTOM = (
    UUID.format(n) for n in range(0x10, 0x1B)
)
EXTRA, BATTERY, DESCRIPTION = UUID.format(0x21), SIG.format(0x2A19), SIG.format(0x2901)
PATTERN_BYTES = bytes((i * 7 + (i >> 8)) & 0xFF for i in range(512))

ADAPTER = "org.bluez.Adapter1"
DEVICE = "org.bluez.Device1"
CHARACTERISTIC = "org.bluez.GattCharacteristic1"
DESCRIPTOR = "org.bluez.GattDescriptor1"
Variant = GLib.Variant
NO_OPTIONS = Variant("(a{sv})", ({},))


class BluezError(Exception):
    """A failed call. `name` is the D-Bus error name, or None if no reply came in time."""

    def __init__(self, error):
        self.name = Gio.DBusError.get_remote_error(error)
        super().__init__(error.message)


class Bluez:
    """One private bus connection, so its discovery and notification sessions are its own."""

    def __init__(self):
        flags = Gio.DBusConnectionFlags
        self.bus = Gio.DBusConnection.new_for_address_sync(
            Gio.dbus_address_get_for_bus_sync(Gio.BusType.SYSTEM, None),
            flags.AUTHENTICATION_CLIENT | flags.MESSAGE_BUS_CONNECTION, None, None)
        self.signals = []  # (time, path, member, arguments)
        self.bus.signal_subscribe(
            "org.bluez", None, None, None, None, Gio.DBusSignalFlags.NONE,
            lambda _bus, _sender, path, _interface, member, arguments: self.signals.append(
                (time.monotonic(), path, member, arguments.unpack())))

    def call(self, path, interface, method, arguments=None, timeout=20):
        try:
            return self.bus.call_sync("org.bluez", path, interface, method, arguments, None,
                                      Gio.DBusCallFlags.NONE, timeout * 1000, None).unpack()
        except GLib.Error as error:
            raise BluezError(error) from None

    def objects(self):
        return self.call("/", "org.freedesktop.DBus.ObjectManager", "GetManagedObjects")[0]

    def wait(self, condition, timeout=10):
        """Handles signals until `condition` returns something true, which it returns."""
        deadline = time.monotonic() + timeout
        while not (result := condition()) and time.monotonic() < deadline:
            if not GLib.MainContext.default().iteration(False):
                time.sleep(0.002)
        return result

    def changes(self, path, interface, name):
        """The (time, value) of each change to one property seen so far."""
        return [(at, args[1][name]) for at, where, member, args in self.signals
                if where == path and member == "PropertiesChanged" and args[0] == interface and name in args[1]]


class Test:
    def __init__(self, board):
        self.board = board
        self.bluez = Bluez()
        self.failed = 0
        self.adapter = next(path for path, item in self.bluez.objects().items() if ADAPTER in item)
        self.others = self.other_connections()
        self.path = None

    def check(self, name, passed, detail=""):
        self.failed += not passed
        print(f"{'ok  ' if passed else 'FAIL'} {name}" + (f": {detail}" if detail != "" else ""), flush=True)

    def seconds(self, elapsed):
        return "never" if elapsed is None else f"{elapsed:.2f} s"

    def refused(self, name, expected, action):
        try:
            action()
            self.check(name, False, "it succeeded")
        except BluezError as error:
            self.check(name, error.name == expected, f"{error.name}, {str(error).rpartition(': ')[2]}")

    def other_connections(self):
        return {path for path, item in self.bluez.objects().items()
                if item.get(DEVICE, {}).get("Connected") and item[DEVICE]["Address"] != self.board.address}

    def find(self):
        for path, item in self.bluez.objects().items():
            if item.get(DEVICE, {}).get("Address") == self.board.address:
                return path
        return None

    def remove(self):
        path = self.find()
        if path:
            self.bluez.call(self.adapter, ADAPTER, "RemoveDevice", Variant("(o)", (path,)))

    def device(self, name):
        return self.bluez.objects()[self.path][DEVICE].get(name)

    def connect(self):
        """Connects and maps each UUID to the paths and interface that carry it."""
        start = time.monotonic()
        self.bluez.call(self.path, DEVICE, "Connect", timeout=60)
        connected = time.monotonic()
        if not self.bluez.wait(lambda: self.device("ServicesResolved"), 20):
            raise RuntimeError("services were not resolved")
        self.found = {}
        for path, item in sorted(self.bluez.objects().items()):
            for interface in (CHARACTERISTIC, DESCRIPTOR):
                if path.startswith(self.path) and interface in item:
                    self.found.setdefault(item[interface]["UUID"], []).append((path, interface))
        return f"Connect {connected - start:.2f} s, services {time.monotonic() - connected:.2f} s"

    def read(self, uuid, index=0):
        return bytes(self.bluez.call(*self.found[uuid][index], "ReadValue", NO_OPTIONS)[0])

    def write(self, uuid, value, kind="request"):
        options = {"type": Variant("s", kind)}
        self.bluez.call(*self.found[uuid][0], "WriteValue", Variant("(aya{sv})", (value, options)))

    def received(self, *expected):
        """Whether the board logged exactly these (characteristic, bytes) writes, in order."""
        log = []

        def complete():
            log.extend((item["characteristic"], bytes.fromhex(item["hex"])) for item in self.board.send("writes")["writes"])
            return len(log) >= len(expected)

        self.bluez.wait(complete, 5)  # Write commands have no reply, so they may still be on their way.
        return log == list(expected)

    def values(self, uuid):
        return [bytes(value) for _, value in self.bluez.changes(self.found[uuid][0][0], CHARACTERISTIC, "Value")]

    def lost_link(self, action):
        """Runs `action` and returns how long BlueZ took to report the disconnect."""
        self.bluez.signals.clear()
        start = time.monotonic()
        action()
        self.bluez.wait(lambda: any(not value for _, value in self.bluez.changes(self.path, DEVICE, "Connected")), 30)
        drops = [at for at, value in self.bluez.changes(self.path, DEVICE, "Connected") if not value]
        return drops[0] - start if drops else None

    def dropped_by_board(self):
        """Has the board disconnect, and waits until both sides know."""
        self.board.events.clear()
        elapsed = self.lost_link(lambda: self.board.send("disconnect"))
        self.board.wait_event("disconnect")
        return elapsed

    def discovery(self):
        self.remove()
        self.board.send("advertise", manufacturer=[0xFFFF, "0102"], name="", service_data=["180f", "57"])
        filter = {"Transport": Variant("s", "le"), "UUIDs": Variant("as", [SERVICE])}
        self.bluez.call(self.adapter, ADAPTER, "SetDiscoveryFilter", Variant("(a{sv})", (filter,)))
        start = time.monotonic()
        self.bluez.call(self.adapter, ADAPTER, "StartDiscovery")
        try:
            self.path = self.bluez.wait(self.find, 20)
            elapsed = time.monotonic() - start
            if not self.path:
                raise RuntimeError("the board was not discovered")
            seen = self.bluez.objects()[self.path][DEVICE]
        finally:
            self.bluez.call(self.adapter, ADAPTER, "StopDiscovery")
        self.check("discovers the board by its service", SERVICE in seen["UUIDs"], f"{elapsed:.2f} s, RSSI {seen.get('RSSI')}")
        self.check("sees manufacturer and service data",
                   {k: bytes(v) for k, v in seen.get("ManufacturerData", {}).items()} == {0xFFFF: b"\x01\x02"}
                   and {k: bytes(v) for k, v in seen.get("ServiceData", {}).items()} == {SIG.format(0x180F): b"\x57"})

    def values_and_writes(self):
        self.check("connects", True, self.connect())
        self.check("reads a value", self.read(VALUE) == b"hello")
        self.check("reads 512 bytes", self.read(PATTERN) == PATTERN_BYTES)
        self.check("tells twins apart", [self.read(TWIN, 0), self.read(TWIN, 1)] == [b"A", b"B"])
        self.check("reads the battery level", self.read(BATTERY) == b"\x57")
        self.write(VALUE, b"with")
        self.write(VALUE, b"without", "command")
        self.write(WRITE_ONLY, b"")
        self.write(VALUE, PATTERN_BYTES)
        self.check("receives exact writes in order", self.received(
            ("value", b"with"), ("value", b"without"), ("write_only", b""), ("value", PATTERN_BYTES)))
        self.check("reads back 512 written bytes", self.read(VALUE) == PATTERN_BYTES)
        burst = [bytes([i]) * 20 for i in range(100)]
        for value in burst:
            self.write(WRITE_ONLY, value, "command")
        self.check("receives 100 commands in order", self.received(*(("write_only", value) for value in burst)))
        self.check("reads the user description", self.read(DESCRIPTION) == b"Test value")
        self.write(CUSTOM, b"changed")
        self.check("writes a descriptor", self.read(CUSTOM) == b"changed" and self.received(("custom", b"changed")))

    def errors_and_delays(self):
        self.refused("denies a read", "org.bluez.Error.NotAuthorized", lambda: self.read(DENIED))
        self.refused("denies a write", "org.bluez.Error.NotAuthorized", lambda: self.write(DENIED, b"x"))
        self.check("logs no denied write", self.received())
        self.refused("rejects a write to a read-only value", "org.bluez.Error.NotPermitted", lambda: self.write(PATTERN, b"x"))
        self.board.send("behave", characteristic="value", read_error=0x81)
        self.refused("returns a chosen ATT error", "org.bluez.Error.Failed", lambda: self.read(VALUE))
        self.board.send("behave", characteristic="value", delay_ms=1000)
        for name, action in (("read", lambda: self.read(VALUE)), ("write", lambda: self.write(VALUE, b"slow"))):
            start = time.monotonic()
            action()
            elapsed = time.monotonic() - start
            self.check(f"delays a {name}", 1 <= elapsed < 2, f"{elapsed:.2f} s")
        self.board.send("behave", characteristic="value")
        self.received()

    def subscriptions(self):
        for uuid in (NOTIFY, INDICATE, BOTH):
            self.bluez.call(*self.found[uuid][0], "StartNotify")
        for kind, name, uuid, count, size in (
            ("notify", "notify", NOTIFY, 500, 20), ("notify", "notify", NOTIFY, 50, 512),
            ("indicate", "indicate", INDICATE, 10, 20), ("notify", "both", BOTH, 10, 4), ("indicate", "both", BOTH, 5, 4),
        ):
            self.bluez.signals.clear()
            self.board.events.clear()
            self.board.send(kind, characteristic=name, count=count, size=size)
            sent = self.board.wait_event("sent", timeout=30)
            self.bluez.wait(lambda: len(self.values(uuid)) >= count, 3)
            got = self.values(uuid)
            expected = [i.to_bytes(4, "little") + bytes((i + j) & 0xFF for j in range(4, size)) for i in range(count)]
            confirmed = sum(event["event"] == "confirmed" and event["status"] == 0 for event in self.board.events)
            self.check(f"{kind} on {name} has no gap", sent["complete"] and got == expected,
                       f"{len(got)} of {count} x {size} bytes in {sent['ms']} ms")
            if kind == "indicate":
                self.check(f"confirms each indication on {name}", confirmed == count, f"{confirmed} of {count}")
        self.bluez.signals.clear()
        self.board.send("set", characteristic="notify", hex="aa", update=True)
        self.bluez.wait(lambda: self.values(NOTIFY), 2)
        self.check("sends an update to a subscriber", self.values(NOTIFY) == [b"\xaa"])

    def link_loss(self):
        # The board starts advertising again by itself after a disconnect.
        elapsed = self.dropped_by_board()
        self.check("reports a clean disconnect", elapsed is not None and elapsed < 0.5, self.seconds(elapsed))
        self.connect()
        elapsed = self.lost_link(self.board.reset)
        self.check("reports a reset board", elapsed is not None, self.seconds(elapsed))

    def small_packets(self):
        self.board.send("mtu", mtu=23)
        self.board.send("advertise")
        self.connect()
        self.check("reads 512 bytes in pieces", self.read(PATTERN) == PATTERN_BYTES)
        self.write(VALUE, PATTERN_BYTES)
        self.check("writes 512 bytes in pieces", self.received(("value", PATTERN_BYTES)))
        self.board.send("mtu", mtu=517)
        self.dropped_by_board()

    def table_change(self):
        for extra in (True, False):
            self.board.send("advertise", on=False)
            self.board.send("table", extra=extra)
            self.board.send("advertise")
            self.connect()
            self.check(f"{'adds' if extra else 'removes'} a service between connections", (EXTRA in self.found) == extra)
            if not extra:
                break  # Stay connected for the next step.
            self.dropped_by_board()

    def encryption(self):
        self.bluez.call(self.path, DEVICE, "Pair", timeout=40)
        self.check("reads an encrypted value once paired", self.read(ENCRYPTED) == b"secret")

    def clean_up(self):
        # Removing a device also disconnects it. One step that fails must not prevent the next.
        for name, step in (("BlueZ", self.remove), ("board", lambda: self.board.send("advertise", on=False))):
            try:
                step()
            except Exception as error:
                self.check(f"cleans up the {name}", False, repr(error))
        self.check("removes the board from BlueZ", self.find() is None)
        self.check("leaves other connections alone", self.others <= self.other_connections(), f"{len(self.others)} others")


def main():
    start = time.monotonic()
    with Board() as board:
        board.send("disconnect")
        board.reset()  # Start from a known state.
        test = Test(board)
        try:
            for step in (test.discovery, test.values_and_writes, test.errors_and_delays, test.subscriptions, test.link_loss,
                         test.small_packets, test.table_change, test.encryption):
                step()
        finally:
            test.clean_up()
    print(f"{'failed: ' + str(test.failed) if test.failed else 'all passed'} in {time.monotonic() - start:.0f} s")
    return 1 if test.failed else 0


if __name__ == "__main__":
    sys.exit(main())
