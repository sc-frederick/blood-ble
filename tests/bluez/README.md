# Real BlueZ, virtual radio

This runs the [hardware suite](../hardware/README.md) against the Bluetooth service of any distribution, without Bluetooth hardware. The service runs in a container. BlueZ's `btvirt` emulates two controllers that hear each other. The service uses one, and [Bumble](https://google.github.io/bumble/) runs the test board on the other.

**Use a throwaway virtual machine only.** The script stops the machine's own Bluetooth service, and the container takes over every adapter. It refuses to start if an adapter exists or `THROWAWAY_VM` is not set. The kernel must have the `hci_vhci` module.

```sh
sudo apt-get install -y docker.io dbus-daemon bluez-test-tools python3-gi python3-pip
sudo pip install --break-system-packages bumble==0.0.236 pyserial
blood build --dev hw_probe.main -o out/hw_probe
sudo THROWAWAY_VM=1 tests/bluez/run.sh debian:12
sudo THROWAWAY_VM=1 BLUEZ_ARGS=-E tests/bluez/run.sh ubuntu:26.04 connecting both_links daemon_restart
```

`-E` turns on BlueZ's experimental features. Name steps to run only those. `both_links` gives the board a Bluetooth Classic connection too, and `daemon_restart` restarts the service. Both run only when named.

## What it can and cannot show

It shows how the library works with a BlueZ version's D-Bus interface, GATT client and connection handling. It says nothing about radio range, interference, timing or a real controller's firmware. `btvirt` also reports no signal strength, so those checks are skipped.

Run one version at a time, because containers share the kernel's Bluetooth.

## Results

Measured on 2026-12-31 on Ubuntu 24.04 x86-64, with every step including `both_links` and `daemon_restart`.

| BlueZ | Distribution | Bearer interface | Result |
| --- | --- | --- | --- |
| 5.64 | Ubuntu 22.04 | None | 130 passed |
| 5.66 | Debian 12 | None | 130 passed |
| 5.72 | Ubuntu 24.04 | None | 130 passed |
| 5.82 | Debian 13 | None | 130 passed |
| 5.85 | Ubuntu 26.04 | Listed, but empty | 130 passed |
| 5.85 with `-E` | Ubuntu 26.04 | Never answers | 130 passed |
| 5.88 | Fedora 43 | Works | 134 passed |

The suite failed once on 5.64 between runs that passed, because BlueZ went on scanning after its client had gone. See [the known gaps](../../docs/roadmap.md#known-gaps).

These runs found two problems, now fixed: the library could not connect at all on 5.85, with or without `-E`. Only 5.88 can hold a Low Energy connection beside a Classic one, so `both_links` checks more there. On the others it checks that `connect` fails and leaves the Classic connection alone.
