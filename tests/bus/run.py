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
    ("reports a refusal", {"error": "org.bluez.Error.NotPermitted"}, 1, "NotPermitted", 1),
    ("reports an unknown error", {"error": "org.example.Odd"}, 1, "org.example.Odd", 1),
    ("reports a vanished characteristic", {"unexported": True}, 1, "StaleHandle", 0),
    ("reports a daemon crash during a read", {"crash": True}, 1, "battery: ", 1),
    ("reports a missing daemon", None, 1, "Unavailable", 0),
]

# The probe reads twice in one session, then attaches again and reads. name, scenario, output, reads
STALE = "first: 57\nsecond: StaleHandle\nattached: false\nagain: 57\n"
KEPT = "first: 57\nsecond: 57\nattached: true\nagain: 57\n"
PROBES = [(f"ends a session after {event}", {"after_first_read": event}, STALE, None)
          for event in ("link_loss", "le_link_loss", "services_lost", "device_removed", "service_removed", "restart")]
PROBES += [(f"rejects a value read across {event}", {"before_second_reply": event}, STALE, 3) for event in ("link_loss", "restart")]
PROBES += [("keeps a session through unrelated signals", {"after_first_read": "unrelated", "before_second_reply": "unrelated"}, KEPT, 3)]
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
CASES += [("ends a subscription on link loss", {"burst": 2, "during_notify": "link_loss"}, 0,
           "values: 1,2\nthen: StaleHandle\nagain: 1\n", None, PROBE, "notify_loss")]
CASES += [("withdraws an unanswered subscription", {"hang_notify": True}, 0, "subscribe: TimedOut\nagain: TimedOut\n", None, PROBE, "notify_hang")]
CASES += [("reports a refused subscription", {"error": "org.bluez.Error.NotSupported"}, 0, "subscribe: Unsupported", None, PROBE, "notify_hang")]
CASES += [("keeps streams whole under stress", {"flap": True, "up_ms": [80], "values": [[0]] * 4}, 0, "wrong: 0, enough: true", None, PROBE, "stream")]
CASES += [("releases streams that close or fail while the link drops", {"flap": True, "up_ms": [12], "values": [[0]] * 4}, 0,
           "wrong: 0, enough: true", None, PROBE, "stream_churn")]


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
CASES += [(f"never replays a write after {event}", {"writes": [REQUEST], "during_write": event},
           0, "stale: true", 0, PROBE, "write_loss") for event in ("link_loss", "restart")]
CASES += [(f"ignores the late reply after {stop}", {"writes": [REQUEST, "0002:command:02"], "late": True},
           0, "stopped: true, applied: true, busy: true", 1, PROBE, "write_" + stop) for stop in ("timeout", "cancel")]


def run_case(case):
    name, scenario, status, expected, reads, program, *args = case if len(case) > 5 else (*case, BATTERY)
    fake = None
    with tempfile.TemporaryDirectory() as tmp:
        daemon = subprocess.Popen(["dbus-daemon", "--session", "--nofork", "--print-address", f"--address=unix:path={tmp}/bus"],
                                  stdout=subprocess.PIPE, text=True)
        try:
            env = dict(os.environ, DBUS_SYSTEM_BUS_ADDRESS=daemon.stdout.readline().strip())
            log = os.path.join(tmp, "calls")
            open(log, "w").close()
            if scenario is not None:
                fake = subprocess.Popen([sys.executable, os.path.join(HERE, "fake_bluez.py"), json.dumps(scenario), log],
                                        stdout=subprocess.PIPE, text=True, env=env)
                if fake.stdout.readline().strip() != "ready":
                    return name, "the fake BlueZ did not start"
            start = time.monotonic()
            got = subprocess.run([program, *args], env=env, capture_output=True, text=True, timeout=30)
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
    notifies = bool(args) and args[0].startswith(("notify", "stream", "write_overlap"))
    allowed = {"GetManagedObjects", "ReadValue"}
    if notifies:
        allowed.update(("StartNotify", "StopNotify"))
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
    if any(count > (20 if stress else 5 if notifies else 4) for count in rules) or (stress and rules[-1] != 0):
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


def no_bus():
    env = dict(os.environ, DBUS_SYSTEM_BUS_ADDRESS="unix:path=/nonexistent/bus")
    got = subprocess.run([BATTERY], env=env, capture_output=True, text=True, timeout=30)
    ok = got.returncode == 1 and "Unavailable" in got.stderr
    return "reports a missing system bus", None if ok else got.stdout + got.stderr


with ThreadPoolExecutor(8) as pool:
    results = list(pool.map(run_case, CASES)) + [no_bus()]
failed = 0
for name, problem in results:
    print(f"{'FAIL' if problem else 'ok  '} {name}" + (f"\n{problem}" if problem else ""))
    failed += problem is not None
print(f"{len(results) - failed} passed, {failed} failed")
sys.exit(1 if failed else 0)
