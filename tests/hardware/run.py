#!/usr/bin/env python3
"""Tests the library on real radios: this machine's adapter and the test board.

Needs what selftest.py needs, and the probe:
    blood build --dev hw_probe.main -o out/hw_probe
    uv run --no-project --python /usr/bin/python3 --with pyserial python tests/hardware/run.py out/hw_probe [STEP...]

It connects to, disconnects and removes only the board. Everything the library does is checked from
outside it, by the board or through a separate D-Bus connection.
"""

import os
import subprocess
import sys
import threading
import time

from board import Board, BoardError
from selftest import ADAPTER, BATTERY, BOTH, CUSTOM, DENIED, DESCRIBED, DESCRIPTION, DEVICE, EXTRA, INDICATE, NOTIFY, \
    PATTERN, PATTERN_BYTES, SERVICE, SIG, TWIN, VALUE, WRITE_ONLY, Bluez, BluezError, Variant

VIRTUAL = os.environ.get("BLE_BOARD") == "virtual"  # See tests/bluez/run.sh.


class Probe:
    """One run of the probe, and so one instance of the BlueZ backend."""

    def __init__(self, program, address):
        self.process = subprocess.Popen([program, address], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)

    def begin(self, *words):
        self.process.stdin.write(" ".join(map(str, words)) + "\n")

    def finish(self, timeout=90):
        """Returns (milliseconds, whether it worked, the result or error)."""
        timer = threading.Timer(timeout, self.process.kill)
        timer.start()
        line = self.process.stdout.readline()
        timer.cancel()
        if not line:
            raise RuntimeError("the probe ended or did not answer")
        took, status, *rest = line.rstrip("\n").split(" ", 2)
        return int(took), status == "ok", rest[0] if rest else ""

    def __call__(self, *words):
        self.begin(*words)
        return self.finish()

    def close(self):
        self.process.stdin.close()
        try:
            self.process.wait(10)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()


class Suite:
    def __init__(self, program, board):
        self.program, self.board, self.bluez = program, board, Bluez()
        self.failed = self.count = 0
        self.probe = Probe(program, board.address)
        self.adapter = next(path for path, item in self.bluez.objects().items() if ADAPTER in item)
        self.others = self.other_connections()
        self.others_scan = self.discovering()

    def check(self, name, passed, detail=""):
        self.count += 1
        self.failed += not passed
        print(f"{'ok  ' if passed else 'FAIL'} {name}" + (f": {detail}" if detail != "" else ""), flush=True)

    def expect(self, name, words, result, within=None):
        """Runs a probe command that must succeed with `result`."""
        took, ok, got = self.probe(*words)
        self.check(name, ok and got == result and (within is None or within[0] <= took <= within[1]), f"{took} ms" + ("" if ok and got == result else f", {got[:200]}"))

    def fails(self, name, words, error, within=None):
        self.failed_as(name, self.probe(*words), error, within)

    def failed_as(self, name, outcome, error, within=None):
        took, ok, got = outcome
        self.check(name, not ok and error in got and (within is None or within[0] <= took <= within[1]), f"{took} ms, {got[:160]}")

    def other_connections(self):
        return {path for path, item in self.bluez.objects().items()
                if item.get(DEVICE, {}).get("Connected") and item[DEVICE]["Address"] != self.board.address}

    def entry(self):
        for path, item in self.bluez.objects().items():
            if item.get(DEVICE, {}).get("Address") == self.board.address:
                return path, item[DEVICE]
        return None, {}

    def remove(self):
        path, _ = self.entry()
        if path:
            self.bluez.call(self.adapter, ADAPTER, "RemoveDevice", Variant("(o)", (path,)))

    def discovering(self):
        return self.bluez.objects()[self.adapter][ADAPTER]["Discovering"]

    def scan_ended(self, name):
        """BlueZ shows only whether any program scans, so this says nothing if another one already did."""
        if self.others_scan:
            print(f"skip {name}: another program was scanning at the start")
        else:
            self.check(name, self.bluez.wait(lambda: not self.discovering(), 5))

    def writes(self, count=0):
        """Takes what the board has received, once that is `count` writes or five seconds have passed."""
        found, end = [], time.monotonic() + 5
        while True:
            time.sleep(0.3)  # Commands have no reply to wait for.
            found += [(item["characteristic"], bytes.fromhex(item["hex"])) for item in self.board.send("writes")["writes"]]
            if len(found) >= count or time.monotonic() > end:
                return found

    def sightings(self, count, timeout=5000):
        found = []
        while len(found) < count:
            _, ok, got = self.probe("sighting", timeout)
            if not ok:
                break
            found.append(got)
        return found

    def discover(self):
        """Makes BlueZ know the board and leaves it advertising."""
        self.board.send("advertise")
        self.probe("scan", SERVICE, 4, "-")
        self.probe("sighting", 20000)
        self.probe("stop_scan")

    def connected(self):
        """Starts a step connected, whatever the one before it left."""
        if self.probe("attached")[2] != "true":
            if not self.entry()[0]:
                self.discover()
            self.board.send("advertise")
            took, ok, got = self.probe("connect", 30000)
            if not ok:
                raise RuntimeError(f"could not connect: {got}")

    # Steps, in order. Each starts from any state.

    def scanning(self):
        self.probe("disconnect", 5000)
        self.remove()
        self.board.send("advertise", manufacturer=[0xFFFF, "0102"], name="", service_data=["180f", "57"])
        self.expect("starts a scan", ("scan", SERVICE, 8, "-"), "scanning")
        self.fails("refuses a second scan", ("scan", SERVICE, 8, "-"), "Busy")
        took, ok, got = self.probe("sighting", 20000)
        rssi = int(got.split()[0][5:]) if ok else 0
        self.check("finds the board", ok and f"service={SERVICE}" in got and (VIRTUAL or -100 < rssi < 0), f"{took} ms, RSSI {rssi}")
        seen = [got, *self.sightings(4)]
        self.check("decodes manufacturer and service data", any("company65535=0102" in s and f"data-{SIG.format(0x180F)}=57" in s for s in seen), seen[-1])
        if VIRTUAL:
            print("skip checks of repeated sightings, silence and signal strength: btvirt reports no strength")
        else:
            self.check("reports the board again", len(seen) == 5, f"{len(seen)} sightings")
        self.board.send("advertise", manufacturer=[0xFFFF, "0304"], name="")
        end = time.monotonic() + 5
        while "company65535=0304" not in seen[-1] and time.monotonic() < end:
            seen += self.sightings(1)
        self.check("sees new manufacturer data", "company65535=0304" in seen[-1])
        self.board.send("advertise", on=False)
        time.sleep(1)
        self.sightings(4, 100)
        VIRTUAL or self.fails("hears nothing once the board is quiet", ("sighting", 2000), "TimedOut", (2000, 2200))
        self.probe("stop_scan")
        self.board.send("advertise", name="Test board")
        self.expect("scans again at once", ("scan", SERVICE, 8, "-"), "scanning")
        name, end, seen = f"name={b'Test board'.hex()}", time.monotonic() + 12, ""
        while name not in seen and time.monotonic() < end:
            seen = self.probe("sighting", 1000)[2]
        self.check("sees the name from the scan response", name in seen)
        self.probe("stop_scan")
        self.probe("scan", SERVICE, 8, -90)
        VIRTUAL or self.check("sees the board through a signal filter", len(self.sightings(1)) == 1)
        self.probe("stop_scan")
        self.probe("scan", SERVICE, 8, 0)
        VIRTUAL or self.fails("drops sightings weaker than the filter allows", ("sighting", 2000), "TimedOut")
        self.probe("stop_scan")
        self.scan_ended("stops scanning")

    def reading(self):
        self.discover()
        took, ok, got = self.probe("connect", 30000)
        self.check("connects", ok and self.entry()[1].get("Connected"), f"{took} ms, {got}")
        self.expect("reads a value", ("read", VALUE, 5000), b"hello".hex())
        self.expect("reads 512 bytes", ("read", PATTERN, 5000), PATTERN_BYTES.hex())
        self.expect("reads the first twin", ("read", TWIN, 5000), b"A".hex())
        self.expect("reads the second twin", ("read", TWIN + "#1", 5000), b"B".hex())
        self.expect("reads the battery level", ("read", BATTERY, 5000), "57")
        self.expect("overlaps reads of one value", ("read_many", TWIN + "#1", 8, b"B".hex()), "ok=8 of 8")
        self.fails("refuses to read a value that was never found", ("read", EXTRA, 5000), "no such")

    def writing(self):
        self.connected()
        self.writes()
        got = self.probe("properties", VALUE)[2]
        limit = int(got.split("max=")[1])
        self.check("knows the write modes and packet size", got.startswith("read=true write=true command=true notify=false") and limit > 20, got)
        self.expect("writes with a response", ("write", VALUE, b"with".hex(), "request", 5000), "written")
        self.expect("writes without a response", ("write", VALUE, b"without".hex(), "command", 5000), "written")
        self.expect("writes an empty value", ("write", WRITE_ONLY, "-", "request", 5000), "written")
        self.expect("writes 512 bytes", ("write", VALUE, PATTERN_BYTES.hex(), "request", 5000), "written")
        largest = min(limit, 512)
        self.expect("writes the longest command", ("write", WRITE_ONLY, "ab" * largest, "command", 5000), "written")
        self.fails("refuses 513 bytes", ("write", VALUE, "00" * 513, "request", 5000), "InvalidValueLength")
        got = self.writes(5)
        self.check("the board received those writes in order", got == [
            ("value", b"with"), ("value", b"without"), ("write_only", b""), ("value", PATTERN_BYTES), ("write_only", b"\xab" * largest)], len(got))
        self.expect("reads back 512 written bytes", ("read", VALUE, 5000), PATTERN_BYTES.hex())
        self.expect("sends 100 commands", ("write_burst", WRITE_ONLY, 100, 20), "written")
        self.check("the board received all 100 in order", self.writes(100) == [("write_only", bytes([n]) * 20) for n in range(100)])
        self.fails("refuses to write a read-only value", ("write", PATTERN, "00", "request", 5000), "Unsupported")

    def descriptors(self):
        self.connected()
        self.writes()
        self.expect("lists descriptors", ("descriptors", DESCRIBED), f"{DESCRIPTION} {CUSTOM}")
        self.expect("reads a description", ("read_descriptor", f"{DESCRIBED}/{DESCRIPTION}", 5000), b"Test value".hex())
        self.expect("writes a descriptor", ("write_descriptor", f"{DESCRIBED}/{CUSTOM}", b"changed".hex(), 5000), "written")
        self.expect("reads it back", ("read_descriptor", f"{DESCRIBED}/{CUSTOM}", 5000), b"changed".hex())
        self.check("the board received the descriptor", self.writes() == [("custom", b"changed")])
        took, ok, got = self.probe("write_descriptor", f"{DESCRIBED}/{DESCRIPTION}", "00", 5000)
        self.check("the board refuses a read-only descriptor", not ok and "NotPermitted" in got, got)

    def failures(self):
        self.connected()
        self.writes()
        self.fails("reports a denied read", ("read", DENIED, 5000), "NotPermitted")
        self.fails("reports a denied write", ("write", DENIED, "00", "request", 5000), "NotPermitted")
        self.board.send("behave", characteristic="value", read_error=0x81)
        took, ok, got = self.probe("read", VALUE, 5000)
        self.check("reports an application error", not ok and "Rejected { code: 129 }" in got, got)
        self.board.send("behave", characteristic="value", delay_ms=1500)
        self.fails("times out on a slow read", ("read", VALUE, 300), "TimedOut", (300, 400))
        self.expect("reads another value after it", ("read", TWIN, 10000), b"A".hex())
        self.expect("cancels a slow read", ("read_cancel", VALUE, 300), "cancelled", (300, 400))
        self.expect("reads another value after that", ("read", TWIN, 10000), b"A".hex())
        self.fails("times out on a slow write", ("write", VALUE, "0102", "request", 300), "TimedOut", (300, 400))
        self.expect("reads after it", ("read", TWIN, 10000), b"A".hex())
        self.check("the timed-out write still arrived once", self.writes() == [("value", b"\x01\x02")])
        self.board.send("behave", characteristic="value")

    def streams(self):
        self.connected()
        for kind, name, uuid, count, size in (("notify", "notify", NOTIFY, 500, 20), ("notify", "notify", NOTIFY, 50, 512), ("indicate", "indicate", INDICATE, 20, 20),
                                              ("notify", "both", BOTH, 10, 4), ("indicate", "both", BOTH, 5, 4)):
            self.expect(f"subscribes to {name}", ("subscribe", uuid, 512, 5000), "subscribed")
            self.board.events.clear()
            self.board.send(kind, characteristic=name, count=count, size=size)
            self.expect(f"receives {count} x {size} bytes by {kind} on {name}", ("count", uuid, count, 5000), f"received={count} lost=0 first=0")
            self.board.wait_event("sent", timeout=30)
            if kind == "indicate":
                confirmed = sum(e["event"] == "confirmed" and e["status"] == 0 for e in self.board.events)
                self.check(f"every indication on {name} was confirmed", confirmed == count, confirmed)
            self.probe("unsubscribe", uuid)
        self.probe("subscribe", NOTIFY, 10, 5000)
        self.board.send("notify", characteristic="notify", count=100, size=20)
        self.board.wait_event("sent", timeout=30)
        time.sleep(0.5)
        self.expect("counts what did not fit", ("count", NOTIFY, 100, 1000), "received=10 lost=90 first=0")
        self.fails("refuses a second subscription", ("subscribe", NOTIFY, 10, 5000), "Busy")
        self.probe("unsubscribe", NOTIFY)
        self.fails("has nothing left after closing", ("next", NOTIFY, 100), "StaleHandle")

    def link_loss(self):
        for name, action, limit in (("a disconnect", lambda: self.board.send("disconnect"), 1000), ("a reset", self.board.reset, 10000)):
            self.connected()
            self.probe("remember", VALUE)
            self.expect(f"subscribes before {name}", ("subscribe", NOTIFY, 8, 5000), "subscribed")
            self.board.send("behave", characteristic="value", delay_ms=0)
            self.probe.begin("next", NOTIFY, 40000)
            time.sleep(0.2)
            action()
            self.failed_as(f"{name} ends a waiting call", self.probe.finish(), "StaleHandle", (150, limit))
            self.expect(f"{name} ends the session", ("attached",), "false")
            self.connected()
            self.fails(f"an id from before {name} stays stale", ("read_old",), "StaleHandle")
            self.expect(f"reads again after {name}", ("read", TWIN, 5000), b"A".hex())
            self.probe("subscribe", NOTIFY, 8, 5000)
            self.board.send("notify", characteristic="notify", count=5)
            self.expect(f"receives again after {name}", ("count", NOTIFY, 5, 3000), "received=5 lost=0 first=0")
            self.probe("unsubscribe", NOTIFY)
        self.probe("remember", VALUE)
        self.board.send("behave", characteristic="value", delay_ms=1500)
        self.probe.begin("read_old")
        time.sleep(0.3)
        self.board.send("disconnect", timeout=10)
        self.failed_as("a disconnect ends a waiting read", self.probe.finish(), "StaleHandle", (250, 4000))
        self.connected()

    def connecting(self):
        self.connected()
        self.probe("remember", VALUE)
        self.expect("disconnects", ("disconnect", 5000), "disconnected")
        self.expect("the session has ended", ("attached",), "false")
        self.fails("the old id is stale", ("read_old",), "StaleHandle")
        self.check("BlueZ agrees", not self.entry()[1]["Connected"])
        self.fails("reports a second disconnect", ("disconnect", 5000), "NotConnected")
        self.fails("attaching does not connect", ("attach", 5000), "NotConnected")
        good, times = 0, []
        for _ in range(10):
            took, ok, _ = self.probe("connect", 30000)
            good += ok and self.probe("read", VALUE, 5000)[1] and self.probe("disconnect", 5000)[1]
            times.append(took)
        self.check("connects and disconnects ten times", good == 10, f"{good} of 10, {min(times)} to {max(times)} ms")
        self.board.send("advertise", on=False)
        for name, words, error in (("timed-out", ("connect", 2000), "TimedOut"), ("cancelled", ("connect_cancel", 2000), "cancelled")):
            took, _, got = self.probe(*words)
            self.check(f"stops a {name} connection in time", error in got and 2000 <= took < 2300, f"{took} ms, {got}")
            time.sleep(0.5)  # BlueZ can lose the race with a device that answers during the cancellation.
            self.board.send("advertise")
            time.sleep(4)
            self.check(f"a {name} connection does not complete later", not self.entry()[1].get("Connected") and not self.board.send("info")["connected"])
            self.discover()  # BlueZ forgets an unpaired device whose connection failed.
            self.board.send("advertise", on=False)
        took, ok, got = self.probe("connect", 60000)
        self.check("reports a device that never answers", not ok and "ConnectFailed" in got, f"{took} ms, {got}")
        self.fails("the next attempt needs a scan", ("connect", 5000), "DeviceNotFound")
        self.discover()
        self.expect("connects after those failures", ("connect", 30000), "attached")
        self.expect("scans while connected", ("scan", "-", 64, "-", "any"), "scanning")
        self.expect("reads while scanning", ("read", TWIN, 5000), b"A".hex())
        self.expect("disconnects while scanning", ("disconnect", 5000), "disconnected")
        self.expect("connects while scanning", ("connect", 30000), "attached")
        self.probe("stop_scan")

    def leaving(self):
        """A program that ends without closing anything must leave nothing behind but the connection."""
        self.connected()
        self.probe("scan", SERVICE, 8, "-")
        self.probe("subscribe", NOTIFY, 8, 5000)
        self.probe.process.kill()
        self.probe.process.wait()
        path, device = self.entry()
        notifying = lambda: any(item.get("org.bluez.GattCharacteristic1", {}).get("Notifying") for p, item in self.bluez.objects().items() if p.startswith(path))
        self.check("a killed program's notifications stop", self.bluez.wait(lambda: not notifying(), 5))
        self.scan_ended("its scan stops")
        self.check("the connection stays", self.entry()[1]["Connected"])
        self.probe = Probe(self.program, self.board.address)
        self.expect("a new program attaches", ("attach", 5000), "attached")
        self.expect("and reads", ("read", TWIN, 5000), b"A".hex())

    def small_packets(self):
        self.connected()
        self.board.send("mtu", mtu=23)
        self.probe("disconnect", 5000)
        self.connected()
        self.check("knows the small packet size", self.probe("properties", VALUE)[2].endswith("max=20"), self.probe("properties", VALUE)[2])
        self.fails("refuses a command that does not fit", ("write", VALUE, "00" * 21, "command", 5000), "InvalidValueLength")
        self.expect("reads 512 bytes in pieces", ("read", PATTERN, 20000), PATTERN_BYTES.hex())
        self.writes()
        self.expect("writes 512 bytes in pieces", ("write", VALUE, PATTERN_BYTES.hex(), "request", 20000), "written")
        self.check("the board received them", self.writes() == [("value", PATTERN_BYTES)])
        self.board.send("mtu", mtu=517)
        self.probe("disconnect", 5000)

    def set_table(self, extra):
        """The board refuses for a moment after a disconnect."""
        for left in reversed(range(20)):
            try:
                return self.board.send("table", extra=extra)
            except BoardError:
                if not left:
                    raise
                time.sleep(0.25)

    def changed_services(self):
        self.connected()
        self.check("starts without the extra service", self.probe("read", EXTRA, 5000)[2].find("no such") >= 0)
        self.probe("disconnect", 5000)
        self.board.send("advertise", on=False)
        self.set_table(True)
        self.connected()
        self.expect("finds a service added between connections", ("read", EXTRA, 5000), b"extra".hex())
        self.probe("disconnect", 5000)
        self.board.send("advertise", on=False)
        self.set_table(False)
        self.connected()
        self.check("does not find one that was removed", "no such" in self.probe("read", EXTRA, 5000)[2])

    def move(self, random):
        """Gives the board another address, so that it is a different device to BlueZ."""
        self.probe("disconnect", 10000)
        self.probe.close()
        self.remove()
        self.board.send("advertise", on=False)
        self.board.address = self.board.send("address", random=random)["address"]
        self.probe = Probe(self.program, self.board.address)

    def random_address(self):
        """Most peripherals have a random address, and BlueZ treats those differently."""
        self.move(True)
        for turn in ("first", "second"):
            self.connected()
            self.expect(f"reads from a random address, {turn} connection", ("read", TWIN, 5000), b"A".hex())
            self.expect(f"disconnects a random address, {turn} connection", ("disconnect", 5000), "disconnected")
            self.check("BlueZ agrees", not self.entry()[1].get("Connected"))
        self.board.send("advertise", on=False)
        self.fails("stops a timed-out connection to a random address", ("connect", 2000), "TimedOut", (1900, 2600))
        self.connected()
        self.move(False)

    def both_links(self):
        """The board also has a Classic connection. Only the Low Energy one may ever drop."""
        if not VIRTUAL:
            raise RuntimeError("the ESP32-C6 has no Bluetooth Classic, so this needs tests/bluez/run.sh")
        self.probe("disconnect", 10000)
        self.remove()
        self.board.set_classic(True)
        classic = self.board.has_classic_link
        self.discover()
        self.bluez.call(self.adapter, "org.freedesktop.DBus.Properties", "Set", Variant("(ssv)", (ADAPTER, "Discoverable", Variant("b", True))))
        self.board.connect_classic(self.bluez.objects()[self.adapter][ADAPTER]["Address"])
        self.check("starts with only a Classic link", self.bluez.wait(lambda: self.entry()[1].get("Connected"), 5) and classic())
        bearers = {name: item for name, item in self.bluez.objects()[self.entry()[0]].items() if "Bearer" in name}
        stable = any("Connectable" in item for item in bearers.values())
        print(f"note bearer interfaces: {', '.join(bearers) or 'none'}, {'usable' if stable else 'not usable'}")
        if not stable:
            # Before 5.88 the library cannot add a Low Energy link. It must fail and leave Classic alone.
            took, ok, got = self.probe("connect", 3000)
            # Without `Connected` the library cannot tell the links apart, so it joins and finds no services.
            expected = "ProfileUnavailable" if any("Connected" in item for item in bearers.values()) else "TimedOut"
            self.check("cannot connect over Low Energy as well", not ok and expected in got and took < 3600, f"{took} ms, {got}")
            time.sleep(1)
            self.check("no Low Energy link came up", not self.board.send("info")["connected"])
            self.check("the Classic link stayed", classic())
            self.board.set_classic(False)
            self.remove()  # Until then BlueZ may pick Classic again.
            return
        took, ok, got = self.probe("connect", 30000)
        self.check("connects over Low Energy as well", ok and self.board.send("info")["connected"], f"{took} ms, {got}")
        self.expect("reads", ("read", TWIN, 5000), b"A".hex())
        took, ok, got = self.probe("disconnect", 10000)
        self.check("disconnects Low Energy", ok and not self.board.send("info")["connected"], f"{took} ms, {got}")
        self.check("the Classic link stayed", classic())
        self.board.send("advertise", on=False)
        self.fails("gives up an attempt", ("connect", 2000), "TimedOut", (1900, 2600))
        time.sleep(1)
        self.check("the Classic link stayed again", classic())
        self.board.set_classic(False)
        self.board.send("advertise")
        # BlueZ 5.88 goes on with the old attempt and refuses others until it ends.
        start, got = time.monotonic(), ""
        while got != "attached" and time.monotonic() < start + 60:
            if not self.entry()[0]:
                self.discover()
            got = self.probe("connect", 20000)[2]
            time.sleep(0.5)
        self.check("connects again once BlueZ has given up", got == "attached", f"{time.monotonic() - start:.0f} s, {got}")

    def daemon_restart(self):
        """Stops the Bluetooth service for three seconds. Every device on this machine drops, so this
        runs only when named. It asks for administrator rights, then reconnects the other devices."""
        self.connected()
        self.expect("subscribes before the restart", ("subscribe", NOTIFY, 8, 5000), "subscribed")
        self.probe("remember", VALUE)
        scanner = Probe(self.program, self.board.address)
        scanner("scan", SERVICE, 8, 0)  # Nothing is that close, so this only waits.
        command = os.environ.get("BLE_RESTART", "systemctl stop bluetooth; sleep 3; systemctl start bluetooth")
        restart = subprocess.Popen([*([] if VIRTUAL else ["pkexec"]), "sh", "-c", "read go; " + command], stdin=subprocess.PIPE, text=True)
        self.probe.begin("next", NOTIFY, 80000)
        scanner.begin("sighting", 80000)
        time.sleep(0.5)
        restart.stdin.write("\n")
        restart.stdin.close()
        self.failed_as("a restart ends a waiting call", self.probe.finish(), "StaleHandle", (400, 79000))
        self.failed_as("a restart ends a scan", scanner.finish(), "StaleHandle", (400, 79000))
        self.expect("a restart ends the session", ("attached",), "false")
        self.fails("the old id is stale", ("read_old",), "StaleHandle")
        self.fails("reports the missing service", ("connect", 5000), "Unavailable", (0, 1000))
        self.check("the service came back", restart.wait(60) == 0)
        self.check("the adapter came back", self.bluez.wait(lambda: self.bluez.objects().get(self.adapter, {}).get(ADAPTER, {}).get("Powered"), 15))
        self.expect("an old program scans again", ("scan", SERVICE, 8, "-"), "scanning")
        self.board.send("advertise")
        self.check("and sees the board", len(self.sightings(1, 15000)) == 1)
        self.probe("stop_scan")
        self.expect("and connects", ("connect", 60000), "attached")
        self.expect("and reads", ("read", TWIN, 5000), b"A".hex())
        self.fails("the old id is still stale", ("read_old",), "StaleHandle")
        self.expect("and subscribes", ("subscribe", NOTIFY, 8, 5000), "subscribed")
        self.board.send("notify", characteristic="notify", count=5)
        self.expect("and receives", ("count", NOTIFY, 5, 3000), "received=5 lost=0 first=0")
        scanner.close()
        for path in self.others - self.other_connections():
            try:
                self.bluez.call(path, DEVICE, "Connect", timeout=60)
            except Exception as error:
                print(f"note a device did not reconnect: {str(error)[:100]}")

    def clean_up(self):
        # Removing a device also disconnects it. One step that fails must not prevent the next.
        for name, step in (("probe", self.probe.close), ("BlueZ", self.remove), ("board", lambda: self.board.send("advertise", on=False))):
            try:
                step()
            except Exception as error:
                self.check(f"cleans up the {name}", False, repr(error))
        self.check("leaves other connections alone", self.others <= self.other_connections(), f"{len(self.others)} others")


def open_board():
    if not VIRTUAL:
        return Board()
    if "DBUS_SYSTEM_BUS_ADDRESS" not in os.environ:
        sys.exit("BLE_BOARD=virtual takes over a Bluetooth controller. Use tests/bluez/run.sh.")
    from virtual_board import VirtualBoard
    bluez = Bluez()

    def adapters():
        try:
            return sorted(path for path, item in bluez.objects().items() if ADAPTER in item)
        except BluezError:
            return []  # BlueZ is still starting.

    def power(path, on):
        bluez.call(path, "org.freedesktop.DBus.Properties", "Set", Variant("(ssv)", (ADAPTER, "Powered", Variant("b", on))))

    bluez.wait(lambda: len(adapters()) == 2, 20)
    own, peer = adapters()
    power(peer, False)  # The peripheral can only take a controller that is off.
    board = VirtualBoard(int(peer.removeprefix("/org/bluez/hci")))
    bluez.wait(lambda: adapters() == [own], 5)
    power(own, True)
    return board


STEPS = ["scanning", "reading", "writing", "descriptors", "failures", "streams", "link_loss", "connecting", "leaving", "small_packets", "changed_services", "random_address"]


def main():
    start = time.monotonic()
    chosen = sys.argv[2:] or STEPS
    with open_board() as board:
        board.reset()
        suite = Suite(sys.argv[1], board)
        try:
            for step in chosen:
                print(f"-- {step}")
                getattr(suite, step)()
        finally:
            suite.clean_up()
    print(f"{suite.count - suite.failed} passed, {suite.failed} failed in {time.monotonic() - start:.0f} s")
    return 1 if suite.failed else 0


if __name__ == "__main__":
    sys.exit(main())
