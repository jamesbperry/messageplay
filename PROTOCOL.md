# What the bridge and the app say to each other

One TCP connection, opened by the Newton to the bridge (port 5460 unless told otherwise).
Version 1.

## The Newton's hello

One line of ASCII, ending in a newline:

    MPLAY 1 <rate> <bits> <blockBytes> <poolBlocks> <acks>

| Word | Meaning |
| --- | --- |
| `1` | the version |
| `rate` | samples a second the Newton will play, 8000 to 24000. 22026 and 11013 stand for the Newton's true rates, 22026.43172 and 11013.21586. In the Einstein emulator the app says 22431 or 11215, which is how fast that emulator really takes them. |
| `bits` | `16` (signed, high byte first), `mu` (8-bit G.711 mu-law, silence is 255), `ima` (IMA ADPCM, below), `qoa` (QOA, below) or `8` (unsigned, silence is 128) |
| `blockBytes` | the size of every block the bridge is to send, 256 to 16384, header and all |
| `poolBlocks` | how many blocks the Newton can hold, 2 to 64 |
| `acks` | 1 if the Newton will say when it has finished with each block, 0 if not |

The app's formats: `21600 ima 2184`, `16000 ima 1606`, `21600 qoa 1656`: each block about
188 ms of sound. It holds 6 blocks and starts playing when 5 are queued. The bridge also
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

Flag bit 0, START_NOW, on an AUDIO block: no more is coming for now, so play what is
queued without waiting for the pool to fill. A stream's last block has it.

## From the Newton: acknowledgements

With `acks` 1, the Newton sends one byte (`k`) for each AUDIO block it has finished with,
played or dropped by a FLUSH. The bridge never has more than `poolBlocks - 1` AUDIO
blocks out unacknowledged, so the Newton always has a free block to read into, and the
bridge knows how much sound the Newton holds. TEXT, FLUSH and IDLE blocks are not
acknowledged and not counted.

With `acks` 0 the bridge just writes, and TCP holds it back when the Newton is full.

## Keeping time

The Newton's speaker is the clock. The bridge resamples to the rate of the hello, watches
how much sound is waiting (what it holds itself, less the Newton's free room), and bends
its resampling by up to 3% to keep 0.35 seconds waiting. If more than 1.5 seconds pile up
it drops some.

At the start of a stream the Newton needs its pool filled before it plays. From AirPlay,
shairport-sync is told to hand sound over 1.1 seconds early (`--lead`), and that burst
fills the pool. A source that runs to the clock (`--tone`, `--stdin`) gets that much
silence put in front instead.
