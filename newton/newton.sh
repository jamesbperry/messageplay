# What bin/newton needs to know about this app, and the commands the app adds to it.
# docs/projects.md in optickit describes everything that can go here.
# This file's folder is $project.
newton_api=1

app_symbol='MessagePlay:TRH'                      # kAppSymbol, without the bars
app_package="$project/build/MessagePlay.pkg"
app_build="$project/build.sh"
app_network=yes                             # with a bridge address set, it asks for a connection on opening

# A Newton of this app's own, so that two apps do not disturb each other.
NEWTON_HOME="${NEWTON_HOME:-$HOME/.newton-dev/messageplay}"

#: bridge HOST [PORT] [FORMAT]   set the bridge's address (FORMAT 0, 1 or 2) and open the app
# Writes the app's preferences while it is closed, as its Settings slip would.
cmd_bridge() {
    local host="${1:?bin/newton bridge HOST [PORT] [FORMAT]}" port="${2:-5469}" format="${3:-0}"
    case "$host$port$format" in *[!0-9A-Za-z.-]*) die "Not an address, a port and a format." ;; esac
    close_app
    send "ns begin local p := GetAppPrefs('|$app_symbol|, {host: \"\", port: 5469, format: 0}); p.host := \"$host\"; p.port := $port; p.format := $format; EntryChangeXmit(p, nil); end"
    open_app
}

# What the Newton plays goes to a file, at the speed a speaker would play it: 16-bit signed
# big-endian mono at 22050 Hz. out.log beside it notes each start and stop.
export NEWTON_AUDIO="${NEWTON_AUDIO:-file:$NEWTON_HOME/sound.raw}"
