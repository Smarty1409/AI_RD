#!/bin/bash
# Local development bundle. This does not install, launch or grant permissions.
set -euo pipefail
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
root="$(cd "$(dirname "$0")/.." && pwd -P)"
out="$root/build"
mkdir -p "$out"
case "${1:-}" in
    "") app="$out/FRIDAY.app" ;;
    --verification) mkdir -p "$out/verification"; app="$out/verification/FRIDAY.app" ;;
    *) echo "Expected --verification or no arguments" >&2; exit 2 ;;
esac
if [[ -e "$app" || -L "$app" ]]; then
    if [[ -L "$app" ]] || ! codesign --verify --strict -R='identifier "local.ai-rd.friday"' "$app"; then
        echo "Existing output is not a verified local FRIDAY bundle. Refusing to replace it." >&2
        exit 1
    fi
fi

stage="$(mktemp -d "$out/.friday.XXXXXXXX")"
trap 'rm -rf -- "$stage"' EXIT
bundle="$stage/FRIDAY.app"
mkdir -p "$bundle/Contents/MacOS" "$bundle/Contents/Resources" "$stage/FRIDAY.iconset"
options=(--package-path "$root/macos" --scratch-path "$out/swift" --configuration release)
swift build "${options[@]}" --product FRIDAY -Xswiftc -warnings-as-errors
bin="$(swift build "${options[@]}" --show-bin-path)"
install -m 755 "$bin/FRIDAY" "$bundle/Contents/MacOS/FRIDAY"
plutil -lint "$root/macos/Info.plist"
install -m 644 "$root/macos/Info.plist" "$bundle/Contents/Info.plist"
mkdir -p "$bundle/Contents/Helpers"
helper="$bundle/Contents/Helpers/FridayLaunch"
swiftc -parse-as-library -swift-version 6 -warnings-as-errors -O -target arm64-apple-macosx14.0 \
    "$root/macos/Sources/FRIDAY/AppRegistry.swift" \
    "$root/macos/Sources/FRIDAY/ActionTarget.swift" "$root/macos/FridayLaunch.swift" -o "$helper"
codesign --force --sign - --timestamp=none --options runtime --identifier local.ai-rd.friday.launch "$helper"
codesign --verify --strict -R='identifier "local.ai-rd.friday.launch"' "$helper"
python="$root/.venv/bin/python"
expected=/Library/Frameworks/Python.framework/Versions/3.14/bin/python3.14
[[ "$(readlink "$python")" == python3.14 && "$(readlink "$root/.venv/bin/python3.14")" == "$expected" ]]
codesign --verify --strict -R='anchor apple generic and identifier "python3" and certificate leaf[subject.OU] = "BMM5U3QVKW"' "$expected"
codesign --verify --strict -R='anchor apple generic and identifier "org.python.python" and certificate leaf[subject.OU] = "BMM5U3QVKW"' \
    /Library/Frameworks/Python.framework/Versions/3.14/Resources/Python.app/Contents/MacOS/Python
install -m 644 "$root/scripts/worker_bootstrap.py" "$bundle/Contents/Resources/worker_bootstrap.py"
(cd / && env -i PATH=/usr/bin:/bin "$python" -I -S -B "$root/scripts/worker_bootstrap.py" --manifest) \
    > "$bundle/Contents/Resources/worker.json"
swift -warnings-as-errors "$root/macos/MakeIcon.swift" "$stage/FRIDAY.iconset"
iconutil -c icns "$stage/FRIDAY.iconset" -o "$bundle/Contents/Resources/FRIDAY.icns"
codesign --force --sign - --timestamp=none --options runtime --entitlements "$root/macos/FRIDAY.entitlements" "$bundle"
codesign --verify --strict -R='identifier "local.ai-rd.friday"' "$bundle"

# Build and validate in isolation before touching a previous build.
if [[ -d "$app" ]]; then
    mv "$app" "$stage/previous.app"
fi
if ! mv "$bundle" "$app"; then
    if [[ -d "$stage/previous.app" ]]; then mv "$stage/previous.app" "$app"; fi
    exit 1
fi
echo "Built $app"
