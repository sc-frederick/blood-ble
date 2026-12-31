# Contributing

Bug reports and pull requests are welcome. For a larger change, open an issue first.

**Report a bug.** Include the versions of Blood, BlueZ (`bluetoothctl --version`), Clang and your distribution, and the smallest program that shows the problem. Replace addresses, names and serial numbers with made-up ones such as `C0:00:00:00:00:01`, also in logs.

**Change the code.** Read [DESIGN.md](DESIGN.md) and [AGENTS.md](AGENTS.md), which has the rules for people and coding agents alike. Then:

1. Add a test. Most behavior can be tested with the simulator or the fake BlueZ, without hardware.
2. Run `tools/check.sh`. It needs Blood, Clang, libsystemd, dbus-daemon and Python 3 with PyGObject.
3. Say in the pull request what you tested on real hardware, if anything.

Write everything yourself from the Bluetooth, BlueZ, systemd and Blood documentation. Do not copy or adapt code from BlueZ or other Bluetooth libraries. Contributions are licensed under the [MIT license](LICENSE).

## Release

1. Set the same `version` in the three `package.blood` files under `ble/`, and replace `(unreleased)` in [CHANGELOG.md](CHANGELOG.md) with the date.
2. Commit to `main` and wait for the checks to pass.
3. Follow [Install](docs/install.md) in a new project, with the full commit hash in place of the tag.
4. Run `tools/version.sh v0.1.0`, then create an annotated tag with that name on the same commit and push it.

Never move or reuse a tag. `package.lock` files depend on it. If a release is broken, publish a new one.
