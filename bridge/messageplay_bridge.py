#!/usr/bin/env python3
"""The MessagePlay bridge: sound for a Newton.

Takes 16-bit stereo sound at 44100 Hz from an AirPlay receiver (shairport-sync), or from
standard input, or a test tone; makes of it what a Newton can play; and sends that to every
Newton whose MessagePlay app has connected. PROTOCOL.md describes what goes over the wire.

Needs only Python 3 and its standard library.
"""

import argparse
import base64
import collections
import math
import operator
import os
import random
import re
import select
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from array import array

SOURCE_RATE = 44100
HEADER_BYTES = 8
AUDIO, TEXT, FLUSH, IDLE = 1, 2, 3, 4
START_NOW = 1

# A Newton names the rate it expects to play at. These two are the Mac's old rates, which
# Newton sound frames use, and are not whole numbers.
EXACT_RATES = {22026: 22026.43172, 11013: 11013.21586}
RATES = range(8000, 24001)
BLOCK_BYTES = range(256, 16385)

STALL_SECONDS = 0.3         # no sound from the source for this long: play out what is held
IDLE_SECONDS = 3.0          # how often a Newton hears from us when nothing plays
TARGET_SECONDS = 0.35       # sound we aim to hold for a Newton, so that its own store stays full
MOST_SECONDS = 1.5          # more than this held and the Newton is not keeping up: drop some
MOST_BEND = 0.03            # how far the rate may be bent to keep the two clocks together
BEND_NOW = 0.03             # bend per second held too much or too little, at once
BEND_LATER = 0.001          # and per second that it stays so
SETTLE_SECONDS = 2.0        # at the start of a stream, before any bending
SOURCE_LEAD = 1.1           # how long before it is due shairport-sync is asked to hand sound over
SEND_TIMEOUT = 30.0


def log(*words):
    print(time.strftime("%H:%M:%S"), *words, file=sys.stderr, flush=True)


def header(kind, count=0, flags=0):
    return struct.pack(">cBHB3x", b"M", kind, count, flags)


def block(kind, block_bytes, payload=b"", flags=0, header_last=False):
    """One block: always block_bytes long, whatever it holds. Its header is in front of
    what it holds, or after it at the block's very end."""
    room = block_bytes - HEADER_BYTES
    payload = bytes(payload[:room])
    if header_last:
        return payload + bytes(room - len(payload)) + header(kind, len(payload), flags)
    return header(kind, len(payload), flags) + payload + bytes(room - len(payload))


def newton_text(text):
    """Text as a Newton's ExtractCString reads it: Mac Roman, ended by a zero byte."""
    return text.replace("\0", " ").encode("mac_roman", "replace") + b"\0"


class Resampler:
    """44100 Hz mono to a Newton's rate, by a windowed-sinc filter read at moving positions.

    step is how many source samples go by per sample made; bend() changes it a little so
    that a Newton whose clock runs fast or slow gets as much sound as it plays.
    """

    PHASES = 64

    def __init__(self, rate):
        self.base = SOURCE_RATE / rate
        self.step = self.base
        # Wide enough for four zero crossings of the filter on each side.
        self.half = max(8, int(math.ceil(4 * self.base)))
        cutoff = 0.92 / self.base       # of the source's rate; just under the new Nyquist
        self.taps = []
        for phase in range(self.PHASES):
            frac = phase / self.PHASES
            row = []
            for k in range(-self.half + 1, self.half + 1):
                x = k - frac
                sinc = 1.0 if x == 0 else math.sin(math.pi * cutoff * x) / (math.pi * cutoff * x)
                window = 0.5 + 0.5 * math.cos(math.pi * x / self.half) if abs(x) < self.half else 0.0
                row.append(sinc * window)
            total = sum(row)
            self.taps.append([t / total for t in row])
        self.reset()

    def reset(self):
        self.held = [0.0] * (2 * self.half)     # source samples not yet finished with
        self.at = float(self.half - 1)          # where in held the next sample is read

    def bend(self, by):
        self.step = self.base * (1.0 + by)

    def feed(self, samples):
        """Source samples in, a list of samples at the new rate out."""
        held = self.held
        held.extend(samples)
        out = []
        at, step, half, taps, phases = self.at, self.step, self.half, self.taps, self.PHASES
        last = len(held) - half - 1
        mul = operator.mul
        while at < last:
            i = int(at)
            row = taps[int((at - i) * phases)]
            out.append(sum(map(mul, row, held[i - half + 1:i + half + 1])))
            at += step
        drop = int(at) - half + 1
        if drop > 0:
            del held[:drop]
            at -= drop
        self.at = at
        return out


def mulaw_byte(v):
    """A 16-bit sample as G.711 mu-law: a sign, three bits of size, four of detail, all
    turned over. Silence is 255."""
    sign = 0x80 if v < 0 else 0
    s = min(-v if v < 0 else v, 32635) + 132
    size = s.bit_length() - 8
    return ~(sign | size << 4 | (s >> (size + 3)) & 0x0F) & 0xFF


MULAW = bytes(mulaw_byte(v) for v in range(-32768, 32768))      # by sample + 32768


def encode(samples, coding, gain, dither):
    """Samples as the bytes of a Newton sound frame. coding is 16 (signed, high byte
    first), "mu" (8-bit mu-law) or 8 (unsigned)."""
    if coding == 16:
        clipped = [32767 if v > 32767 else -32768 if v < -32768 else int(v)
                   for v in (s * gain for s in samples)]
        return struct.pack(">%dh" % len(clipped), *clipped)
    if coding == "mu":
        table = MULAW
        return bytes([table[65535 if v > 32767 else 0 if v < -32768 else int(v) + 32768]
                      for v in (s * gain for s in samples)])
    out = bytearray(len(samples))
    for i, s in enumerate(samples):
        if -1.0 < s < 1.0:
            out[i] = 128        # silence stays silent
            continue
        # A little noise before rounding, so that quiet passages hiss rather than crackle.
        v = int((s * gain + (dither.random() + dither.random() - 0.5) * 256.0) // 256) + 128
        out[i] = 255 if v > 255 else 0 if v < 0 else v
    return bytes(out)


IMA_STEPS = (
    7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 19, 21, 23, 25, 28, 31, 34, 37, 41, 45, 50, 55, 60, 66,
    73, 80, 88, 97, 107, 118, 130, 143, 157, 173, 190, 209, 230, 253, 279, 307, 337, 371, 408,
    449, 494, 544, 598, 658, 724, 796, 876, 963, 1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066,
    2272, 2499, 2749, 3024, 3327, 3660, 4026, 4428, 4871, 5358, 5894, 6484, 7132, 7845, 8630,
    9493, 10442, 11487, 12635, 13899, 15289, 16818, 18500, 20350, 22385, 24623, 27086, 29794,
    32767)
IMA_TURNS = (-1, -1, -1, -1, 2, 4, 6, 8)
IMA_PACKET = 34             # bytes: two of where the decoder stands, then 64 samples of 4 bits
IMA_SAMPLES = 64


class ImaEncoder:
    """IMA ADPCM as QuickTime packs it ("ima4"), which is what the Newton's own TIMACodec
    plays: each sample is 4 bits saying how far, in steps whose size follows the sound,
    it lies from where the last one left the decoder. A packet starts with the decoder's
    place (its top 9 bits) and step (7 bits), so a lost or dropped packet costs no more
    than itself."""

    def __init__(self):
        self.held = []
        self.at = 0
        self.step = 0

    def feed(self, samples, gain):
        held = self.held
        held.extend(samples) if gain == 1.0 else held.extend(s * gain for s in samples)
        out = bytearray()
        whole = len(held) - len(held) % IMA_SAMPLES
        for start in range(0, whole, IMA_SAMPLES):
            out += self.packet(held[start:start + IMA_SAMPLES])
        del held[:whole]
        return bytes(out)

    def finish(self):
        """What is held, made up to a packet with more of its last sample."""
        if not self.held:
            return b""
        held = self.held + [self.held[-1]] * (IMA_SAMPLES - len(self.held))
        self.held = []
        return bytes(self.packet(held))

    def packet(self, samples):
        steps, turns = IMA_STEPS, IMA_TURNS
        at = self.at                    # the header has room for all but its low 7 bits
        index = self.step
        out = bytearray(IMA_PACKET)
        out[0] = at >> 8 & 0xFF
        out[1] = at & 0x80 | index
        nibbles = []
        for s in samples:
            step = steps[index]
            diff = int(s) - at
            if diff < 0:
                nibble = 8
                diff = -diff
            else:
                nibble = 0
            moved = step >> 3
            if diff >= step:
                nibble |= 4
                diff -= step
                moved += step
            if diff >= step >> 1:
                nibble |= 2
                diff -= step >> 1
                moved += step >> 1
            if diff >= step >> 2:
                nibble |= 1
                moved += step >> 2
            at = at - moved if nibble & 8 else at + moved
            at = 32767 if at > 32767 else -32768 if at < -32768 else at
            index += turns[nibble & 7]
            index = 0 if index < 0 else 88 if index > 88 else index
            nibbles.append(nibble)
        out[2:] = bytes(low | high << 4 for low, high in zip(nibbles[::2], nibbles[1::2]))
        self.at = at
        self.step = index
        return out


QOA_STATE = 16              # bytes at the start of a block: four samples and four weights
QOA_SLICE = 8               # bytes: the size of its steps, then 20 samples of 3 bits
QOA_SAMPLES = 20
QOA_SOURCE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "qoa_encode.c")
qoa_library = None


def load_qoa():
    """The QOA encoder, which is C (qoa_encode.c): compiled here the first time, and
    again when its source is newer. Raises OSError if that cannot be done."""
    global qoa_library
    if qoa_library is None:
        import ctypes
        folder = os.path.join(os.path.dirname(QOA_SOURCE), "build")
        built = os.path.join(folder, "mpqoa.dylib" if sys.platform == "darwin" else "mpqoa.so")
        if not os.path.exists(built) or os.path.getmtime(built) < os.path.getmtime(QOA_SOURCE):
            os.makedirs(folder, exist_ok=True)
            made = subprocess.run([os.environ.get("CC", "cc"), "-O2", "-shared", "-fPIC", "-o", built, QOA_SOURCE],
                                  capture_output=True, text=True)
            if made.returncode:
                raise OSError("the QOA encoder would not compile: " + made.stderr.strip()[-300:])
        qoa_library = ctypes.CDLL(built)
        qoa_library.mpqoa_block.restype = None
    return qoa_library


class QoaEncoder:
    """QOA: 3 bits a sample, each saying how far it lies from what four weights make of
    the four before it (see newton/native/qoa.c, which decodes it on the Newton). feed
    gives whole blocks only, each of `slices` slices behind the state it starts from."""

    def __init__(self, slices):
        import ctypes
        self.ctypes = ctypes
        self.library = load_qoa()
        self.slices = slices
        self.held = []
        self.lms = (ctypes.c_int * 8)(0, 0, 0, 0, 0, 0, -8192, 16384)
        self.before = ctypes.c_int(0)

    def block(self, samples):
        ctypes = self.ctypes
        slices = len(samples) // QOA_SAMPLES
        clipped = [32767 if v > 32767 else -32768 if v < -32768 else int(v) for v in samples]
        out = ctypes.create_string_buffer(QOA_STATE + QOA_SLICE * slices)
        self.library.mpqoa_block((ctypes.c_short * len(clipped))(*clipped), slices, self.lms,
                                 ctypes.byref(self.before), out)
        return out.raw

    def feed(self, samples, gain):
        held = self.held
        held.extend(samples) if gain == 1.0 else held.extend(s * gain for s in samples)
        out = b""
        size = self.slices * QOA_SAMPLES
        while len(held) >= size:
            out += self.block(held[:size])
            del held[:size]
        return out

    def finish(self):
        """What is held, made up to whole slices with more of its last sample."""
        held = self.held
        if not held:
            return b""
        held += [held[-1]] * (-len(held) % QOA_SAMPLES)
        self.held = []
        return self.block(held)


SILENCE = {16: b"\0\0", "mu": b"\xff", 8: b"\x80", "ima": bytes(IMA_PACKET), "qoa": b""}
CODING_NAMES = {16: "16-bit", "mu": "mu-law", 8: "8-bit", "ima": "IMA ADPCM", "qoa": "QOA"}
# Bytes a sample. A Newton skips a block's header by starting its sound frame some
# samples in. Its ADPCM codec starts at the frame's first byte whatever the frame says, so
# there the header comes last, where it is less than a packet and the codec leaves it.
BYTES_A_SAMPLE = {16: 2.0, "mu": 1.0, 8: 1.0, "ima": IMA_PACKET / IMA_SAMPLES}       # QOA: by the block


class Client(threading.Thread):
    """One Newton: its own resampler, its own store of sound waiting to go."""

    def __init__(self, bridge, sock, peer):
        super().__init__(daemon=True)
        self.bridge, self.sock, self.peer = bridge, sock, peer
        self.cond = threading.Condition()
        self.waiting = collections.deque()      # lists of mono source samples
        self.waiting_samples = 0
        self.flush_asked = False
        self.text = None
        self.last_sound = 0.0                   # when the source last gave us any
        self.gone = False
        self.sent_blocks = 0         # blocks of sound sent
        self.acked = 0               # and of those, how many the Newton has finished with
        self.closed = False
        self.dropped = 0

    # Called from the source's thread.
    def sound(self, samples):
        with self.cond:
            self.waiting.append(samples)
            self.waiting_samples += len(samples)
            self.last_sound = time.monotonic()
            most = int(MOST_SECONDS * SOURCE_RATE)
            if self.waiting_samples > most:
                keep = int(TARGET_SECONDS * SOURCE_RATE)
                while self.waiting_samples > keep and len(self.waiting) > 1:
                    self.waiting_samples -= len(self.waiting.popleft())
                    self.dropped += 1
                log(self.peer, "is not keeping up: dropped some sound")
            self.cond.notify()

    def flush(self):
        with self.cond:
            self.waiting.clear()
            self.waiting_samples = 0
            self.flush_asked = True
            self.cond.notify()

    def say(self, text):
        with self.cond:
            self.text = text
            self.cond.notify()

    def hello(self):
        self.sock.settimeout(10.0)
        line = b""
        while not line.endswith(b"\n"):
            byte = self.sock.recv(1)
            if not byte or len(line) > 80:
                raise ValueError("no hello")
            line += byte
        words = line.decode("ascii", "replace").split()
        if len(words) != 7 or words[0] != "MPLAY" or words[1] != "1":
            raise ValueError("not a MessagePlay hello: %r" % line)
        bits = words[3] if words[3] in ("mu", "ima", "qoa") else int(words[3])
        rate, size, blocks, acks = (int(word) for word in words[2:3] + words[4:])
        if (rate not in RATES or bits not in SILENCE or size not in BLOCK_BYTES or size % 2
                or not 2 <= blocks <= 64 or acks not in (0, 1)):
            raise ValueError("a hello we cannot serve: %r" % line)
        if bits == "ima" and (size - HEADER_BYTES) % IMA_PACKET:
            raise ValueError("ADPCM blocks hold whole packets of %d bytes: %r" % (IMA_PACKET, line))
        if bits == "qoa":
            if size < HEADER_BYTES + QOA_STATE + QOA_SLICE or (size - HEADER_BYTES - QOA_STATE) % QOA_SLICE:
                raise ValueError("QOA blocks hold 16 bytes and whole slices of 8: %r" % line)
            load_qoa()      # an OSError here says why not
        return rate, bits, size, blocks, acks == 1

    def run(self):
        try:
            rate, bits, size, blocks, acks = self.hello()
            log(self.peer, "connected: %d Hz, %s, %d blocks of %d bytes%s"
                % (rate, CODING_NAMES[bits], blocks, size, "" if acks else ", and it will not say what it has played"))
            self.sock.settimeout(SEND_TIMEOUT)
            if acks:
                threading.Thread(target=self.read_acks, daemon=True).start()
            self.serve(EXACT_RATES.get(rate, float(rate)), bits, size, blocks, acks)
        except (OSError, ValueError) as problem:
            log(self.peer, "gone:", problem)
        finally:
            self.gone = True
            try:
                self.sock.close()
            except OSError:
                pass
            self.bridge.forget(self)

    def read_acks(self):
        """The Newton sends one byte for every block of sound it has finished with."""
        try:
            while True:
                try:
                    data = self.sock.recv(64)
                except TimeoutError:
                    continue
                if not data:
                    break
                with self.cond:
                    self.acked += len(data)
                    self.cond.notify()
        except OSError:
            pass
        with self.cond:
            self.closed = True
            self.cond.notify()

    def serve(self, rate, bits, size, blocks, acks):
        room = size - HEADER_BYTES
        slices = (room - QOA_STATE) // QOA_SLICE

        def coder():
            return ImaEncoder() if bits == "ima" else QoaEncoder(slices) if bits == "qoa" else None

        ima = coder()               # the encoder, for the codings that have one
        last = bits == "ima"        # where a block's header goes
        if bits == "qoa":
            bytes_a_second = rate * room / (slices * QOA_SAMPLES)
        else:
            bytes_a_second = rate * BYTES_A_SAMPLE[bits]
        block_seconds = room / bytes_a_second
        # A Newton that says what it has played is sent no more blocks than it can hold,
        # less one: it then always has a block free to read a FLUSH into. One that does
        # not is sent whatever its connection will take.
        most_out = blocks - 1 if acks else None
        # At the start of a stream the Newton's blocks want filling, and we want to hold
        # what we aim to: about 1.1 seconds of sound in all. shairport-sync hands its
        # sound over that much before it is due (see SHAIRPORT_CONF), so the stream's own
        # opening does it, and the Newton plays each sound when the sender meant it to be
        # heard. A source that runs to the clock gets silence in front instead.
        wanted = (blocks - 2) * block_seconds + TARGET_SECONDS
        if bits == "qoa":
            # Whole blocks: state of nothing, and slices of the smallest step.
            lead_in = bytes(room) * round(max(0.0, wanted - self.bridge.lead) / block_seconds)
        else:
            lead_in = SILENCE[bits] * int(max(0.0, wanted - self.bridge.lead) * bytes_a_second / len(SILENCE[bits]))
        resampler = Resampler(rate)
        dither = random.Random(1)
        gain = self.bridge.gain
        ready = collections.deque() # whole blocks of sound waiting for the Newton to have room
        pending = bytearray()       # encoded sound not yet a whole block
        playing = False             # sound sent that has not been ended by START_NOW
        text_sent = None
        noted = time.monotonic()
        level = TARGET_SECONDS      # sound held here beyond what fills the Newton, smoothed
        lasting = 0.0               # the bend that has proved needed
        steered = None
        began = 0.0                 # when the stream now playing started
        send = self.sock.sendall
        send(block(IDLE, size, newton_text(self.bridge.name), 0, last))
        last_sent = time.monotonic()
        while True:
            with self.cond:
                while True:
                    if self.closed:
                        raise OSError("it closed the connection")
                    out = self.sent_blocks - self.acked
                    free = len(ready) if most_out is None else max(0, most_out - out)
                    if self.waiting or self.flush_asked or self.text != text_sent or (ready and free):
                        break
                    now = time.monotonic()
                    if playing and not ready and now - self.last_sound >= STALL_SECONDS:
                        break
                    if now - last_sent >= IDLE_SECONDS:
                        break
                    self.cond.wait(0.1)
                flush, self.flush_asked = self.flush_asked, False
                text = self.text
                chunks = list(self.waiting)
                self.waiting.clear()
                held = self.waiting_samples
                self.waiting_samples = 0
                stalled = (playing and not chunks and not ready
                           and time.monotonic() - self.last_sound >= STALL_SECONDS)

            if flush:
                # The Newton still answers for every block it was sent.
                ready.clear()
                pending.clear()
                resampler.reset()
                playing = False
                steered = None
                level = TARGET_SECONDS
                send(block(FLUSH, size, b"", 0, last))
                last_sent = time.monotonic()
                continue
            if text != text_sent:
                text_sent = text
                send(block(TEXT, size, newton_text(text[0]) + newton_text(text[1]), 0, last))
                last_sent = time.monotonic()
            if self.bridge.verbose and time.monotonic() - noted >= 5.0 and (chunks or playing):
                noted = time.monotonic()
                log(self.peer, "blocks %d, %d with the Newton, %.2f s to spare, rate bent %+.2f%% (%+.2f%% lasting), dropped %d times"
                    % (self.sent_blocks, out, level, (resampler.step / resampler.base - 1) * 100,
                       lasting * 100, self.dropped))
            if chunks:
                # How much sound is held here, less what the Newton has room for: under
                # nought and its store is running down. Aim to hold a little, by making
                # less or more of the same sound: first by what is held now, and for good
                # by how long it has been so. That keeps a Newton whose clock is not the
                # sender's supplied for as long as the music lasts.
                now = time.monotonic()
                here = held / SOURCE_RATE + len(pending) / bytes_a_second + len(ready) * block_seconds
                if ima:
                    here += len(ima.held) / rate
                lacking = 0 if most_out is None else max(0, most_out - out) * block_seconds
                level += (here - lacking - level) * 0.2
                error = level - TARGET_SECONDS
                if not playing:
                    pending += lead_in
                    began = now
                if now - began < SETTLE_SECONDS:
                    # The opening comes in a rush and says nothing of the Newton's clock.
                    level = TARGET_SECONDS
                    steered = None
                    resampler.bend(lasting)
                else:
                    if steered:
                        lasting += BEND_LATER * error * min(1.0, now - steered)
                        lasting = max(-MOST_BEND, min(MOST_BEND, lasting))
                    steered = now
                    resampler.bend(max(-MOST_BEND, min(MOST_BEND, BEND_NOW * error + lasting)))
                for chunk in chunks:
                    made = resampler.feed(chunk)
                    pending += ima.feed(made, gain) if ima else encode(made, bits, gain, dither)
                while len(pending) >= room:
                    ready.append(block(AUDIO, size, pending[:room], 0, last))
                    del pending[:room]
                playing = True
                if len(ready) * block_seconds > MOST_SECONDS:
                    while len(ready) * block_seconds > TARGET_SECONDS:
                        ready.popleft()
                    self.dropped += 1
                    log(self.peer, "is not keeping up: dropped some sound")
            elif stalled:
                # The source has stopped: what is left goes with word to play it all out.
                if ima:
                    pending += ima.finish()
                    ima = coder()
                send(block(AUDIO, size, pending, START_NOW, last))
                if pending:
                    self.sent_blocks += 1
                pending.clear()
                resampler.reset()
                playing = False
                steered = None
                level = TARGET_SECONDS
                last_sent = time.monotonic()
            elif not ready and time.monotonic() - last_sent >= IDLE_SECONDS:
                send(block(IDLE, size, newton_text(self.bridge.name), 0, last))
                last_sent = time.monotonic()
            # As many blocks as the Newton has room for.
            while ready:
                with self.cond:
                    if most_out is not None and self.sent_blocks - self.acked >= most_out:
                        break
                send(ready.popleft())
                self.sent_blocks += 1
                last_sent = time.monotonic()


class Bridge:
    def __init__(self, name, gain, verbose=False):
        self.lead = 0.0     # seconds before it is due that the source hands sound over
        self.name = name
        self.gain = gain
        self.verbose = verbose
        self.clients = []
        self.connections = 0    # Newtons that have connected, ever
        self.lock = threading.Lock()
        self.text = None

    def listen(self, host, port):
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind((host, port))
        server.listen(4)
        log("Waiting for a Newton on %s port %d" % (host, port))
        threading.Thread(target=self.accept, args=(server,), daemon=True).start()

    def accept(self, server):
        while True:
            sock, address = server.accept()
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            # A small buffer: sound that waits here plays late, and cannot be taken back.
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 8192)
            client = Client(self, sock, "%s:%d" % address)
            with self.lock:
                self.clients.append(client)
                self.connections += 1
            if self.text:
                client.say(self.text)
            client.start()

    def forget(self, client):
        with self.lock:
            if client in self.clients:
                self.clients.remove(client)

    def each(self):
        with self.lock:
            return list(self.clients)

    def sound(self, stereo):
        """16-bit little-endian stereo at 44100 Hz, as bytes: a whole number of frames."""
        clients = self.each()
        if not clients:
            return
        samples = array("h")
        samples.frombytes(stereo)
        if sys.byteorder == "big":
            samples.byteswap()
        mono = [(left + right) * 0.5 for left, right in zip(samples[0::2], samples[1::2])]
        for client in clients:
            client.sound(mono)

    def flush(self):
        for client in self.each():
            client.flush()

    def say(self, title, artist):
        text = (title or "", artist or "")
        if text == self.text:
            return
        self.text = text
        for client in self.each():
            client.say(text)


def pump(bridge, stream):
    """Reads sound from a pipe as it comes and hands on whole frames."""
    fd = stream.fileno()
    left = b""
    while True:
        select.select([fd], [], [])
        data = os.read(fd, 16384)
        if not data:
            return
        data = left + data
        whole = len(data) - len(data) % 4
        left = data[whole:]
        if whole:
            bridge.sound(data[:whole])


def tone(bridge, hertz, seconds, flush_at=None):
    """A test tone at the speed of real sound. flush_at: seconds in, tell the Newtons to
    drop what they hold, as a sender that pauses or skips does, and carry on."""
    frames_at_once = 441
    start = time.monotonic()
    done = 0
    step = 2 * math.pi * hertz / SOURCE_RATE
    total = int(seconds * SOURCE_RATE) if seconds else None
    while total is None or done < total:
        values = [int(12000 * math.sin(step * (done + i))) for i in range(frames_at_once)]
        bridge.sound(struct.pack("<%dh" % (2 * frames_at_once), *[v for v in values for _ in (0, 1)]))
        done += frames_at_once
        if flush_at is not None and done >= flush_at * SOURCE_RATE:
            flush_at = None
            log("Test: flush")
            bridge.flush()
        wait = start + done / SOURCE_RATE - time.monotonic()
        if wait > 0:
            time.sleep(wait)


# ---- shairport-sync: the AirPlay receiver

SHAIRPORT_CONF = """\
general = {
    name = "%(name)s";
    port = %(port)d;
    output_backend = "stdout";
    ignore_volume_control = "no";
    // The Newton plays about this long after the bridge is given the sound, so ask for it
    // that much before it is due.
    audio_backend_buffer_desired_length_in_seconds = %(lead).2f;
};
stdout = {
    output_rate = 44100;
    output_format = "S16_LE";
    output_channels = 2;
};
metadata = {
    enabled = "yes";
    include_cover_art = "no";
    pipe_name = "%(pipe)s";
    pipe_timeout = 5000;
};
sessioncontrol = {
    allow_session_interruption = "yes";
};
"""


def find_shairport(given):
    here = os.path.dirname(os.path.abspath(__file__))
    for path in (given, os.environ.get("SHAIRPORT_SYNC"),
                 os.path.join(here, "build", "shairport-sync"), shutil.which("shairport-sync")):
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None


METADATA_ITEM = re.compile(
    rb"<item><type>([0-9a-f]{8})</type><code>([0-9a-f]{8})</code><length>(\d+)</length>\s*"
    rb"(?:<data encoding=\"base64\">\s*([^<]*)</data>)?\s*</item>", re.S)


def metadata_items(held):
    """What shairport-sync writes to its metadata pipe, taken apart: a list of
    (type, code, value) for each whole item in held, and the bytes left over.
    An item is <item><type>hex</type><code>hex</code><length>n</length> then, if it has
    any, <data encoding="base64">...</data>, then </item>."""
    items = []
    end = 0
    for match in METADATA_ITEM.finditer(held):
        end = match.end()
        kind = bytes.fromhex(match.group(1).decode()).decode("ascii", "replace")
        code = bytes.fromhex(match.group(2).decode()).decode("ascii", "replace")
        try:
            value = base64.b64decode(match.group(4)) if match.group(4) else b""
        except ValueError:
            value = b""
        items.append((kind, code, value))
    return items, held[end:]


class NowPlaying:
    """Follows the metadata and tells the bridge what it means."""

    def __init__(self, bridge):
        self.bridge = bridge
        self.title = self.artist = ""

    def take(self, kind, code, value):
        bridge = self.bridge
        if bridge.verbose and code not in ("prgr", "phbt", "phb0", "pffr", "PICT"):
            log("AirPlay says", kind, code, repr(value[:60]))
        if kind == "core" and code == "minm":
            self.title = value.decode("utf-8", "replace")
        elif kind == "core" and code == "asar":
            self.artist = value.decode("utf-8", "replace")
        elif kind == "ssnc" and code == "mden":
            # The end of what the sender says about a track.
            bridge.say(self.title, self.artist)
        elif kind == "ssnc" and code == "pfls":
            # The sender paused, stopped or skipped: what the Newton holds is stale.
            bridge.flush()
        elif kind == "ssnc" and code == "pbeg":
            log("AirPlay: a sender has started playing")
        elif kind == "ssnc" and code == "pend":
            log("AirPlay: the sender has stopped")
            self.title = self.artist = ""
            bridge.say("", "")


def read_metadata(bridge, pipe):
    now = NowPlaying(bridge)
    while True:
        try:
            fd = os.open(pipe, os.O_RDONLY)
        except OSError:
            return
        held = b""
        while True:
            data = os.read(fd, 65536)
            if not data:
                break
            items, held = metadata_items(held + data)
            for item in items:
                now.take(*item)
            if len(held) > 1 << 20:
                held = b""
        os.close(fd)


def run_shairport(bridge, args):
    path = find_shairport(args.shairport)
    if not path:
        sys.exit("shairport-sync was not found. Build it with bridge/build-shairport.sh, "
                 "or name it with --shairport or SHAIRPORT_SYNC.")
    folder = tempfile.mkdtemp(prefix="messageplay-")
    pipe = os.path.join(folder, "metadata")
    os.mkfifo(pipe)
    conf = os.path.join(folder, "shairport-sync.conf")
    with open(conf, "w") as out:
        out.write(SHAIRPORT_CONF % {"name": args.name.replace('"', "'"), "port": args.airplay_port,
                                    "pipe": pipe, "lead": args.lead})
    bridge.lead = args.lead
    threading.Thread(target=read_metadata, args=(bridge, pipe), daemon=True).start()
    child = subprocess.Popen([path, "-c", conf], stdout=subprocess.PIPE)
    log('AirPlay receiver "%s" started (%s, port %d)' % (args.name, path, args.airplay_port))

    def stop(*_):
        child.terminate()
        shutil.rmtree(folder, ignore_errors=True)
        sys.exit(0)
    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    try:
        pump(bridge, child.stdout)
    finally:
        child.terminate()
        shutil.rmtree(folder, ignore_errors=True)
    sys.exit("shairport-sync has stopped (exit %s)." % child.wait())


def main():
    parser = argparse.ArgumentParser(description="Sound for a Newton running MessagePlay.")
    parser.add_argument("--name", default="Newton", help="the name in the AirPlay list (default: Newton)")
    parser.add_argument("--host", default="0.0.0.0", help="the address Newtons connect to (default: every one)")
    parser.add_argument("--port", type=int, default=5460, help="the port Newtons connect to (default: 5460)")
    parser.add_argument("--airplay-port", type=int, default=5055,
                        help="the port the AirPlay receiver uses (default: 5055; macOS keeps 5000 for itself)")
    parser.add_argument("--gain", type=float, default=0.0, help="make the sound louder, in decibels (clips)")
    parser.add_argument("--lead", type=float, default=SOURCE_LEAD,
                        help="seconds before it is due that the AirPlay receiver hands sound over, "
                             "to make up for the Newton's delay (default: %(default)s)")
    parser.add_argument("--verbose", action="store_true", help="say every few seconds how each Newton is doing")
    parser.add_argument("--shairport", help="the shairport-sync program to run")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--stdin", action="store_true",
                        help="take the sound from standard input: 16-bit little-endian stereo at 44100 Hz")
    source.add_argument("--tone", type=float, metavar="HERTZ",
                        help="play a test tone instead, to each Newton that connects")
    parser.add_argument("--seconds", type=float, help="with --tone: stop the tone after this long")
    parser.add_argument("--after", type=float, default=1.0, metavar="SECONDS",
                        help="with --tone: how long after a Newton connects the tone starts (default: 1)")
    parser.add_argument("--flush-at", type=float, metavar="SECONDS",
                        help="with --tone: this long in, have the Newton drop what it holds, as a pause does")
    args = parser.parse_args()

    bridge = Bridge(args.name, 10 ** (args.gain / 20.0), args.verbose)
    bridge.listen(args.host, args.port)
    if args.tone:
        heard = 0
        while True:
            # Once for each Newton that connects, a little after it does.
            while bridge.connections == heard:
                time.sleep(0.2)
            heard = bridge.connections
            time.sleep(args.after)
            tone(bridge, args.tone, args.seconds, args.flush_at)
    elif args.stdin:
        pump(bridge, sys.stdin.buffer)
    else:
        run_shairport(bridge, args)


if __name__ == "__main__":
    main()
