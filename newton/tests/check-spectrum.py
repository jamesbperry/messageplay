#!/usr/bin/env python3
"""Checks the app's spectrum in a screenshot of the headless Newton, in portrait.

    check-spectrum.py SHOT.png tone HERTZ     the bar for HERTZ stands tall, far ones not at all
    check-spectrum.py SHOT.png blank          no bar at all

Knows where the app puts the bars (spectrumView in app.ns, VisualLayout in logic.ns) and
reads the bands from logic.ns. Prints what it found, and exits 0 only if it is as asked.
Needs NEWTON_DEV, for the shared tools' PNG reader.
"""
import os
import re
import sys

sys.path.insert(0, os.path.join(os.environ["NEWTON_DEV"], "tools"))
import newton_png

HERE = os.path.dirname(os.path.abspath(__file__))
# The view: 12 in from each side of a screen 320 wide, from 148 down to 44 above the
# bottom of the app's 434. Then as VisualLayout(296, 242) has it.
LEFT, TOP, BOTTOM = 12, 148, 390
FIRST, PITCH, BAR = 9, 14, 12
RATE = 22050            # what the app asks the bridge for in Einstein, format 0 and 1
POINTS = 512


def main():
    width, height_, rows = newton_png.read(sys.argv[1])
    if (width, height_) != (320, 480):
        sys.exit("the screen is %d x %d, not upright" % (width, height_))
    with open(os.path.join(HERE, "..", "src", "logic.ns")) as f:
        edges = [int(v) for v in re.search(r"bandEdges: \[([^\]]*)\]", f.read()).group(1).split(",")]
    bands = len(edges) - 1

    def height(band):
        """Dark points down the middle of a band's bar."""
        x = LEFT + FIRST + band * PITCH + BAR // 2
        return sum(1 for y in range(TOP, BOTTOM) if rows[y][x] < 128)

    heights = [height(b) for b in range(bands)]
    if sys.argv[2] == "blank":
        if any(heights):
            sys.exit("bars are still up: %s" % heights)
        print("no bars")
        return
    hertz = float(sys.argv[3])
    rate = float(sys.argv[4]) if len(sys.argv) > 4 else RATE
    bin_ = hertz * POINTS / rate
    band = max(b for b in range(bands) if edges[b] <= bin_)
    far = [b for b in range(bands) if abs(b - band) > 3 and heights[b]]
    if heights[band] < 80:
        sys.exit("the bar for %g Hz (band %d) is %d points tall: %s" % (hertz, band, heights[band], heights))
    if far:
        sys.exit("bars far from %g Hz (band %d): %s" % (hertz, band, heights))
    print("a bar %d points tall for %g Hz, and none far from it" % (heights[band], hertz))


main()
