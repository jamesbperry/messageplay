#!/usr/bin/env bash
# Build shairport-sync, the AirPlay receiver the bridge runs, as bridge/build/shairport-sync.
# The source is copied first, so the checkout it comes from is left as it was.
#
# Usage: bridge/build-shairport.sh [SOURCE]
#   SOURCE  a checkout of https://github.com/mikebrady/shairport-sync
#           (default: $SHAIRPORT_SRC, or ../github/shairport-sync beside this project's folder)
# On a Mac it needs: brew install autoconf automake libtool pkg-config popt libconfig openssl@3
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
src="${1:-${SHAIRPORT_SRC:-$here/../../../github/shairport-sync}}"
[ -f "$src/configure.ac" ] || { echo "No shairport-sync source at $src: name it, or set SHAIRPORT_SRC." >&2; exit 1; }
for tool in autoreconf pkg-config make; do
    command -v "$tool" >/dev/null || { echo "$tool is needed (see the top of this script)." >&2; exit 1; }
done
case "$(uname -s)" in
    Darwin) os=darwin mdns=--with-dns_sd ;;
    Linux) os=linux mdns=--with-avahi ;;
    FreeBSD) os=freebsd mdns=--with-avahi ;;
    *) echo "Do not know how to build for $(uname -s)." >&2; exit 1 ;;
esac
if command -v brew >/dev/null; then
    for formula in openssl@3 popt libconfig; do
        prefix="$(brew --prefix "$formula" 2>/dev/null || true)"
        [ -d "$prefix/lib/pkgconfig" ] && PKG_CONFIG_PATH="$prefix/lib/pkgconfig:${PKG_CONFIG_PATH:-}"
        [ -d "$prefix/include" ] && CPPFLAGS="-I$prefix/include ${CPPFLAGS:-}" LDFLAGS="-L$prefix/lib ${LDFLAGS:-}"
    done
    export PKG_CONFIG_PATH CPPFLAGS LDFLAGS
fi
work="$here/build/shairport-src"
mkdir -p "$work"
# With .git, so that the program knows its version.
rsync -a --delete --exclude '*.o' "$src/" "$work/"
cd "$work"
autoreconf -fi
# Classic AirPlay: the sound comes out of standard output, what is playing out of a pipe.
./configure --with-os="$os" "$mdns" --with-ssl=openssl --with-stdout --with-pipe --with-metadata --sysconfdir="$work/etc"
make -j "$(getconf _NPROCESSORS_ONLN 2>/dev/null || echo 4)"
cp shairport-sync "$here/build/shairport-sync"
echo "Built $here/build/shairport-sync:"
"$here/build/shairport-sync" -V
