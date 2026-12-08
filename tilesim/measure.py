#!/usr/bin/env python3
"""measure - where a stock pad widget drew a picture: compares a tile with the same tile without it.

  measure.py picture TILE.png BLANK.png SOURCE.png   the box the picture's visible part takes in the tile, the scale
                                                     against the source picture and the place of its top-left corner
  measure.py box TILE.png BLANK.png                  only the box of what differs
  measure.py text TILE.png BLANK.png "THE TEXT"      the HMI font, size and baseline start that draw the text into
                                                     the same box (the text must fit its line and have ascenders
                                                     and descenders, like "Hxgp Kyiv 12")

The tiles come from widget_probe.py + apps/weather/tools/tile_review.py set. Needs Pillow (work/venv).
"""
import os
import sys

from PIL import Image, ImageChops, ImageFont

FONT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "work", "fonts")
FONTS = ("BMWTALG.ttf", "BMWTARG.ttf")
SIZES = range(20, 110)

NOISE = 12                              # channel difference below this is compression / blending noise


def changed_box(tile, blank):
    difference = ImageChops.difference(Image.open(tile).convert("RGB"), Image.open(blank).convert("RGB"))
    return difference.convert("L").point(lambda value: 255 if value > NOISE else 0).getbbox()


def visible_box(source):
    return Image.open(source).convert("RGBA").getchannel("A").point(lambda value: 255 if value > NOISE else 0).getbbox()


def fitted_text(box, text):
    """(error, font file, size, baseline start) of the font that draws the text closest to the box."""
    best = None
    for name in FONTS:
        for size in SIZES:
            left, top, right, bottom = ImageFont.truetype(os.path.join(FONT_DIR, name), size).getbbox(text,
                                                                                                    anchor="ls")
            error = abs((right - left) - (box[2] - box[0])) + abs((bottom - top) - (box[3] - box[1]))
            if best is None or error < best[0]:
                best = (error, name, size, (box[0] - left, box[3] - bottom))
    return best


def main(argv):
    if argv[:1] == ["box"] and len(argv) == 3:
        print("box %s" % (changed_box(argv[1], argv[2]),))
    elif argv[:1] == ["text"] and len(argv) == 4:
        box = changed_box(argv[1], argv[2])
        error, name, size, start = fitted_text(box, argv[3])
        print("box %s  font %s size %d  baseline starts at %s  centre x %.1f  (off by %d px)"
              % (box, name, size, start, (box[0] + box[2]) / 2, error))
    elif argv[:1] == ["picture"] and len(argv) == 4:
        drawn, source = changed_box(argv[1], argv[2]), visible_box(argv[3])
        if not drawn:
            sys.exit("the tiles do not differ")
        scale_x = (drawn[2] - drawn[0]) / (source[2] - source[0])
        scale_y = (drawn[3] - drawn[1]) / (source[3] - source[1])
        width, height = Image.open(argv[3]).size
        print("box %s  scale %.3f x %.3f  picture at (%.1f, %.1f) size %.0f x %.0f"
              % (drawn, scale_x, scale_y, drawn[0] - source[0] * scale_x, drawn[1] - source[1] * scale_y,
                 width * scale_x, height * scale_y))
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
