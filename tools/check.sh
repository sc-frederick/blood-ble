#!/bin/sh
# Runs every check that needs no Bluetooth hardware. CI runs this script too.
# Needs Blood, Clang 16+, libsystemd, dbus-daemon and Python 3 with PyGObject.
# Pass --release to test optimized builds. See docs/upstream.md for safe Clang versions.
set -eu
cd "$(dirname "$0")/.."
command -v blood >/dev/null || PATH="$HOME/.blood/bin:$PATH"
mode=--dev
[ "${1:-}" != --release ] || mode=--release

tools/version.sh
blood check
blood lint
mkdir -p out
blood build "$mode" battery.main -o out/battery
blood build "$mode" writes.main -o out/writes
# These need real devices, so they are only built.
for program in nearby follow hw_probe; do blood build "$mode" "$program.main" -o "out/$program"; done
out/writes
blood build "$mode" bus_probe.main -o out/bus_probe
# The two suites share nothing, so they run at the same time.
# Tests tagged `vm` use virtual time, which `--release` cannot run, so they always run unoptimized.
unit_tests() {
  if [ "$mode" = --dev ]; then blood test --dev; else blood test --release --skip-tag vm && blood test --dev --tag vm; fi
}
unit_tests & unit=$!
bus=0
python3 tests/bus/run.py out/battery out/bus_probe || bus=$?
wait "$unit"
exit "$bus"
