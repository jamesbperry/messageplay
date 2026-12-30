# What the bridge and the app say to each other

One TCP connection, opened by the Newton to the bridge (port 5460 unless told otherwise).
Version 2. The bridge serves version 1 as well, which differs only in having no CLOCK
block.

## The Newton's hello

One line of ASCII, ending in a newline:

    MPLAY 2 <rate> <bits> <blockBytes> <poolBlocks> <acks>

| Word | Meaning |
| --- | --- |
| `2` | the version |
| `rate` | samples a second the Newton will play, 8000 to 24000. 22026 and 11013 stand for the Newton's true rates, 22026.43172 and 11013.21586. In the Einstein emulator the app says 22050 for 21600 and 16333 for 16000, which is how fast that emulator really takes them. Once the bridge has told it otherwise (CLOCK, below) the app says that instead. |
| `bits` | `16` (signed, high byte first), `mu` (8-bit G.711 mu-law, silence is 255), `ima` (IMA ADPCM, below), `qoa` (QOA, below) or `8` (unsigned, silence is 128) |
| `blockBytes` | the size of every block the bridge is to send, 256 to 16384, header and all |
| `poolBlocks` | how many blocks the Newton can hold, 2 to 64 |
| `acks` | 1 if the Newton will say when it has finished with each block, 0 if not |

The app's formats: `21600 qoa 1656`, `21600 ima 2184`, `16000 ima 1606`: each block about
190 ms of sound. It holds 6 blocks and starts playing when 5 are queued, or at once when
told to (START_NOW, below). The bridge also
serves `16`, `mu` and `8`, which the app no longer asks for.

A hello the bridge cannot use closes the connection.

## From the bridge: blocks

Everything the bridge sends is a block of exactly `blockBytes` bytes, so the Newton can
read each straight into a sound buffer without copying:

| Byte | |
| --- | --- |
| 0 | `M` (77) |
| 1 | type |
| 2, 3 | count: how many of the payload's bytes mean something, high byte first |
| 4 | flags |
| 5 to 7 | zero |
| 8 on | payload, then zeros to the end of the block |

| Type | Payload |
| --- | --- |
| 1 AUDIO | samples, mono, in the format of the hello |
| 2 TEXT | title, a zero byte, artist, a zero byte; Mac Roman, `?` for what that cannot say |
| 3 FLUSH | none. The sender paused, stopped or skipped: drop every block queued. |
| 4 IDLE | the receiver's name in the AirPlay list, then a zero byte. Sent on connecting and every 3 seconds while there is no sound, so the Newton knows the bridge is there (the app gives up after 20 seconds of nothing). |
| 5 CLOCK | samples a second the Newton's speaker was found to take, a whole number in ASCII digits, then a zero byte. Only to a version 2 Newton. The app keeps it (if within 3% of what it set out with), says it as `rate` in its next hello, and shows it in Settings. |

### ADPCM blocks

With `ima` the sound is IMA ADPCM as QuickTime packs it ("ima4"), which the Newton's ROM
codec TIMACodec plays: packets of 34 bytes, each two bytes of header (the decoder's
value, top 9 bits, then its step index, 7 bits) and 64 samples of 4 bits, the earlier
sample of each byte in its low half. The codec believes the header of the first packet of
a frame, if it differs from where it stands, and runs on through the rest; so the encoder
runs on too.

The codec starts at a frame's first byte whatever the frame's `start` says, so for an
`ima` Newton **every block has its 8-byte header last**, after the payload and its
padding, and `blockBytes` less 8 must be a multiple of 34. The codec plays whole packets
and leaves the header alone.

### QOA blocks

With `qoa` the sound is [QOA](https://qoaformat.org)'s, in MessagePlay's own wrapping:
the payload is 16 bytes of the decoder's state (the last four samples, oldest first, then
the four weights; 16 bits each, signed, high byte first) and then slices of 8 bytes, each
4 bits of scale and 20 samples of 3 bits, as QOA has them. Every block starts from the
state it carries, so `blockBytes` less 24 must be a multiple of 8, and the encoder cuts
its own weights to 16 bits at each block's start, as the decoder will read them. The
header is in front, as usual. The Newton decodes with machine code in the package
(`newton/native/qoa.c`).

Flag bit 0, START_NOW, on an AUDIO block: play what is queued without waiting for the
pool to fill. A stream's last block has it, since no more is coming for now. So has its
first, when the blocks that fill the pool are made and follow at once: waiting for them
all to load would make the whole stream late by as long as that takes.

## From the Newton: acknowledgements

With `acks` 1, the Newton sends one byte (`k`) for each AUDIO block it has finished with,
played or dropped by a FLUSH. The bridge never has more than `poolBlocks - 1` AUDIO
blocks out unacknowledged, so the Newton always has a free block to read into, and the
bridge knows how much sound the Newton holds. TEXT, FLUSH, IDLE and CLOCK blocks are not
acknowledged and not counted.

With `acks` 0 the bridge just writes, and TCP holds it back when the Newton is full.

## Keeping time

The Newton's speaker is the clock, and the sound's pitch is left alone. The bridge
resamples to the rate of the hello, and from then on goes by the acknowledgements:

- **The Newton's clock.** How fast acknowledgements come, over 20 seconds to three
  minutes of unbroken sound, is how fast the Newton really plays. The bridge resamples to
  that, moving to a new measurement slowly. Once it is following a measurement that is a
  sample a second or more from what the Newton last said or was told, it tells the Newton
  (CLOCK; no more than once in 30 seconds), which says so in its next hello. The bridge
  also remembers it itself, until it is stopped, for the next connection from the same
  address with the same hello.
- **On time.** Each acknowledgement finds some sound not yet played: in the Newton's
  blocks, and waiting in the bridge. That much time passes between the bridge being given
  a sound and its being heard, and the bridge wants it to be the 1.1 seconds that fill
  the pool less a block and leave 0.35 seconds waiting. While it is a little more or less
  the bridge makes up to 0.1% less or more of the same sound, which cannot be heard.
- **Late.** When it is over a quarter of a second more, at four acknowledgements running,
  the bridge leaves out that many whole blocks of what it has not sent. That happens when
  the Newton has run out of sound and stood silent, which makes everything after as late
  as the silence was long. When the Newton has played all it was sent, the bridge leaves
  out at once whatever it holds beyond what will fill the pool and 0.35 seconds.

If more than 1.5 seconds pile up in the bridge all the same (the connection is not
taking them), it drops some. With `acks` 0 that is all it does.

At the start of a stream the Newton needs its pool filled. From AirPlay, shairport-sync
is told to hand sound over 1.1 seconds early (`--lead`), and the rush a stream opens
with fills the pool. A source that runs to the clock (`--tone`, `--stdin`) gets that much
silence put in front instead. When the blocks that fill the pool are all made within a
quarter of a second, the first says START_NOW. An opening that comes no faster than it
is played has no such word: the pool fills as the sound comes. Nor has any `ima` stream:
the ROM's codec, started on one block, turns away the blocks queued just after.

A stream that starts up to half a second late all the same (the Newton took that long to
load its first blocks) is held to where it started, with nothing left out.
