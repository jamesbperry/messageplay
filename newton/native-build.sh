#!/usr/bin/env bash
# Compile native/qoa.c and native/spectrum.c for the Newton's processor and write the
# machine code into src/native.ns, as function objects the package carries. Run it after changing anything
# in newton/native; native.ns is kept, so building the package needs no C compiler.
#
# Needs a clang that can make big-endian ARMv4 code (Apple's can) and python3.
# Usage: newton/native-build.sh        CLANG=/path/to/clang to use another compiler
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
. "$here/../bin/newton-dev.sh"
out="$here/src/native.ns"
tmp="$(mktemp "${TMPDIR:-/tmp}/messageplay-native.XXXXXX")"
trap 'rm -f "$tmp"' EXIT
# Every sample of QOA sound goes through this: built for speed.
"$NEWTON_DEV/tools/native-compile.sh" "$here/native/qoa.c" QoaDecode 5 MPLogic.nativeQoa -O2 > "$tmp"
# And every picture of the spectrum through this.
"$NEWTON_DEV/tools/native-compile.sh" "$here/native/spectrum.c" Spectrum 4 MPLogic.nativeSpectrum -O2 >> "$tmp"
# What a Newton would run and the Einstein emulator would not.
python3 "$here/native-check.py" "$tmp"
mv "$tmp" "$out"
trap - EXIT
echo "Wrote $out"
