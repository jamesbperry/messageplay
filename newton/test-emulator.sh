#!/usr/bin/env bash
# The whole way through, in the headless Newton: the bridge plays a test tone, the app
# connects and plays it, and what the Newton's speaker would have given out is checked
# for the tone, unbroken, in each sound format that is offered; and the screen is checked
# for the tone's bar in the spectrum while it plays, and for none after. Then the app is
# used as a person uses it, with the pen and the keys.
#
# Needs the headless Newton running with its sound going to a file, which this project's
# newton.sh arranges: bin/newton start, with the screen upright. Ends with ALL PASSED;
# takes about a minute.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
newton="$here/../bin/newton"
bridge="$here/../bridge/messageplay_bridge.py"
home="${NEWTON_HOME:-$HOME/.newton-dev/messageplay}"
sound="$home/sound.raw"
port=5461                      # not the usual one: a bridge may be running
seconds=6
after=8                        # from the app connecting to the tone: the app has opened by then
log="$(mktemp "${TMPDIR:-/tmp}/messageplay-bridge.XXXXXX")"
shot="$(mktemp "${TMPDIR:-/tmp}/messageplay-shot.XXXXXX")"
failed=0
. "$here/../bin/newton-dev.sh"     # NEWTON_DEV, for check-spectrum.py

[ -f "$sound" ] || { echo "No $sound: start the Newton with bin/newton start." >&2; exit 2; }
"$newton" status | grep -q Running || { echo "The Newton is not running: bin/newton start." >&2; exit 2; }

python3 "$bridge" --port "$port" --tone 441 --seconds "$seconds" --after "$after" 2> "$log" &
bridge_pid=$!
trap 'kill $bridge_pid 2>/dev/null; wait $bridge_pid 2>/dev/null; rm -f "$log" "$shot"' EXIT

pass() { echo "ok    $1"; }
fail() { echo "FAIL  $1"; failed=$((failed + 1)); }
frames() { echo $(( $(stat -f %z "$sound" 2>/dev/null || stat -c %s "$sound") / 2 )); }
# Waits until the bridge's log has COUNT lines with TEXT.
await() {
    local text="$1" count="$2" i=0
    while [ "$(grep -c "$text" "$log" || true)" -lt "$count" ]; do
        i=$((i + 1)); [ $i -gt 120 ] && return 1
        sleep 0.5
    done
}

# Einstein plays what Newton OS gives it a little fast, and the bridge makes up for
# that, so the tone comes out at its own pitch.
connections=0
# Formats 1 and 2 are ADPCM, which is off for now (newton/src/logic.ns).
for format in 0; do
    rate=22050; [ "$format" = 2 ] && rate=16333      # what the app asks for in Einstein
    "$newton" bridge 127.0.0.1 "$port" "$format" > /dev/null 2>&1
    connections=$((connections + 1))
    if ! await "connected:" "$connections"; then fail "format $format: the app did not connect"; continue; fi
    # bin/newton bridge comes back when the app has opened and its opening sounds are
    # over. The tone starts later than that; after it, what the app holds plays out.
    from="$(frames)"
    # The spectrum, looked at every second until the tone's bar is up.
    began=$SECONDS
    seen="no picture was taken"
    while [ $((SECONDS - began)) -lt $((after + seconds)) ]; do
        sleep 1
        "$newton" shot "$shot" > /dev/null
        if seen="$(python3 "$here/tests/check-spectrum.py" "$shot" tone 441 "$rate" 2>&1)"; then break; fi
    done
    case "$seen" in a\ bar*) pass "format $format, spectrum: $seen" ;; *) fail "format $format, spectrum: $seen" ;; esac
    left=$((after + seconds - (SECONDS - began)))
    [ "$left" -gt 0 ] && sleep "$left"
    if out="$(python3 "$here/tests/check-tone.py" "$sound" "$from" "$seconds" 441)"; then
        pass "format $format: $out"
    else
        fail "format $format: $out"
    fi
    # The sound is over: the bars have fallen.
    sleep 2
    "$newton" shot "$shot" > /dev/null
    if out="$(python3 "$here/tests/check-spectrum.py" "$shot" blank 2>&1)"; then
        pass "format $format, spectrum after: $out"
    else
        fail "format $format, spectrum after: $out"
    fi
done

# With the pen: Disconnect, then Connect.
gone="$(grep -c "gone:" "$log" || true)"
"$newton" tap 124 424
if await "gone:" $((gone + 1)); then pass "the Disconnect button"; else fail "the Disconnect button: the bridge still has the app"; fi
sleep 1
"$newton" tap 124 424
connections=$((connections + 1))
if await "connected:" "$connections"; then pass "the Connect button"; else fail "the Connect button: the app did not connect"; fi

# From Extras, with no address yet: write one in Settings, close the slip, and the app connects.
"$newton" close > /dev/null 2>&1
"$newton" ns "begin local p := GetAppPrefs('|MessagePlay:TRH|, {host: \"\", port: 5460, format: 0}); p.host := \"\"; p.port := $port; EntryChangeXmit(p, nil); end"
"$newton" ns "GetRoot().|MessagePlay:TRH|:Open()"
sleep 2
"$newton" tap 52 424           # Menu, in the bar along the bottom
sleep 1
"$newton" tap 54 389           # Settings
sleep 1
"$newton" tap 200 80           # the address line
sleep 1
"$newton" type "127.0.0.1"
sleep 1
"$newton" tap 284 225          # the slip's close box
connections=$((connections + 1))
# The Internet Enabler's slip may want its Connect tapped: open does that.
"$newton" open > /dev/null 2>&1 || true
if await "connected:" "$connections"; then pass "an address written in Settings"; else fail "an address written in Settings: the app did not connect"; fi

"$newton" bridge 127.0.0.1 5460 0 > /dev/null 2>&1 || true     # as it was
if [ "$failed" = 0 ]; then echo "ALL PASSED"; else echo "$failed FAILED. The bridge said:"; cat "$log"; exit 1; fi
