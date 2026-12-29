# MessagePlay

AirPlay to a Newton: a Python bridge (`bridge/`) that runs shairport-sync and sends sound
over TCP to a NewtonScript app (`newton/`). README.md says how to run it, PROTOCOL.md what
goes over the wire.

## Working on it

- NewtonScript: use the `newtonscript` skill in `../optickit`. `newton/src/logic.ns` holds
  everything testable without a Newton (`MPLogic`); `newton/src/app.ns` the views, the
  endpoint and the sound channel.
- `newton/build.sh` copies every build to `~/Newton/MessagePlay.pkg`; keep it doing so.
- After a change, run all of: `newton/test.sh`, `python3 bridge/test_bridge.py`, and, with
  `bin/newton start` running, `newton/test-emulator.sh` (90 seconds; ends ALL PASSED).
- `bin/newton` is optickit's headless-Einstein harness. This project's `newton/newton.sh`
  adds `bin/newton bridge HOST [PORT] [FORMAT]` and sends the emulator's sound to
  `~/.newton-dev/messageplay/sound.raw` (16-bit big-endian mono, 22050 Hz), which needs an
  Einstein with `--audio=file:PATH`. `newton/tests/check-tone.py` checks a tone in it.
- `newton/native/qoa.c` is the QOA decoder, machine code in the package: after changing
  it run `newton/native-build.sh`, which rewrites `newton/src/native.ns` (kept, not built
  by `build.sh`). It may use no outside data, calls, division or long multiplies; the
  bridge's tests run the same C on this computer against a reference decoder.
  `bridge/qoa_encode.c` is the encoder, which the bridge compiles itself.
- A change to the protocol goes in PROTOCOL.md, `logic.ns`, the bridge and both test sets.

## Things that cost time once

- NewtonScript symbols ignore case, and a declared view's name is a slot of the base view:
  a method `ConnectButton` and a view declared `connectButton` are the same slot. Naming
  one over the other gives -48411 when the view is next touched. Views here end in
  `View` or `Control`.
- For a menu use `view:PopupMenu(items, {left, top, callbackContext})`, its place counted
  from the view's own corner. `protoPopupButton` and `DoPopup` both gave -48411 here.
- A script in a child view calls the app's methods as `base:Method()`; `:Method()` runs
  with the child as `self`.
- Sound frames: 16-bit needs `dataType: 2` (k16Bit) and `compressionType: 6`
  (kSampleLinear), high byte first; 8-bit is unsigned; mu-law is `dataType: k8Bit`,
  `compressionType: 1`. Any `samplingRate` plays at the right pitch (Newton OS converts). The channel's callback runs when a
  block ends, and `Stop()` calls it at once for every queued block.
- The ROM has sound codecs: TIMACodec (IMA ADPCM, QuickTime's packets of 34 bytes for 64
  samples), TGSMCodec (GSM 06.10, 8 kHz speech), TMuLawCodec, TDTMFCodec. A frame for one
  has `sndFrameType: 'codec`, `codecName`, `bufferSize: 10240`, `bufferCount: 4`,
  `compressionType: 6`, `dataType: k16Bit` (the ROM's own frames are at 0x424ae8 on). A
  codec frame ignores `start`, and decodes from the binary's first byte.
- Einstein tells Newton OS its speaker runs at 21600 Hz and plays at 22050, so it takes
  samples 1.8% faster than a Newton would; the app says so in its hello when
  `GetEinsteinVersionString` exists.
- Einstein's user-mode TCP never sends a segment twice. When Newton OS discards one (it
  does when very busy) the connection stalls and the Newton resets it after 3 seconds.
- The app's own `fPlaying` says whether the channel is running; `IsActive()` is true for a
  moment after the last callback.
