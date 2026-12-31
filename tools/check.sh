#!/bin/sh
# Runs every check that needs no Bluetooth hardware. CI runs this script too.
# Needs Blood, Clang 16+, libsystemd, dbus-daemon and Python 3 with PyGObject.
# Pass --release to test optimized builds. See docs/upstream.md for safe Clang versions.
set -eu
cd "$(dirname "$0")/.."
command -v blood >/dev/null || PATH="$HOME/.blood/bin:$PATH"
mode=--dev
[ "${1:-}" != --release ] || mode=--release

blood check
blood lint
mkdir -p out
blood build "$mode" battery.main -o out/battery
blood build "$mode" bus_probe.main -o out/bus_probe
# The two suites share nothing, so they run at the same time.
blood test "$mode" & unit=$!
bus=0
python3 tests/bus/run.py out/battery out/bus_probe || bus=$?
wait "$unit"
exit "$bus"
