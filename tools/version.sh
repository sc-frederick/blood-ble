#!/bin/sh
# Prints the library's version. Fails if the three packages, the changelog or the given tag disagree.
#   tools/version.sh          before every commit, through tools/check.sh
#   tools/version.sh v0.1.0   before a release, and in CI for a pushed tag
set -eu
cd "$(dirname "$0")/.."
version=
for manifest in ble/package.blood ble/bluez/package.blood ble/testing/package.blood; do
  found=$(sed -n 's/^    version: "\(.*\)"$/\1/p' "$manifest")
  [ -n "$found" ] || { echo "$manifest has no version" >&2; exit 1; }
  [ "$found" = "${version:=$found}" ] || { echo "$manifest has version $found, not $version" >&2; exit 1; }
done
grep -q "^## $version (" CHANGELOG.md || { echo "CHANGELOG.md has no heading like: ## $version (date)" >&2; exit 1; }
if [ $# -gt 0 ]; then
  [ "$1" = "v$version" ] || { echo "tag $1 does not match version $version" >&2; exit 1; }
  ! grep -qF "## $version (unreleased)" CHANGELOG.md || { echo "CHANGELOG.md still calls $version unreleased" >&2; exit 1; }
fi
echo "$version"
