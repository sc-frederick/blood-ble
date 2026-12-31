# Upstream limitations

Checked against Blood 0.0.28. Recheck this list when the pinned version changes.

| Limitation | What we do |
| --- | --- |
| Clang 23.1.0 to 23.1.6 can miscompile loops at `-O2` and `-O3`. Blood warns about it. Arch currently ships 23.1.5. | Checks use `--dev` (`-O0`) by default. For a release build on Arch, run `sudo pacman -S clang22` and set `BLOOD_CC=/usr/lib/llvm22/bin/clang`. With Clang 22.1.8 on Arch and Clang 18.1.3 on Ubuntu 24.04, `tools/check.sh --release` passes on x86-64. CI uses Clang 18. |
| `std.ffi.CStr` has the wrong size as a pointee or struct field ([#9960](https://github.com/anomalyco/blood/issues/9960), [#3068](https://github.com/anomalyco/blood/issues/3068)). | `sd_bus.blood` receives `const char *` results as `u64` and copies the text with `strnlen` and `memcpy`. `CStr` is used only for arguments. |
| Moving a `linear` handle into an `extern service` call is refused ([#7017](https://github.com/anomalyco/blood/issues/7017)). | `Message` is `linear` and wraps a `Copy` raw handle. Only `Message.release` unwraps it. |
| A layer in a library cannot provide its own `extern service`. | `ble.bluez.Live` groups the foreign service `Sys` with the `Client` layer, so programs still provide one name. |
| `std.sys.Poll` needs a capability such as `.Net`, even to wait on a local socket. | `ble.bluez` and its dependents declare `.Net`. |
| There is no `pkg-config` lookup ([#13068](https://github.com/anomalyco/blood/issues/13068)). | The manifest links `systemd` by name, so the library must be on the linker's default path. |
