#!/usr/bin/env python3
"""Tests for the bridge: python3 bridge/test_bridge.py"""

import math
import os
import random
import socket
import struct
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import messageplay_bridge as mp

mp.log = lambda *words: None     # the tests' Newtons come and go


def sine(hertz, seconds, amplitude=10000.0, rate=mp.SOURCE_RATE):
    return [amplitude * math.sin(2 * math.pi * hertz * i / rate) for i in range(int(seconds * rate))]


def stereo_bytes(mono):
    return struct.pack("<%dh" % (2 * len(mono)), *[int(v) for v in mono for _ in (0, 1)])


def crossings(samples):
    """Upward zero crossings, each placed between its two samples."""
    out = []
    for i in range(1, len(samples)):
        if samples[i - 1] < 0 <= samples[i]:
            out.append(i - 1 - samples[i - 1] / (samples[i] - samples[i - 1]))
    return out


class Blocks(unittest.TestCase):
    def test_a_block_is_always_its_full_size(self):
        for payload in (b"", b"abc", bytes(5000)):
            self.assertEqual(len(mp.block(mp.AUDIO, 2048, payload)), 2048)

    def test_header(self):
        made = mp.block(mp.AUDIO, 2048, b"\x01\x02\x03", mp.START_NOW)
        self.assertEqual(made[:8], b"M\x01\x00\x03\x01\x00\x00\x00")
        self.assertEqual(made[8:11], b"\x01\x02\x03")
        self.assertEqual(made[11:], bytes(2048 - 11))

    def test_text_is_mac_roman_and_ends_with_zero(self):
        self.assertEqual(mp.newton_text("Caf\u00e9"), b"Caf\x8e\0")
        self.assertEqual(mp.newton_text("\u65e5\u672c"), b"??\0")
        self.assertEqual(mp.newton_text("a\0b"), b"a b\0")


class Resampling(unittest.TestCase):
    def test_a_tone_keeps_its_pitch_and_strength(self):
        for rate in (22026.43172, 11013.21586):
            made = []
            resampler = mp.Resampler(rate)
            source = sine(441, 1.0)
            for start in range(0, len(source), 441):       # as it comes: in pieces
                made += resampler.feed(source[start:start + 441])
            self.assertAlmostEqual(len(made) / rate, 1.0, delta=0.01)
            middle = made[1000:-1000]
            where = crossings(middle)
            period = (where[-1] - where[0]) / (len(where) - 1)
            self.assertAlmostEqual(period, rate / 441, delta=0.01)
            self.assertAlmostEqual(max(middle), 10000, delta=150)

    def test_what_a_newton_cannot_play_is_filtered_out(self):
        # 9 kHz is above half of 11 kHz: it must not come back as a lower tone.
        resampler = mp.Resampler(11013.21586)
        made = resampler.feed(sine(9000, 0.5))
        self.assertLess(max(abs(v) for v in made[200:-200]), 600)

    def test_bending_makes_more_or_less_of_the_same_sound(self):
        counts = []
        for bend in (-0.02, 0.0, 0.02):
            resampler = mp.Resampler(22050.0)
            resampler.bend(bend)
            counts.append(len(resampler.feed(sine(441, 1.0))))
        self.assertAlmostEqual(counts[0] / counts[1], 1 / 0.98, delta=0.002)
        self.assertAlmostEqual(counts[2] / counts[1], 1 / 1.02, delta=0.002)


class Encoding(unittest.TestCase):
    def test_sixteen_bits_high_byte_first_and_clipped(self):
        self.assertEqual(mp.encode([0, 1, -1, 258, 40000, -40000], 16, 1.0, None),
                         b"\x00\x00\x00\x01\xff\xff\x01\x02\x7f\xff\x80\x00")

    def test_eight_bits_unsigned_with_silence_at_128(self):
        dither = random.Random(1)
        self.assertEqual(mp.encode([0.0] * 4, 8, 1.0, dither), bytes([128] * 4))
        loud = mp.encode([32767.0, -32768.0], 8, 1.0, dither)
        self.assertGreaterEqual(loud[0], 254)
        self.assertLessEqual(loud[1], 1)
        mid = mp.encode([8192.0] * 200, 8, 1.0, dither)
        self.assertAlmostEqual(sum(mid) / len(mid), 160, delta=0.5)

    def test_mu_law(self):
        # G.711: silence is 255, the loudest are 128 and 0, and quiet sound keeps its detail.
        self.assertEqual(mp.encode([0, 32767, -32768, 99999, -99999], "mu", 1.0, None),
                         b"\xff\x80\x00\x80\x00")
        self.assertEqual(mp.encode([8, -8, 1000, -1000], "mu", 1.0, None), b"\xfe\x7e\xce\x4e")
        quiet = mp.encode(range(-100, 101, 8), "mu", 1.0, None)
        self.assertEqual(len(set(quiet)), len(quiet))      # 8-bit would say 3 things here

    def ima_decode(self, data):
        """As the Newton's TIMACodec does: the first packet's header is believed, the
        rest are passed over, and the decoder runs on from where it stood."""
        out = []
        head = data[0] << 8 | data[1]
        at = (head & 0xFF80) - (65536 if head & 0x8000 else 0)
        index = head & 0x7F
        for start in range(0, len(data), 34):
            for byte in data[start + 2:start + 34]:
                for nibble in (byte & 15, byte >> 4):
                    step = mp.IMA_STEPS[index]
                    moved = step >> 3
                    if nibble & 4: moved += step
                    if nibble & 2: moved += step >> 1
                    if nibble & 1: moved += step >> 2
                    at = max(-32768, min(32767, at - moved if nibble & 8 else at + moved))
                    index = max(0, min(88, index + mp.IMA_TURNS[nibble & 7]))
                    out.append(at)
        return out

    def test_adpcm_comes_back_as_it_went(self):
        source = sine(441, 0.5, 12000.0, 21600)
        encoder = mp.ImaEncoder()
        data = b"".join(encoder.feed(source[i:i + 500], 1.0) for i in range(0, len(source), 500))
        data += encoder.finish()
        self.assertEqual(len(data) % 34, 0)
        self.assertEqual(len(data) // 34, -(-len(source) // 64))
        back = self.ima_decode(data)
        noise = sum((a - b) ** 2 for a, b in zip(source[300:], back[300:]))
        power = sum(a * a for a in source[300:])
        self.assertGreater(10 * math.log10(power / noise), 35)      # decibels

    def test_adpcm_silence_is_zeros(self):
        self.assertEqual(mp.ImaEncoder().feed([0.0] * 128, 1.0), bytes(68))

    QOA_SCALES = (1, 7, 21, 45, 84, 138, 211, 304, 421, 562, 731, 928, 1157, 1419, 1715, 2048)

    def qoa_decode(self, block):
        """A block as qoaformat.org's decoder has it."""
        values = struct.unpack(">8h", block[:16])
        history, weights = list(values[:4]), list(values[4:])
        out = []
        for start in range(16, len(block), 8):
            word = int.from_bytes(block[start:start + 8], "big")
            scale = self.QOA_SCALES[word >> 60]
            sizes = ((3 * scale + 2) >> 2, (5 * scale + 1) >> 1, (9 * scale + 1) >> 1, 7 * scale)
            for i in range(20):
                q = word >> (57 - 3 * i) & 7
                step = -sizes[q >> 1] if q & 1 else sizes[q >> 1]
                made = max(-32768, min(32767, (sum(h * w for h, w in zip(history, weights)) >> 13) + step))
                weights = [w + (-(step >> 4) if h < 0 else step >> 4) for h, w in zip(history, weights)]
                history = history[1:] + [made]
                out.append(made)
        return out

    def newton_qoa(self, block):
        """The same block through the Newton's decoder (newton/native/qoa.c), built for
        this computer."""
        import ctypes, subprocess, tempfile
        source = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "newton", "native", "qoa.c")
        built = os.path.join(tempfile.mkdtemp(prefix="messageplay-test-"), "qoa_decode.so")
        subprocess.run(["cc", "-O2", "-DHOST_TEST", "-shared", "-fPIC", "-o", built, source], check=True)
        slices = (len(block) - 16) // 8
        out = ctypes.create_string_buffer(slices * 40)
        ctypes.CDLL(built).qoa_decode_host(block, slices, (ctypes.c_int * 16)(*self.QOA_SCALES), out)
        return list(struct.unpack(">%dh" % (slices * 20), out.raw))

    def test_qoa_comes_back_as_it_went_and_the_newtons_decoder_agrees(self):
        source = sine(441, 0.6, 12000.0, 21600)
        source = [a + b for a, b in zip(source, sine(3000, 0.6, 4000.0, 21600))]
        encoder = mp.QoaEncoder(50)                 # blocks of 1000 samples
        data = b"".join(encoder.feed(source[i:i + 700], 1.0) for i in range(0, len(source), 700))
        self.assertEqual(len(data), 12 * (16 + 50 * 8))
        last = encoder.finish()
        self.assertEqual(len(last), 16 + 48 * 8)    # 960 samples were left
        blocks = [data[i:i + 416] for i in range(0, len(data), 416)] + [last]
        back = []
        for block in blocks:
            back += self.qoa_decode(block)
        self.assertEqual(len(back), len(source))
        noise = sum((a - b) ** 2 for a, b in zip(source[300:], back[300:]))
        power = sum(a * a for a in source[300:])
        self.assertGreater(10 * math.log10(power / noise), 30)      # decibels
        newton = []
        for block in blocks:
            newton += self.newton_qoa(block)
        self.assertEqual(newton, back)

    def test_qoa_loud_noise_does_not_run_wild(self):
        noise = random.Random(7)
        source = [noise.uniform(-32768, 32767) for _ in range(4000)]
        block = mp.QoaEncoder(200).feed(source, 1.0)
        self.assertEqual(self.newton_qoa(block), self.qoa_decode(block))

    def test_gain(self):
        self.assertEqual(mp.encode([1000], 16, 2.0, None), struct.pack(">h", 2000))


class Metadata(unittest.TestCase):
    def item(self, kind, code, value=None):
        import base64
        out = b"<item><type>%s</type><code>%s</code><length>%d</length>" % (
            kind.encode().hex().encode(), code.encode().hex().encode(), len(value or b""))
        if value:
            out += b"\n<data encoding=\"base64\">\n" + base64.b64encode(value) + b"</data>"
        return out + b"</item>\n"

    def test_items_are_taken_apart_and_a_cut_one_is_kept(self):
        stream = self.item("core", "minm", b"Song") + self.item("ssnc", "mden")
        items, rest = mp.metadata_items(stream + b"<item><type>636f")
        self.assertEqual(items, [("core", "minm", b"Song"), ("ssnc", "mden", b"")])
        self.assertEqual(rest.strip(), b"<item><type>636f")

    def test_what_is_playing_reaches_the_bridge(self):
        said = []

        class Bridge:
            verbose = False
            def say(self, title, artist): said.append((title, artist))
            def flush(self): said.append("flush")

        now = mp.NowPlaying(Bridge())
        stream = (self.item("ssnc", "mdst") + self.item("core", "asar", "Bj\u00f6rk".encode())
                  + self.item("core", "minm", b"Song") + self.item("ssnc", "mden") + self.item("ssnc", "pfls"))
        for item in mp.metadata_items(stream)[0]:
            now.take(*item)
        self.assertEqual(said, [("Song", "Bj\u00f6rk"), "flush"])


class ANewton:
    """Stands in for the app: says hello, reads blocks, and says when it has played some."""

    def __init__(self, hello=b"MPLAY 1 22050 16 1024 6 1\n", lead=0.0):
        self.bridge = mp.Bridge("Test Newton", 1.0)
        self.bridge.lead = lead
        ours, theirs = socket.socketpair()
        self.sock = ours
        self.sock.settimeout(5.0)
        self.client = mp.Client(self.bridge, theirs, "test")
        self.bridge.clients.append(self.client)
        self.client.start()
        self.sock.sendall(hello)
        words = hello.split()
        self.size = int(words[4]) if len(words) > 4 else 0

    def read(self):
        data = b""
        while len(data) < self.size:
            more = self.sock.recv(self.size - len(data))
            if not more:
                raise EOFError
            data += more
        magic, kind, count, flags = struct.unpack(">cBHB", data[:5])
        assert magic == b"M"
        return kind, data[8:8 + count], flags

    def read_until(self, wanted, limit=5.0):
        """Blocks up to and with the first of kind wanted."""
        seen = []
        end = time.monotonic() + limit
        while time.monotonic() < end:
            seen.append(self.read())
            if seen[-1][0] == wanted:
                return seen
        raise AssertionError("no block of kind %d" % wanted)

    def nothing_comes(self, seconds=0.4):
        self.sock.settimeout(seconds)
        try:
            self.sock.recv(1, socket.MSG_PEEK)
        except (socket.timeout, TimeoutError):
            return True
        finally:
            self.sock.settimeout(5.0)
        return False

    def play(self, seconds, hertz=441):
        self.bridge.sound(stereo_bytes(sine(hertz, seconds)))

    def close(self):
        self.sock.close()


class Serving(unittest.TestCase):
    def setUp(self):
        self.newton = None

    def tearDown(self):
        if self.newton:
            self.newton.close()

    def test_the_first_block_names_the_receiver(self):
        self.newton = ANewton()
        kind, payload, flags = self.newton.read()
        self.assertEqual((kind, payload), (mp.IDLE, b"Test Newton\0"))

    def test_a_bad_hello_is_shown_the_door(self):
        self.newton = ANewton(hello=b"GET / HTTP/1.0\n")
        self.assertEqual(self.newton.sock.recv(10), b"")

    def test_no_more_blocks_than_the_newton_holds_less_one(self):
        self.newton = n = ANewton()
        n.read()                                    # the name
        n.play(3.0)
        for _ in range(5):
            self.assertEqual(n.read()[0], mp.AUDIO)
        self.assertTrue(n.nothing_comes())          # five are out: it waits to hear
        n.sock.sendall(b"kk")                       # two played
        self.assertEqual(n.read()[0], mp.AUDIO)
        self.assertEqual(n.read()[0], mp.AUDIO)
        self.assertTrue(n.nothing_comes())

    def test_a_source_that_runs_to_the_clock_gets_silence_in_front(self):
        self.newton = n = ANewton()
        n.read()
        n.play(0.5)
        kind, payload, flags = n.read()
        self.assertEqual(kind, mp.AUDIO)
        self.assertEqual(payload, bytes(len(payload)))

    def test_one_that_runs_ahead_does_not(self):
        self.newton = n = ANewton(lead=2.0)
        n.read()
        n.play(0.5)
        kind, payload, flags = n.read()
        self.assertEqual(kind, mp.AUDIO)
        self.assertGreater(max(payload[100:]), 0)

    def test_when_the_source_stops_the_rest_goes_with_word_to_play_it_out(self):
        self.newton = n = ANewton(hello=b"MPLAY 1 22050 16 1024 6 0\n")   # takes all it is sent
        n.read()
        n.play(0.5)
        seen = []
        while not seen or not seen[-1][2] & mp.START_NOW:
            seen.append(n.read())
        self.assertTrue(all(kind == mp.AUDIO for kind, payload, flags in seen))
        self.assertLess(len(seen[-1][1]), 1016)     # the last one is not full
        total = sum(len(payload) for kind, payload, flags in seen) / 2 / 22050
        self.assertAlmostEqual(total, 0.5 + 4 * 1016 / 44100 + mp.TARGET_SECONDS, delta=0.02)

    def test_a_flush_drops_what_is_waiting(self):
        self.newton = n = ANewton()
        n.read()
        n.play(3.0)
        for _ in range(5):
            n.read()
        self.bridge_flush(n)
        self.assertEqual(n.read()[0], mp.FLUSH)
        n.sock.sendall(b"kkkkk")                    # the Newton answers for the five it dropped
        self.assertTrue(n.nothing_comes())          # and nothing of the old sound follows
        n.play(0.3)
        self.assertEqual(n.read()[0], mp.AUDIO)

    def bridge_flush(self, n):
        n.bridge.flush()

    def test_what_is_playing_is_passed_on(self):
        self.newton = n = ANewton()
        n.read()
        n.bridge.say("Song", "Bj\u00f6rk")
        seen = n.read_until(mp.TEXT)
        self.assertEqual(seen[-1][1], b"Song\0Bj\x9ark\0")

    def test_mu_law_newtons_get_mu_law(self):
        self.newton = n = ANewton(hello=b"MPLAY 1 10800 mu 512 6 0\n")
        n.read()
        n.play(0.5)
        kind, payload, flags = n.read()             # the silence in front
        self.assertEqual((kind, payload), (mp.AUDIO, b"\xff" * 504))

    def test_adpcm_newtons_get_the_header_last(self):
        hello = b"MPLAY 1 21600 ima %d 6 0\n" % (8 + 34 * 16)
        self.newton = n = ANewton(hello=hello, lead=2.0)
        first = b""
        while len(first) < n.size:
            first += n.sock.recv(n.size - len(first))
        self.assertEqual(first[-8:-3], b"M\x04\x00\x0c\x00")       # the name, 12 bytes
        self.assertEqual(first[:12], b"Test Newton\0")
        n.play(0.5)
        sound = b""
        while len(sound) < n.size:
            sound += n.sock.recv(n.size - len(sound))
        self.assertEqual(sound[-8:-3], b"M\x01\x02\x20\x00")       # sound, 544 bytes
        self.assertGreater(len(set(sound[:544])), 8)

    def test_adpcm_blocks_must_hold_whole_packets(self):
        self.newton = ANewton(hello=b"MPLAY 1 21600 ima 2176 6 0\n")
        self.assertEqual(self.newton.sock.recv(10), b"")

    def test_qoa_newtons_get_whole_blocks(self):
        size = 8 + 16 + 8 * 50
        self.newton = n = ANewton(hello=b"MPLAY 1 21600 qoa %d 6 0\n" % size)
        n.read()
        n.play(0.5)
        seen = []
        while not seen or not seen[-1][2] & mp.START_NOW:
            seen.append(n.read())
        self.assertEqual(seen[0][1], bytes(416))    # the silence in front
        for kind, payload, flags in seen:
            self.assertEqual(kind, mp.AUDIO)
            self.assertEqual((len(payload) - 16) % 8, 0)
        loud = [payload for kind, payload, flags in seen if payload != bytes(len(payload))]
        self.assertGreater(len(loud), 8)

    def test_qoa_blocks_must_hold_whole_slices(self):
        self.newton = ANewton(hello=b"MPLAY 1 21600 qoa 1660 6 0\n")
        self.assertEqual(self.newton.sock.recv(10), b"")

    def test_eight_bit_newtons_get_bytes(self):
        self.newton = n = ANewton(hello=b"MPLAY 1 11025 8 512 6 0\n", lead=2.0)
        n.read()
        n.play(0.5)
        kind, payload, flags = n.read()
        self.assertEqual(kind, mp.AUDIO)
        self.assertEqual(len(payload), 504)
        self.assertAlmostEqual(sum(payload) / len(payload), 128, delta=12)
        self.assertGreater(max(payload), 150)


if __name__ == "__main__":
    unittest.main()
