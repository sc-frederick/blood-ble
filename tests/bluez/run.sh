#!/bin/bash
# Runs the hardware suite against the real BlueZ of a distribution, with virtual controllers.
#
#   sudo THROWAWAY_VM=1 tests/bluez/run.sh debian:12 [STEP...]
#   sudo THROWAWAY_VM=1 BLUEZ_ARGS=-E tests/bluez/run.sh ubuntu:26.04
#
# USE ONLY ON A THROWAWAY VM. The containers share the host's network, so their
# Bluetooth service takes over every adapter, and the machine's own service is stopped.
# Needs Docker, dbus-daemon, btvirt (package bluez-test-tools), PyGObject, `pip install bumble==0.0.236 pyserial`, and out/hw_probe.
set -eu
cd "$(dirname "$0")/../.."
[ "${THROWAWAY_VM:-}" ] || { echo "This takes over the machine's Bluetooth. Set THROWAWAY_VM=1 to go on." >&2; exit 2; }
image=$1
shift
bus=/run/ble-bluez
modprobe hci_vhci
if ls -d /sys/class/bluetooth/hci* >/dev/null 2>&1; then echo "This machine has a Bluetooth adapter. Refusing to take it over." >&2; exit 2; fi
daemon= controllers=
finish() {
  docker rm -f ble-bluez >/dev/null 2>&1 || true
  kill $daemon $controllers 2>/dev/null || true
  systemctl unmask --runtime bluetooth 2>/dev/null || true
}
trap finish EXIT
systemctl mask --runtime --now bluetooth 2>/dev/null || true  # A new adapter would start it again.
docker build -q --build-arg BASE="$image" -t ble-bluez tests/bluez >/dev/null
rm -rf "$bus"
mkdir -p "$bus"
dbus-daemon --config-file=tests/bluez/bus.conf --nofork --nopidfile & daemon=$!
btvirt -l2 >/dev/null & controllers=$!
until [ -S $bus/bus ]; do kill -0 $daemon; sleep 0.1; done
export DBUS_SYSTEM_BUS_ADDRESS=unix:path=$bus/bus
docker rm -f ble-bluez >/dev/null 2>&1 || true
docker run -d --name ble-bluez --net=host --privileged -e BLUEZ_ARGS="${BLUEZ_ARGS:-}" \
  -e DBUS_SYSTEM_BUS_ADDRESS -v $bus:$bus ble-bluez >/dev/null
echo "== $image: BlueZ $(docker exec ble-bluez bluetoothctl --version | grep -o '[0-9.]*$') ${BLUEZ_ARGS:-}"
status=0
BLE_BOARD=virtual BLE_RESTART="docker stop -t 5 ble-bluez >/dev/null; sleep 3; docker start ble-bluez >/dev/null" \
  python3 -B tests/hardware/run.py out/hw_probe "$@" || status=$?
[ $status = 0 ] || docker logs --tail 20 ble-bluez
exit $status
