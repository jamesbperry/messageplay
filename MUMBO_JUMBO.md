# Mumbo jumbo

The technical bits of [MessagePlay](README.md): how it works, how to run it, how to work
on it, and how well it works. [PROTOCOL.md](PROTOCOL.md) goes further still.

## How it works

A Newton cannot be an AirPlay receiver itself: it has no multicast DNS to announce itself
with, and decoding Apple Lossless at 125 packets a second is far beyond NewtonScript. So
there are two parts.

```mermaid
flowchart LR
    S["Mac or phone"] -- AirPlay --> B["bridge<br/>(any computer on the network)"]
    B -- "TCP, port 5469" --> N["MessagePlay<br/>(on the Newton)"]
```

- **The bridge** (`bridge/`) runs
  [shairport-sync](https://github.com/mikebrady/shairport-sync) as the AirPlay receiver,
  turns its sound into something a Newton can play (mono, 21.6 kHz, QOA), and sends it on.
- **The app** (`newton/`) connects out to the bridge and plays what it is sent through
  the Newton's sound channel.

Sound reaches the speaker about a second after the sender sends it. AirPlay senders
allow for that, so music is in step with the sender's clock; video is not worth trying.
[PROTOCOL.md](PROTOCOL.md) has what the two say to each other.

The sound travels as [QOA](https://qoaformat.org): good enough for the Newton's built-in audiophile speaker at 8,760 
bps,
decoded on the Newton's ARM by ~100ish lines of C (`newton/native/qoa.c`). The
spectrum is machine code in the package too (`newton/native/spectrum.c`).

## Quick start

**1. Build the AirPlay receiver**, once, from a shairport-sync checkout (needs `autoconf`,
`automake`, `libconfig`, `openssl`, `ffmpeg` and `popt` from Homebrew):

    bridge/build-shairport.sh [path/to/shairport-sync]     # default: ../../github/shairport-sync

**2. Run the bridge:**

    bin/bridge                    # add --verbose to watch it work; --help for the rest

**3. On the Newton**, install `newton/build/MessagePlay.pkg` (built by `newton/build.sh`),
open MessagePlay, tap Menu and then Settings, and write the address of the computer
running the bridge. The app connects when the slip closes, and from then on whenever it
is opened. It needs Newton Internet Enabler and a working internet setup.

**4. Play something** to “Newton”.

On the network: the Newton must be able to open a TCP connection to the bridge's port
5469, so a router or firewall between them needs a rule for it. The sender must be able
to see the bridge's computer in the ordinary AirPlay way.

### No AirPlay to hand?

    bin/bridge --tone 441 --seconds 10        # a test tone to each Newton that connects
    ffmpeg -i song.mp3 -f s16le -ac 2 -ar 44100 - | bin/bridge --stdin

## On the Newton

<p align="center">
  <img src="docs/ready.png" width="300" alt="The app connected and waiting: Ready">
  &nbsp;&nbsp;
  <img src="docs/settings.png" width="300" alt="The Settings slip: bridge address, port, sound format and the measured speaker clock">
</p>

| | |
| --- | --- |
| **Volume** | The slider in the bottom bar is the Newton's own volume, the one its Sound preferences show: ten steps of 3 dB, and silence at the left end. |
| **Sound format** | 21.6 kHz QOA, 8,760 bytes a second, full treble; decoded by machine code the app brings. |
| **Speaker clock** | What the bridge measured the speaker to really run at. Kept for next time; shown in bold when it is not what the app set out with. |
| **Keep a log** | Off unless ticked; Menu, Log shows it. |
| **Show diagnostics while playing** | Load times, gaps and the like, on the app's screen. |

The QOA encoder on the bridge's side is C (`bridge/qoa_encode.c`): the bridge compiles it
with `cc` the first time a Newton asks for QOA, and turns that Newton away, saying why,
if it cannot.

Two ADPCM formats (21.6 and 16 kHz, decoded by the Newton's own codec) are still in the
app and the bridge, but switched off and not tested: `off: true` in
`newton/src/logic.ns`, `ADPCM = False` in `bridge/test_bridge.py`, and the list of
formats in `newton/test-emulator.sh`.

## Developing

    newton/build.sh               # src/*.ns -> build/MessagePlay.pkg, and a copy in ~/Newton
    newton/native-build.sh        # native/*.c -> src/native.ns; only after changing the C
    newton/test.sh                # the app's logic, in newt64; prints ALL PASSED
    python3 bridge/test_bridge.py # the bridge
    bin/newton start              # a headless Newton (Einstein), its sound going to a file
    bin/newton app                # build, install and open the app in it
    bin/newton bridge 127.0.0.1   # set the bridge's address and open the app
    newton/test-emulator.sh       # a minute: tone through bridge and app, checked in what the Newton played and showed

`bin/newton` and the build come from optickit, checked out beside this repository; see
`CLAUDE.md` for what they need.

## How well it works

The automated checks run in the Einstein emulator, with test tones: the sound plays
unbroken, a flush drops what is queued, titles show, and the app reconnects by itself.
Real AirPlay from Apple Music has been played through it there too (the pictures here
and in the README).
Einstein runs Newton OS's own sound code but not a Newton's sound hardware, so a real
MessagePad is where the surprises are.

<details>
<summary><b>Things to watch for</b></summary>

- **The speaker's true sample rate.** The bridge measures how fast the Newton takes sound
  (over the first 20 seconds, then for as long as it plays) and resamples to that, up to
  3% either way; `--verbose` shows it as "its clock". It tells the app, which keeps it
  for next time. Pitch is otherwise left alone: to stay on time the rate moves by 0.1% at
  most. Until a clock far from what the app said has been measured, the first half minute
  may run out of sound or skip.
- **Gaps cost a skip, never a change of pitch.** When the Newton runs out of sound it is
  silent until it is full again, and the sound after would be late by that long. The
  bridge leaves that much out instead ("fell behind: left out 0.38 s").
- **A slow network.** With diagnostics on, the app's screen says how long a block takes to
  load against how long it plays for ("load 60 of 189 ms"). Load near the block's length
  means the network cannot carry the format.
- **A slow processor.** If "gaps" in the diagnostics counts up over a wireless card, the
  Newton is not keeping up.
- **Volume while playing.** Moving the slider sets the level on the sound itself, and
  the system volume once playing stops. This has not been confirmed on a real MessagePad.
- **In the emulator only:** when the Newton is very busy (alerts, slips opening), the
  connection can stall and drop, and the app reconnects after five seconds. Newton OS
  discards segments it was given, and the emulator's TCP never sends them again; a real
  network does.
- **`newton/test-emulator.sh` fails about one run in four on a busy computer:** a stretch
  of the tone comes out in half-second pieces and the bridge says the Newton is not
  keeping up. The half-second rhythm is the Newton's TCP resend timer, which points at
  the same emulator weakness, but that has not been shown.

</details>
