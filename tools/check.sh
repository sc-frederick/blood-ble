#!/bin/sh
# Runs every check that needs no Bluetooth hardware. CI runs this script too.
# Needs Blood, Clang 16+, libsystemd, dbus-daemon and Python 3 with PyGObject.
set -eu
cd "$(dirname "$0")/.."
command -v blood >/dev/null || PATH="$HOME/.blood/bin:$PATH"

blood check
blood lint
blood test
mkdir -p out
blood build --dev battery.main -o out/battery
python3 tests/bus/run.py out/battery
