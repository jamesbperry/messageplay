#!/usr/bin/env python3
"""Checks a stretch of what the headless Newton played for an unbroken test tone.

    check-tone.py SOUND.raw FROM_FRAME SECONDS HERTZ

SOUND.raw is what Einstein's file sound manager wrote: 16-bit signed big-endian mono at
22050 Hz. Looks at the frames from FROM_FRAME on and passes if they hold a tone of HERTZ
(within 1.5%) lasting SECONDS (within half a second), with no silence and no jump in it.
Prints what it found, and exits 0 only if that is so.
"""
import struct
import sys

RATE = 22050


def main():
    path, start, seconds, hertz = sys.argv[1], int(sys.argv[2]), float(sys.argv[3]), float(sys.argv[4])
    with open(path, "rb") as f:
        f.seek(start * 2)
        data = f.read()
    samples = struct.unpack(">%dh" % (len(data) // 2), data[:len(data) // 2 * 2])
    # Smoothed over a few frames, so that the noise of 8-bit sound makes no crossings.
    width = 9
    total = sum(samples[:width])
    smooth = []
    for i in range(width, len(samples)):
        smooth.append(total / width)
        total += samples[i] - samples[i - width]
    loud = max((abs(v) for v in smooth), default=0)
    if loud < 2000:
        print("FAIL: no tone, loudest %d" % loud)
        return 1
    # The tone is where the sound is loud; a silence inside it shows as a gap.
    level = loud * 0.25
    first = next(i for i, v in enumerate(smooth) if abs(v) > level)
    last = len(smooth) - next(i for i, v in enumerate(reversed(smooth)) if abs(v) > level)
    tone = smooth[first:last]
    crossings = []
    armed = False
    for i in range(1, len(tone)):
        if tone[i] < -level:
            armed = True
        if armed and tone[i - 1] < 0 <= tone[i]:
            crossings.append(i - 1 - tone[i - 1] / (tone[i] - tone[i - 1]))
            armed = False
    periods = [b - a for a, b in zip(crossings, crossings[1:])]
    if not periods:
        print("FAIL: no tone")
        return 1
    middle = sorted(periods)[len(periods) // 2]
    odd = [(round(first + c), round(p, 1)) for c, p in zip(crossings, periods) if abs(p - middle) > 0.04 * middle]
    lasted = (last - first) / RATE
    heard = RATE / middle
    print("tone of %.1f Hz for %.2f s, %d periods, %d of them odd %s"
          % (heard, lasted, len(periods), len(odd), odd[:8] if odd else ""))
    problems = []
    if abs(heard - hertz) > 0.015 * hertz:
        problems.append("pitch is not %.0f Hz" % hertz)
    if abs(lasted - seconds) > 0.5:
        problems.append("it did not last %.1f s" % seconds)
    if odd:
        problems.append("it is broken in %d places" % len(odd))
    if problems:
        print("FAIL: " + "; ".join(problems))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
