#!/bin/bash
# Type-checks the whole iPhone app on Linux, where Apple's frameworks do not
# exist, against the stand-ins in Stubs/. It proves that the app is consistent
# with itself and with those stand-ins; only a build with xtool or Xcode proves
# it against Apple's own SDK. See "Checking the code without a Mac" in
# ../../README.md.
#
#   Tools/linux-check/check.sh          # prints the compiler's errors, if any
#
# LINUX_CHECK_DIR chooses the scratch folder (default: ios/.build/linux-check).
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
IOS=$(cd "$HERE/../.." && pwd)
OUT=${LINUX_CHECK_DIR:-$IOS/.build/linux-check}

rm -rf "$OUT/Sources"
mkdir -p "$OUT/Sources/App"
cp "$HERE/Package.swift" "$OUT/Package.swift"
cp -R "$HERE/Stubs/." "$OUT/Sources/"
cp -R "$IOS/Sources/UpgradeKit" "$OUT/Sources/UpgradeKit"

for file in "$IOS"/Sources/Upgrade/*.swift; do
  name=$(basename "$file")
  # Keychain.swift is nothing but Security calls: Stubs/App/Shim.swift stands in.
  [ "$name" = Keychain.swift ] && continue
  # One setting that Foundation on Linux does not let a program change.
  sed -e 's|^\( *\)configuration\.waitsForConnectivity = false$|\1// configuration.waitsForConnectivity = false|' \
    "$file" > "$OUT/Sources/App/$name"
done

swift build --package-path "$OUT" --scratch-path "$OUT/.build" "$@"
