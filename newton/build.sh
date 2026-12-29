#!/usr/bin/env bash
# Build the package: joins the sources (logic.ns, native.ns, then app.ns) into build/MessagePlay.ns, then makes build/MessagePlay.pkg with
# the shared package builder. Error messages count lines in the joined file.
# Every build is also copied to ~/Newton/MessagePlay.pkg.
# Usage: newton/build.sh [out.pkg]
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
. "$here/../bin/newton-dev.sh"
mkdir -p "$here/build"
# In the order they are needed: what a file uses comes before it.
{
    "$NEWTON_DEV/tools/newton-icon.py" "$here/src/icon.png"
    cat "$here/src/logic.ns" "$here/src/native.ns" "$here/src/app.ns"
} > "$here/build/MessagePlay.ns"
out="${1:-$here/build/MessagePlay.pkg}"
"$NEWTON_DEV/tools/newton-build.sh" "$here/build/MessagePlay.ns" "$out"
# Every build also goes to ~/Newton, where packages are picked up for a real Newton.
mkdir -p "$HOME/Newton"
cp "$out" "$HOME/Newton/MessagePlay.pkg"
echo "Copied to $HOME/Newton/MessagePlay.pkg"
