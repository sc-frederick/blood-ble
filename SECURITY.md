# Security

Report a vulnerability [privately on GitHub](https://github.com/sc-frederick/blood-ble/security/advisories/new). Do not open a public issue for it. This is a personal project, so there is no guaranteed response time. Fixes go into the newest version only.

Useful reports include memory errors in the C calls, crashes or unbounded memory use caused by a nearby device or another program on the system bus, and values delivered to the wrong session.

The library leaves pairing and encryption to BlueZ. It does not tell you whether a connection is encrypted, and a device's name and address can be faked. Do not rely on either to identify a device.
