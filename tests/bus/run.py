#!/usr/bin/env python3
"""Runs the battery example against a fake BlueZ on a private bus. Needs no Bluetooth hardware.

This covers the code `blood test` cannot reach: the sd-bus calls, message decoding and D-Bus error
replies. Usage: tests/bus/run.py PATH_TO_BATTERY_BINARY
"""

import json
import os
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
BATTERY = os.path.abspath(sys.argv[1])

# name, scenario (None: no org.bluez on the bus), exit status, expected text, ReadValue calls
CASES = [
    ("reads the level", {}, 0, "Battery: 57%", 1),
    ("reads duplicate characteristics", {"values": [[80], [20]]}, 0, "Battery: 80%\nBattery: 20%", 2),
    ("waits for service discovery", {"polls_until_resolved": 3}, 0, "Battery: 57%", 1),
    ("rejects an empty value", {"values": [[]]}, 1, "invalid battery level", 1),
    ("rejects a level over 100", {"values": [[101]]}, 1, "invalid battery level: 65", 1),
    ("reports a disconnected device", {"connected": False}, 1, "no matching device", 0),
    ("reports a refusal", {"error": "org.bluez.Error.NotPermitted"}, 1, "NotPermitted", 1),
    ("reports an unknown error", {"error": "org.example.Odd"}, 1, "org.example.Odd", 1),
    ("reports a vanished characteristic", {"unexported": True}, 1, "StaleHandle", 0),
    ("times out on a silent peripheral", {"hang": True}, 1, "TimedOut", 1),
    ("reports a daemon crash during a read", {"crash": True}, 1, "battery: ", 1),
    ("reports a missing daemon", None, 1, "Unavailable", 0),
]


def run_case(case):
    name, scenario, status, expected, reads = case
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
            got = subprocess.run([BATTERY], env=env, capture_output=True, text=True, timeout=30)
            took = time.monotonic() - start
            calls = open(log).read().split()
        finally:
            for process in (fake, daemon):
                if process:
                    process.kill()
                    process.wait()
    output = got.stdout + got.stderr
    if got.returncode != status or expected not in output:
        return name, f"exit {got.returncode}, output:\n{output}"
    if calls.count("ReadValue") != reads or set(calls) - {"GetManagedObjects", "ReadValue"}:
        return name, f"unexpected calls: {calls}"
    if scenario and scenario.get("hang") and not 9 < took < 12:
        return name, f"the 10 s timeout took {took:.1f} s"
    return name, None


def no_bus():
    env = dict(os.environ, DBUS_SYSTEM_BUS_ADDRESS="unix:path=/nonexistent/bus")
    got = subprocess.run([BATTERY], env=env, capture_output=True, text=True, timeout=30)
    ok = got.returncode == 1 and "Unavailable" in got.stderr
    return "reports a missing system bus", None if ok else got.stdout + got.stderr


with ThreadPoolExecutor(4) as pool:
    results = list(pool.map(run_case, CASES)) + [no_bus()]
failed = 0
for name, problem in results:
    print(f"{'FAIL' if problem else 'ok  '} {name}" + (f"\n{problem}" if problem else ""))
    failed += problem is not None
print(f"{len(results) - failed} passed, {failed} failed")
sys.exit(1 if failed else 0)
