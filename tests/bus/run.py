#!/usr/bin/env python3
"""Runs the battery example and a session probe against a fake BlueZ on a private bus. Needs no Bluetooth hardware.

This covers the code `blood test` cannot reach: the sd-bus calls, message decoding and D-Bus error
replies. Usage: tests/bus/run.py BATTERY_BINARY PROBE_BINARY
"""

import json
import os
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
BATTERY, PROBE = map(os.path.abspath, sys.argv[1:3])

# name, scenario (None: no org.bluez on the bus), exit status, expected text, ReadValue calls
CASES = [
    ("reads the level", {}, 0, "Battery: 57%", 1),
    ("reads duplicate characteristics", {"values": [[80], [20]]}, 0, "Battery: 80%\nBattery: 20%", 2),
    ("waits for service discovery", {"resolve_after_ms": 700}, 0, "Battery: 57%", 1),
    ("rejects an empty value", {"values": [[]]}, 1, "invalid battery level", 1),
    ("rejects a level over 100", {"values": [[101]]}, 1, "invalid battery level: 65", 1),
    ("reports a disconnected device", {"connected": False}, 1, "no matching device", 0),
    ("reports a refusal", {"error": "org.bluez.Error.NotPermitted"}, 1, "perhaps because it is not paired", 1),
    ("reports a peripheral's own error code", {"error": "org.bluez.Error.Failed", "message": "Operation failed with ATT error: 0x81"}, 1, "ATT error 0x81", 1),
    ("reports an unknown error", {"error": "org.example.Odd"}, 1, "org.example.Odd", 1),
    ("reports a vanished characteristic", {"unexported": True}, 1, "the connection or scan has ended", 0),
    ("reports a daemon crash during a read", {"crash": True}, 1, "battery: ", 1),
    ("reports a missing daemon", None, 1, "Bluetooth is unavailable", 0),
]

# The probe reads twice in one session, then attaches again and reads. name, scenario, output, reads
STALE = "first: 57\nsecond: StaleHandle\nattached: false\nagain: 57\n"
KEPT = "first: 57\nsecond: 57\nattached: true\nagain: 57\n"
PROBES = [(f"ends a session after {event}", {"after_first_read": event}, STALE, None)
          for event in ("link_loss", "le_link_loss", "services_lost", "device_removed", "service_removed", "restart")]
PROBES += [(f"rejects a value read across {event}", {"before_second_reply": event}, STALE, 3) for event in ("link_loss", "restart")]
PROBES += [("keeps a session through unrelated signals", {"after_first_read": "unrelated", "before_second_reply": "unrelated"}, KEPT, 3),
           ("ignores signals another program forges", {"after_first_read": "forged", "before_second_reply": "forged"}, KEPT, 3)]
CASES += [(name, scenario, 0, output, reads, PROBE) for name, scenario, output, reads in PROBES]
CASES += [("times out on a silent peripheral", {"hang": True}, 1, "first: TimedOut", 1, PROBE)]
CASES += [("wakes a blocked read on link loss", {"hang": True, "during_read": "link_loss"}, 1, "first: StaleHandle", 1, PROBE)]
# Later replies come first, so each reply must reach the call that asked for it.
CASES += [("reads in parallel", {"values": [[1], [2], [3], [4]], "delays_ms": [400, 300, 200, 100]}, 0,
           "values: 1,2,3,4\n", 4, PROBE, "parallel")]
CASES += [("cancels one call and keeps others going", {"values": [[1], [2]], "hang_at": "0002"}, 0,
           "stopped: timeout, quick: true\nattached: true\nbeside: true, closed: true, quick: true\n", 3, PROBE, "cancel")]
CASES += [("never crosses connections under stress", {"flap": True}, 0, "crossed: 0, enough: true", None, PROBE, "stress")]

# 20 values reach a subscription that holds 8. The probe then checks waiting, cancelling and closing.
CASES += [("delivers notifications and reports an overflow", {"burst": 20, "later": [[700, 21]]}, 0,
           "held: 1,2,3,4,5,6,7,8\nthen: Overflow { lost: 12 }\nthen: TimedOut\ncancelled: true\nthen: 21\n"
           "second: Busy\nclosed: StaleHandle\nagain: 1\n", None, PROBE, "notify")]
CASES += [("ignores values another program forges", {"burst": 2, "forge_value": True, "during_notify": "link_loss"}, 0,
           "values: 1,2\nthen: StaleHandle\nagain: 1\n", None, PROBE, "notify_loss")]
CASES += [("ends a subscription on link loss", {"burst": 2, "during_notify": "link_loss"}, 0,
           "values: 1,2\nthen: StaleHandle\nagain: 1\n", None, PROBE, "notify_loss")]
CASES += [("withdraws an unanswered subscription", {"hang_notify": True}, 0, "subscribe: TimedOut\nagain: TimedOut\n", None, PROBE, "notify_hang")]
CASES += [("reports a refused subscription", {"error": "org.bluez.Error.NotSupported"}, 0, "subscribe: Unsupported", None, PROBE, "notify_hang")]
CASES += [("keeps streams whole under stress", {"flap": True, "up_ms": [80], "values": [[0]] * 4}, 0, "wrong: 0, enough: true", None, PROBE, "stream")]
# The short connections catch each step of opening and closing. A slow machine needs some longer ones.
CASES += [("releases streams that close or fail while the link drops", {"flap": True, "up_ms": [12, 100], "values": [[0]] * 4}, 0,
           "wrong: 0, enough: true", None, PROBE, "stream_churn")]

CASES += [("subscribes again after a stop goes unanswered", {"burst": 1, "later": [[300, 9]], "stop": "unanswered"}, 0, "values: 1,9,Overflow { lost: 1 },9\n", None, PROBE, "notify_twice")]
CASES += [("subscribes again after a stop is refused", {"burst": 1, "later": [[300, 9]], "stop": "refused"}, 0, "values: 1,9,1,9\n", None, PROBE, "notify_twice")]
CASES += [("replaces a notification session BlueZ kept", {"burst": 1, "later": [[300, 9]], "kept_session": True}, 0, "values: 1,9,1,9\n", None, PROBE, "notify_twice")]
CASES += [("ends a subscription BlueZ turned off", {"burst": 2, "dies_after_ms": 200}, 0,
           "values: 1,2\nthen: StaleHandle\nattached: true\nagain: 1\n", None, PROBE, "notify_off")]
# The library reads faster than the fake sends, so this does not test a backlog that never empties.
CASES += [("keeps deadlines during a flood of signals", {"flood_ms": 1000, "values": [[1], [2]], "hang_at": "0003"}, 0,
           "stopped: TimedOut, on time: true\n", None, PROBE, "flood")]
CASES += [("refuses ids from an earlier backend", {}, 0, "read: StaleHandle\nnext: StaleHandle\ndescribed: true\n", None, PROBE, "recreate")]
CASES += [("keeps a session when the bus refuses more rules", {"after_first_read": "link_loss", "max_rules": 4}, 0,
           "second attach: refused\nfirst: 57\nsecond: StaleHandle\n", None, PROBE, "rule_limit")]


# Every expected WriteValue, in order, including calls whose outcome the client cannot know.
REQUEST = "0002:request:00ff01"
COMMAND = "0002:command:00ff01"
CASES += [
    ("writes both modes and checks lengths and permissions locally",
     {"writes": [REQUEST, "0002:command:", "0003:request:" + "ab" * 512, "0004:command:" + "42" * 61]},
     0, "writes verified", 2, PROBE, "write"),
    ("keeps notifications and other writes moving, then wakes a pending write on close",
     {"writes": [REQUEST, "0004:command:02"], "overlap": True},
     0, "seen: true, other: true, closed: true", 0, PROBE, "write_overlap"),
    ("rejects a command refused by BlueZ", {"writes": [COMMAND], "error": "org.bluez.Error.NotPermitted"},
     1, "NotPermitted", 0, PROBE, "write_command"),
    ("maps a remote length failure", {"writes": [REQUEST], "error": "org.bluez.Error.InvalidValueLength"},
     1, "InvalidValueLength", 0, PROBE, "write_request"),
]
CASES += [("sends no write while a lost link waits behind thousands of signals", {"writes": [], "after_first_read": "backlog"}, 0,
           "stale: true", 1, PROBE, "write_backlog")]
CASES += [(f"never replays a write after {event}", {"writes": [REQUEST], "during_write": event},
           0, "stale: true", 0, PROBE, "write_loss") for event in ("link_loss", "restart")]
CASES += [(f"ignores the late reply after {stop}", {"writes": [REQUEST, "0002:command:02"], "late": True},
           0, "stopped: true, applied: true, busy: true", 1, PROBE, "write_" + stop) for stop in ("timeout", "cancel")]

NEAR = {"UUIDs": ["0000180f"], "RSSI": -50}
CASES += [
    ("scans with a filter, merges what it learns and scans again",
     {"scan": {"events": [
         [50, "add", "02", {**NEAR, "Name": "Near", "TxPower": -4, "ManufacturerData": {"65535": [1, 2], "76": [5]}}],
         [100, "add", "03", {**NEAR, "RSSI": -90}],
         [150, "add", "04", {"RSSI": -50}],
         [200, "add", "05", {"UUIDs": ["0000180f"]}],
         [250, "change", "03", {"RSSI": -60}],
         [300, "change", "04", {"ServiceData": {"0000180f": [9]}}],
         [350, "change", "02", {"ManufacturerData": {"65535": [3]}}],
         [400, "silence", "02"], [450, "remove", "02"], [500, "add", "06", {**NEAR, "classic": True}]]},
      "filter": '{"DuplicateData":true,"RSSI":-71,"Transport":"le"}'},
     0, "second: Busy\n01 - -40 tx4 m65535=1.2\n02 Near -50 tx-4 m65535=1.2 m76=5\n03 - -60\n04 - -50 s6159=9\n02 Near -50 tx-4 m65535=3\nthen: TimedOut\n"
     "again: started\nagain: started\n", 0, PROBE, "scan"),
    ("reports sightings it had no room for or could not decode",
     {"scan": {"events": [[20, "add", "02", NEAR], [40, "add", "03", NEAR], [60, "add", "04", NEAR], [80, "change", "02", {"RSSI": -45}],
                          [500, "change", "02", {"Broken": 1}]]},
      "filter": '{"DuplicateData":true,"Transport":"le"}'},
     0, "01 - -40 tx4 m65535=1.2\n02 - -45\nlost 2\nlost 1\nthen: TimedOut\n", 0, PROBE, "scan_all"),
    ("abandons a scan that BlueZ is still starting", {"scan": {"slow_start_ms": 400}}, 0, "first: TimedOut\n", 0, PROBE, "scan_late"),
    ("discards sightings when a scan closes", {}, 0, "then: StaleHandle\n", 0, PROBE, "scan_closed"),
    ("wakes a waiting task when Bluetooth goes off", {"scan": {"events": [[600, "power_off"]]}}, 0, "01 - -40 tx4 m65535=1.2\nthen: StaleHandle\n", 0, PROBE, "scan_all"),
    ("matches a name that comes later", {"scan": {"events": [[50, "add", "02", {"RSSI": -50}], [100, "change", "02", {"Name": "Thermo"}]]}},
     0, "02 Thermo -50\nthen: TimedOut\n", 0, PROBE, "scan_name"),
    ("scans again after a start that was too slow", {"scan": {"slow_start_ms": 400}},
     0, "first: TimedOut\nsecond: started\nmissing: NotReady\n", 0, PROBE, "scan_fail"),
    ("reports a scan BlueZ refuses", {"scan": {"error": "org.bluez.Error.NotReady"}},
     0, "first: NotReady\nsecond: NotReady\nmissing: NotReady\n", 0, PROBE, "scan_fail"),
    ("wakes a task that waits for a sighting", {}, 0, "cancelled: true, closed: true\n", 0, PROBE, "scan_wait"),
]
CASES += [(f"asks for a signal of at least {least}", {"filter": f'{{"DuplicateData":true,"RSSI":{sent},"Transport":"le"}}'}, 0, "started", 0, PROBE, "scan_rssi", str(least))
          for least, sent in ((-200, -127), (-127, -127), (-60, -61), (100, 20))]
CASES += [(f"ends a scan after {event}", {"scan": {"events": [[400, "add", "02", NEAR], [401, event]]}}, 0,
           "01 - -40 tx4 m65535=1.2\n02 - -50\nthen: StaleHandle\n", 0, PROBE, "scan_all") for event in ("power_off", "adapter_removed", "restart")]

LINK = "read: 57\nattached: false, read: StaleHandle\n"
for bearer in (False, True):
    via = "org.bluez.Bearer.LE1" if bearer else "org.bluez.Device1"
    down = {"connected": False, "bearer": bearer, "via": {via}}
    CASES += [
        (f"connects and disconnects through {via}", {**down, "via": {via, "org.bluez.Device1"}, "link": {}}, 0, LINK * 2 + "disconnect: NotConnected\nunknown: DeviceNotFound\n", 2, PROBE, "connect"),
        (f"connects again after a cancelled attempt through {via}", {**down, "via": {via, "org.bluez.Device1"}, "link": {"hang_once": True}, "linked": 1}, 0,
         "first: TimedOut, second: Busy, third: connected\n", 0, PROBE, "connect_two"),
        (f"gives up a connection that takes too long through {via}", {**down, "via": {via, "org.bluez.Device1"}, "link": {"hang": True}, "linked": 0}, 0, "connect: TimedOut\n", 0, PROBE, "connect_fail"),
    ]
down = {"connected": False}
CASES += [
    ("gives up a cancelled connection and refuses a second attempt", {**down, "link": {"hang": True}, "linked": 0}, 0, "connect: stopped, second: Busy\n", 0, PROBE, "connect_cancel"),
    ("gives up a connection whose services never resolve", {**down, "link": {"never_resolves": True}, "linked": 0}, 0, "connect: TimedOut\n", 0, PROBE, "connect_fail"),
    ("reports a service that stops during an attempt", {**down, "link": {"service_stops": True}}, 1, "connect: Unavailable\n", 0, PROBE, "connect_fail"),
    ("reports a device that does not answer", {**down, "link": {"error": "org.bluez.Error.Failed"}, "linked": 0}, 0, "connect: ConnectFailed\n", 0, PROBE, "connect_fail"),
    ("leaves a connection alone when joining it fails", {"connected": True, "resolve_after_ms": 60000, "linked": 1}, 0, "connect: TimedOut\n", 0, PROBE, "connect_fail"),
    ("reports a failed attempt", {**down, "link": {"error": "org.bluez.Error.ConnectionAttemptFailed"}}, 0, "connect: ConnectFailed\n", 0, PROBE, "connect_fail"),
    ("reports a device that vanished", {**down, "link": {"error": "org.freedesktop.DBus.Error.UnknownObject"}}, 0, "connect: DeviceNotFound\n", 0, PROBE, "connect_fail"),
    ("uses a connection another program made first", {**down, "bearer": True, "link": {"already": True}, "linked": 1}, 0, "connect: connected\n", 0, PROBE, "connect_fail"),
    ("leaves a connection another program made first", {**down, "bearer": True, "link": {"already": True, "never_resolves": True}, "linked": 1}, 0, "connect: TimedOut\n", 0, PROBE, "connect_fail"),
    ("leaves another program's attempt alone after its own link dropped", {**down, "link": {"never_resolves": True, "drops_after_ms": 100}, "linked": 1}, 0,
     "connect: NotConnected\n", 0, PROBE, "connect_fail"),
    ("keeps one attempt when another is refused", {**down, "link": {"hang": True}, "linked": 0}, 0, "first: TimedOut, second: Busy, third: TimedOut\n", 0, PROBE, "connect_two"),
    ("keeps a connection that a session uses", {**down, "link": {"late_reply": True}, "linked": 1}, 0, "first: TimedOut, attached: true\n", 0, PROBE, "connect_late"),
    ("spares a Classic connection when it disconnects", {**down, "bearer": True, "classic": True, "link": {}, "via": {"org.bluez.Bearer.LE1"}}, 0,
     LINK * 2 + "disconnect: NotConnected\nunknown: DeviceNotFound\n", 2, PROBE, "connect"),
    ("spares a Classic connection when it gives up", {**down, "bearer": True, "classic": True, "link": {"after_ms": 600}, "linked": 0, "via": {"org.bluez.Bearer.LE1"}}, 0,
     "connect: TimedOut\n", 0, PROBE, "connect_classic"),
    ("connects again after another program cancelled the attempt", {**down, "bearer": True, "classic": True, "link": {"others_cancel_ms": 200}, "linked": 1}, 0,
     "first: TimedOut, second: Busy, third: connected\n", 0, PROBE, "connect_two"),
    ("connects again after a cancellation that nobody watched", {**down, "bearer": True, "classic": True, "link": {"others_cancel_ms": 800}, "linked": 1}, 0,
     "first: TimedOut, second: connected\n", 0, PROBE, "connect_again"),
    ("wakes a waiting attempt when another program cancels the one before", {**down, "bearer": True, "classic": True, "link": {"others_cancel_ms": 1200}, "linked": 1}, 0,
     "first: TimedOut, second: connected\n", 0, PROBE, "connect_again"),
    ("spares a Classic connection that came up during the attempt", {**down, "bearer": True, "link": {"never_resolves": True, "classic_joins": True}, "linked": 0, "via": {"org.bluez.Bearer.LE1"}}, 0,
     "connect: TimedOut\n", 0, PROBE, "connect_fail"),
    ("connects again after a reply was lost", {**down, "bearer": True, "link": {"reply_lost_once": True}, "linked": 1}, 0, "first: TimedOut, joined: true, again: connected\n", 0, PROBE, "connect_lost"),
    ("undoes an attempt that outlives its cancellation", {**down, "bearer": True, "classic": True, "link": {"classic_drops_ms": 800, "survives_cancel": True, "after_ms": 1300}, "linked": 0}, 0,
     "first: TimedOut, second: Busy\n", 0, PROBE, "connect_again"),
    ("reports another program's attempt that goes on", {**down, "link": {"error": "org.bluez.Error.InProgress"}, "linked": 0}, 0, "connect: Busy\n", 0, PROBE, "connect_fail"),
    ("avoids a bearer interface that never answers", {**down, "bearer": True, "bearer_silent": True, "link": {}, "via": {"org.bluez.Device1"}}, 0,
     LINK * 2 + "disconnect: NotConnected\nunknown: DeviceNotFound\n", 2, PROBE, "connect"),
    ("connects where the bearer interface is listed but empty", {**down, "bearer": True, "bearer_empty": True, "link": {}, "via": {"org.bluez.Device1"}}, 0,
     LINK * 2 + "disconnect: NotConnected\nunknown: DeviceNotFound\n", 2, PROBE, "connect"),
    ("ends a session that joined during a disconnect", {"link": {"down_ms": 500}}, 0, "disconnected: true, attached: false\n", 0, PROBE, "connect_race"),
    ("disconnects one device and keeps the other", {"other": True, "link": {}}, 0, "attached: false true, other: 57\n", 1, PROBE, "connect_other"),
    ("reports a device that vanished before a disconnect", {"link": {"disconnect_error": "org.freedesktop.DBus.Error.UnknownObject"}}, 0, "disconnect: DeviceNotFound\n", 0, PROBE, "connect_gone"),
    ("ends waiting descriptor calls on link loss", {"descriptors": [[1]], "descriptor_loss": True}, 0, "StaleHandle\nStaleHandle\n", 1, PROBE, "descriptor_loss"),
    ("sends no descriptor write that is late or stale", {"descriptors": [[1]], "after_first_read": "link_loss", "writes_seen": []}, 0, "TimedOut\nStaleHandle\n", 1, PROBE, "descriptor_idle"),
    ("shares a connection between sessions", {**down, "link": {}, "linked": 1}, 0, "attached: true\n", 0, PROBE, "connect_shared"),
    ("reads and writes descriptors", {"descriptors": [[1], [2], [3]], "values": [[0], [0]], "writes_seen": ["0010:0:0708"]}, 0,
     "10497: 1\n10497: 2\n10497: 3\nnow: 8\nlong: true\n", 4, PROBE, "descriptors"),
    ("reports a descriptor that needs pairing", {"descriptors": [[1]], "error": "org.bluez.Error.NotPermitted"}, 1, "NotPermitted", 1, PROBE, "descriptors"),
]


def start_daemon(tmp, max_rules=None):
    config = os.path.join(tmp, "bus.conf")
    limit = f'<limit name="max_match_rules_per_connection">{max_rules}</limit>' if max_rules else ""
    with open(config, "w") as out:
        out.write(f"""<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig><type>session</type><listen>unix:path={tmp}/bus</listen><auth>EXTERNAL</auth>{limit}
<policy context="default"><allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/><allow own="*"/></policy>
</busconfig>""")
    return subprocess.Popen(["dbus-daemon", f"--config-file={config}", "--nofork", "--print-address"], stdout=subprocess.PIPE, text=True)


def run_case(case):
    name, scenario, status, expected, reads, program, *args = case if len(case) > 5 else (*case, BATTERY)
    fake = None
    with tempfile.TemporaryDirectory() as tmp:
        daemon = start_daemon(tmp, (scenario or {}).get("max_rules"))
        try:
            env = dict(os.environ, DBUS_SYSTEM_BUS_ADDRESS=daemon.stdout.readline().strip(), BLE_PRIVATE_BUS="1")
            log = os.path.join(tmp, "calls")
            open(log, "w").close()
            if scenario is not None:
                fake = subprocess.Popen([sys.executable, os.path.join(HERE, "fake_bluez.py"), json.dumps(scenario, default=list), log],
                                        stdout=subprocess.PIPE, text=True, env=env)
                if fake.stdout.readline().strip() != "ready":
                    return name, "the fake BlueZ did not start"
            start = time.monotonic()
            try:
                # The "backlog" event closes the fake's output, so that the probe knows when to go on.
                waits = scenario and scenario.get("after_first_read") == "backlog"
                got = subprocess.run([program, *args], env=env, stdin=fake.stdout if waits else subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
            except subprocess.TimeoutExpired as stuck:
                return name, f"no exit after 30 s, output:\n{stuck.stdout!r}"
            took = time.monotonic() - start
            lines = open(log).read().split()
            calls = [line for line in lines if "=" not in line]
            notifiers = [int(line[10:]) for line in lines if line.startswith("notifiers=")]
            rules = [int(line[6:]) for line in lines if line.startswith("rules=")]
        finally:
            for process in (fake, daemon):
                if process:
                    process.kill()
                    process.wait()
    output = got.stdout + got.stderr
    if got.returncode != status or expected not in output:
        return name, f"exit {got.returncode}, output:\n{output}"
    notifies = bool(args) and args[0].startswith(("notify", "stream", "flood", "recreate", "write_overlap"))
    allowed = {"GetManagedObjects", "ReadValue"}
    if notifies:
        allowed.update(("StartNotify", "StopNotify"))
    scans = bool(args) and args[0].startswith("scan")
    if scans:
        allowed.update(("SetDiscoveryFilter", "StartDiscovery"))
        if any(count > 6 for count in rules):
            return name, f"match rules leaked: {rules}"
        rules = []
        # The last listing comes after the scans, except in probes that end with one.
        left = [int(line[9:]) for line in lines if line.startswith("scanners=")][-1]
        if args[0] in ("scan_fail", "scan_wait", "scan_late") and left:
            return name, "a scan was left running"
        filters = [line[7:] for line in lines if line.startswith("filter=")]
        if "filter" in scenario and filters[:1] != [scenario["filter"]]:
            return name, f"unexpected filter: {filters}"
    if args and args[0].startswith("descriptor"):
        allowed.add("WriteValue")
    if args and args[0].startswith("connect"):
        allowed.update(("Connect", "Disconnect"))
        linked = [int(line[7:]) for line in lines if line.startswith("linked=")][-1]
        if scenario.get("linked", linked) != linked:
            return name, "a connection was left behind" if linked else "a connection was dropped"
        used = {line[4:] for line in lines if line.startswith("via=")}
        if scenario.get("via") and used != scenario["via"]:
            return name, f"unexpected interface: {used}"
    if scenario and "writes_seen" in scenario:
        allowed.add("WriteValue")
        if [line[6:] for line in lines if line.startswith("write=")] != scenario["writes_seen"]:
            return name, "unexpected descriptor writes"
    if scenario and "writes" in scenario:
        allowed.add("WriteValue")
        writes = [line[6:] for line in lines if line.startswith("write=")]
        if writes != scenario["writes"] or calls.count("WriteValue") != len(writes):
            return name, f"unexpected writes: {writes}"
    if (reads is not None and calls.count("ReadValue") != reads) or set(calls) - allowed:
        return name, f"unexpected calls: {calls}"
    stress = args in (["stress"], ["stream"], ["stream_churn"])
    if notifies and notifiers[-1] != 0:
        return name, f"notification sessions leaked: {notifiers[-20:]}"
    if any(count > (6 if scenario.get("max_rules") else 20 if stress else 5 if notifies else 8 if args and args[0] in ("connect_cancel", "connect_shared", "connect_two", "connect_late", "connect_race", "connect_other", "connect_fail", "connect_again", "connect_lost") else 4) for count in rules) or (stress and rules[-1] != 0):
        return name, f"match rules leaked: {rules[-20:]}"
    if args == ["parallel"] and not 390 < int(output.split("took: ")[1]) < 700:
        return name, f"reads did not overlap:\n{output}"
    if stress:
        print(output, end="")
    if scenario and scenario.get("hang"):
        low, high = (0, 2) if scenario.get("during_read") else (2.9, 5)
        if not low < took < high:
            return name, f"took {took:.1f} s, expected {low} to {high} s"
    return name, None


def bus_restart(order):
    """Replaces the whole bus while a program holds a connection to it.

    With "idle", the bus goes last, while the program does nothing.
    """
    name = f"opens a new bus connection after losing one ({order})"
    daemon_first = order == "bus first"
    with tempfile.TemporaryDirectory() as tmp:
        running, address = [], f"unix:path={tmp}/bus"
        env = dict(os.environ, DBUS_SYSTEM_BUS_ADDRESS=address, BLE_PRIVATE_BUS="1")

        def bring_up():
            running.append(start_daemon(tmp))
            running[-1].stdout.readline()
            running.append(subprocess.Popen([sys.executable, os.path.join(HERE, "fake_bluez.py"), "{}", os.path.join(tmp, "calls")],
                                            stdout=subprocess.PIPE, text=True, env=env))
            running[-1].stdout.readline()

        def tear_down():
            while running:
                process = running.pop(0 if daemon_first else -1)
                process.kill()
                process.wait()

        try:
            bring_up()
            probe = subprocess.Popen([PROBE, "bus_restart"], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            seen = probe.stdout.readline()
            if order == "idle":
                running[-1].kill()
                running.pop().wait()
                seen += "".join(probe.stdout.readline() for _ in range(3))
            tear_down()
            os.unlink(f"{tmp}/bus") if os.path.exists(f"{tmp}/bus") else None
            if order != "idle":
                seen += "".join(probe.stdout.readline() for _ in range(3))
            bring_up()
            seen += probe.communicate("go\n", timeout=30)[0]
        finally:
            tear_down()
    ok = probe.returncode == 0 and seen == "ready\nscan: StaleHandle\nread: StaleHandle\nattach: Unavailable\nold: StaleHandle\nagain: 57\nscan again: true\n"
    return name, None if ok else seen


def probe_guard():
    """The probe picks the first device it sees, so it must never run on the real bus."""
    env = {k: v for k, v in os.environ.items() if k not in ("BLE_PRIVATE_BUS", "DBUS_SYSTEM_BUS_ADDRESS")}
    got = subprocess.run([PROBE, "lifetime"], env=env, capture_output=True, text=True, timeout=30)
    return "the probe refuses the real system bus", None if got.returncode == 2 else got.stdout + got.stderr


def no_bus():
    env = dict(os.environ, DBUS_SYSTEM_BUS_ADDRESS="unix:path=/nonexistent/bus")
    got = subprocess.run([BATTERY], env=env, capture_output=True, text=True, timeout=30)
    ok = got.returncode == 1 and "Bluetooth is unavailable" in got.stderr
    return "reports a missing system bus", None if ok else got.stdout + got.stderr


with ThreadPoolExecutor(8) as pool:
    results = list(pool.map(run_case, CASES)) + [no_bus(), bus_restart("bus last"), bus_restart("bus first"), bus_restart("idle"), probe_guard()]
failed = 0
for name, problem in results:
    print(f"{'FAIL' if problem else 'ok  '} {name}" + (f"\n{problem}" if problem else ""))
    failed += problem is not None
print(f"{len(results) - failed} passed, {failed} failed")
sys.exit(1 if failed else 0)
