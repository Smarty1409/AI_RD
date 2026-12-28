#!/bin/zsh -f
# Stage 14A developer checks only. The app never invokes this script.
set -eu
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
root="${0:A:h:h}"
# Pin this Mac's existing venv and PSF interpreter. Never fall back to PATH.
python="$root/.venv/bin/python"
expected=/Library/Frameworks/Python.framework/Versions/3.14/bin/python3.14
if [[ "${python:A}" != "$expected" ]]; then
    echo "Unexpected virtual environment interpreter" >&2
    exit 1
fi
codesign --verify --strict -R='anchor apple generic and identifier "python3" and certificate leaf[subject.OU] = "BMM5U3QVKW"' "$expected"
if [[ "${1:-}" == --ipc-peer ]]; then
    cd /
    exec env -i PATH=/usr/bin:/bin "$python" -I -S -B "$root/scripts/verify_macos_python.py" --ipc-peer
fi

dev="$(xcode-select -p)"
swift_args=(--package-path "$root/macos" --scratch-path "$root/build/swift"
         --disable-xctest -Xswiftc -warnings-as-errors)
# Standalone Apple Command Line Tools place the Testing macros and libraries
# outside SwiftPM's default Xcode search paths.
if [[ -f "$dev/usr/lib/swift/host/plugins/testing/libTestingMacros.dylib" ]]; then
    swift_args+=(-Xswiftc -plugin-path -Xswiftc "$dev/usr/lib/swift/host/plugins/testing")
fi
if [[ -d "$dev/Library/Developer/Frameworks/Testing.framework" ]]; then
    swift_args+=(-Xlinker -rpath -Xlinker "$dev/Library/Developer/Frameworks"
              -Xlinker -rpath -Xlinker "$dev/Library/Developer/usr/lib")
fi
# The worker tests validate a real signed bundle without touching the Finder build.
"$root/scripts/build_macos.sh" --verification
swift test "${swift_args[@]}"

cd /
env -i PATH=/usr/bin:/bin "$python" -I -S -B "$root/scripts/verify_macos_python.py"
