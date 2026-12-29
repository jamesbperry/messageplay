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
| `bits` | `16` (signed, high byte first), `mu` (8-bit G.711 mu-law, silence is 255) or `8` (unsigned, silence is 128) |
| `blockBytes` | the size of every block the bridge is to send, 256 to 16384, header and all |
| `poolBlocks` | how many blocks the Newton can hold, 2 to 64 |
| `acks` | 1 if the Newton will say when it has finished with each block, 0 if not |

The app's formats: `22026 16 8192`, `21600 16 8192`, `18000 16 6800`, `16000 16 6000`,
`21600 mu 4096`, `10800 16 4096`, `10800 mu 2048`: each block about 185 ms of sound. It
holds 6 blocks and starts playing when 5 are queued. The app no longer asks for plain
8-bit, which hisses; the bridge still serves it.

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
