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
MessagePlay, tap Menu and then Settings, and write the address of the computer running the
bridge. The
app connects when the slip closes, and from then on whenever it is opened; if the
connection drops it tries again every five seconds. It needs Newton Internet Enabler and
a working internet setup.

Settings has "Keep a log" (off unless ticked; Menu, Log shows it) and the sound format:

| Format | Bytes a second | |
| --- | --- | --- |
| 21.6 kHz, ADPCM | 11,475 | the best: full treble, decoded by the Newton's own codec |
| 16 kHz, ADPCM | 8,500 | lighter, a little less treble |
| 21.6 kHz, QOA | 8,760 | full treble in fewer bytes than either; decoded by machine code the app brings |

On the network: the Newton must be able to open a TCP connection to the bridge's port
5460, so a router or firewall between them needs a rule for it. The sender (Mac, phone)
must be able to see the bridge's computer in the ordinary AirPlay way.

The QOA format needs the bridge's encoder, which is C (`bridge/qoa_encode.c`): the bridge
compiles it with `cc` the first time a Newton asks for QOA, and turns that Newton away,
saying why, if it cannot.

## Trying it without AirPlay

    bin/bridge --tone 441 --seconds 10        # a test tone to each Newton that connects
    ffmpeg -i song.mp3 -f s16le -ac 2 -ar 44100 - | bin/bridge --stdin

## Developing

    newton/build.sh               # src/*.ns -> build/MessagePlay.pkg, and a copy in ~/Newton
    newton/native-build.sh        # native/qoa.c -> src/native.ns; only after changing the C
    newton/test.sh                # the app's logic, in newt64; prints ALL PASSED
    python3 bridge/test_bridge.py # the bridge
    bin/newton start              # a headless Newton (Einstein), its sound going to a file
    bin/newton app                # build, install and open the app in it
    bin/newton bridge 127.0.0.1   # set the bridge's address and open the app
    newton/test-emulator.sh       # 90 seconds: tone through bridge and app, checked in what the Newton played

`bin/newton` and the build come from [optickit](../optickit); see `CLAUDE.md` for what
they need. `PROTOCOL.md` describes what the bridge and the app say to each other.

## What is known to work, and what is not

Tested in the Einstein emulator only, with a real AirPlay sender (pyatv) and with test
tones: all three formats play unbroken, a flush drops what is queued, titles show,
and the app reconnects by itself. On a real MessagePad, plain 16-bit sound at 22 kHz
(44,000 bytes a second) was just more than it kept up with, and plain 8-bit hissed; the
formats above replace both, and have been heard only in the emulator, which runs Newton
OS's own codec and rate conversion but not a Newton's sound hardware. Things to watch for:

- The speaker's true sample rate. The bridge measures how fast the Newton takes sound and
  bends the rate to match (up to 3% either way), so a small difference is absorbed.
- While sound plays, the app's screen says how long a block takes to load against how
  long it plays for ("load 60 of 189 ms"). Load near the block's length means the network
  cannot carry that format; choose one with fewer bytes.
- Whether the processor keeps up over a wireless card; if "gaps"
  on the app's screen counts up, choose a lighter format.
- In the emulator, when the Newton is very busy (alerts, slips opening), the connection
  can stall and drop, and the app reconnects after five seconds. The trace shows Newton
  OS discarding segments it was given, and the emulator's TCP never sending them again. A
  real network sends them again, so this should not happen on a MessagePad.
- `newton/test-emulator.sh` fails about one run in four on a busy computer: a stretch of
  the tone comes out in half-second pieces and the bridge says the Newton is not keeping
  up. The half-second rhythm is the Newton's TCP resend timer, which points at the same
  emulator weakness, but that has not been shown.
