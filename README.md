# MessagePlay

AirPlay to an Apple Newton. Choose "Newton" as the sound output on a Mac, or in the
AirPlay list on a phone, and the sound comes out of a MessagePad's speaker.

A Newton cannot be an AirPlay receiver itself: it has no multicast DNS to announce itself
with, and decoding Apple Lossless at 125 packets a second is far beyond NewtonScript. So
there are two parts:

    Mac or phone ──AirPlay──▶ bridge (on a computer) ──TCP, port 5460──▶ MessagePlay (on the Newton)

- **The bridge** (`bridge/`) runs on a computer on the same network. It runs
  [shairport-sync](https://github.com/mikebrady/shairport-sync) as the AirPlay receiver,
  turns its sound into something a Newton can play (mono, 22 or 11 kHz), and sends it on.
- **The app** (`newton/`) connects out to the bridge, and plays what it is sent through
  the Newton's sound channel. It shows the title and artist while something plays.

Sound reaches the speaker about a second after the sender sends it. AirPlay senders
allow for that, so music is in step with the sender's clock; video is not worth trying.

## Running it

Once, build the AirPlay receiver from a shairport-sync checkout (needs `autoconf`,
`automake`, `libconfig`, `openssl`, `ffmpeg` and `popt` from Homebrew):

    bridge/build-shairport.sh [path/to/shairport-sync]     # default: ../../github/shairport-sync

Then:

    bin/bridge                    # add --verbose to watch it work; --help for the rest

On the Newton, install `newton/build/MessagePlay.pkg` (built by `newton/build.sh`), open
MessagePlay, tap Settings, and write the address of the computer running the bridge. The
app connects when the slip closes, and from then on whenever it is opened; if the
connection drops it tries again every five seconds. It needs Newton Internet Enabler and
a working internet setup.

Settings also has the sound format, from best to lightest:

| Format | Bytes a second | |
| --- | --- | --- |
| 22 kHz, 16-bit | 44,000 | the best |
| 21.6 kHz, 16-bit | 43,200 | 21600 Hz looks to be the speaker's own rate, so Newton OS may have less to do |
| 18 kHz, 16-bit | 36,000 | a little less treble |
| 16 kHz, 16-bit | 32,000 | less treble still |
| 21.6 kHz, mu-law | 21,600 | full treble at half the bytes; a little grain on loud passages, no hiss |
| 10.8 kHz, 16-bit | 21,600 | clean but dull |
| 10.8 kHz, mu-law | 10,800 | the lightest |

On the network: the Newton must be able to open a TCP connection to the bridge's port
5460, so a router or firewall between them needs a rule for it. The sender (Mac, phone)
must be able to see the bridge's computer in the ordinary AirPlay way.

## Trying it without AirPlay

    bin/bridge --tone 441 --seconds 10        # a test tone to each Newton that connects
    ffmpeg -i song.mp3 -f s16le -ac 2 -ar 44100 - | bin/bridge --stdin

## Developing

    newton/build.sh               # src/*.ns -> build/MessagePlay.pkg
    newton/test.sh                # the app's logic, in newt64; prints ALL PASSED
    python3 bridge/test_bridge.py # the bridge
    bin/newton start              # a headless Newton (Einstein), its sound going to a file
    bin/newton app                # build, install and open the app in it
    bin/newton bridge 127.0.0.1   # set the bridge's address and open the app
    newton/test-emulator.sh       # tone through bridge and app, checked in what the Newton played

`bin/newton` and the build come from [optickit](../optickit); see `CLAUDE.md` for what
they need. `PROTOCOL.md` describes what the bridge and the app say to each other.

## What is known to work, and what is not

Tested in the Einstein emulator only, with a real AirPlay sender (pyatv) and with test
tones: all seven formats play unbroken, a flush drops what is queued, titles show,
and the app reconnects by itself. On a real MessagePad, 22 kHz 16-bit turned out to be
just more than it keeps up with, which is what the formats between are for. Things to
watch for there:

- The speaker's true sample rate. The bridge measures how fast the Newton takes sound and
  bends the rate to match (up to 3% either way), so a small difference is absorbed.
- Whether the processor keeps up with 16-bit at 22 kHz over a wireless card; if "gaps"
  on the app's screen counts up, choose a lighter format.
- The formats other than 22 kHz 16-bit have only been heard in the emulator, which runs
  Newton OS's own rate conversion and mu-law decoding but not a Newton's sound hardware.
- In the emulator, when the Newton is very busy (alerts, slips opening), the connection
  can stall and drop, and the app reconnects after five seconds. The trace shows Newton
  OS discarding segments it was given, and the emulator's TCP never sending them again. A
  real network sends them again, so this should not happen on a MessagePad.
- `newton/test-emulator.sh` fails about one run in four on a busy computer: a stretch of
  the tone comes out in half-second pieces and the bridge says the Newton is not keeping
  up. The half-second rhythm is the Newton's TCP resend timer, which points at the same
  emulator weakness, but that has not been shown.
