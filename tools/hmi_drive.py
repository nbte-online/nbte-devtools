#!/usr/bin/env python3
"""Drive the headless NBT Evo HMI: send controller keys and take screenshots.

Usage:
  hmi_drive.py shot OUT.png                 screenshot of the HMI (QMP screendump)
  hmi_drive.py keys menu down down press    send controller keys (0.6 s apart)
  hmi_drive.py keys ... --shot OUT.png      send keys, then screenshot
  hmi_drive.py cluster OUT.png | hud OUT.png   real 6WB cluster / HUD frame

Keys: menu back option press up down left right cw ccw (rotate) or a number.
"""
import glob
import os
import socket
import sys
import time

sys.path[:0] = [os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), d)
                for d in ("sdk", "vendor")]           # monorepo: sdk/nbte; exported repo: vendor/nbte

from nbte.emu import frames, qmp, runs                                      # noqa: E402

KEYS = {"menu": 1, "back": 2, "option": 3, "press": 8, "up": 9, "down": 10,
        "left": 11, "right": 12, "cw": 13, "ccw": 14}


def latest(pattern):
    """Newest path that matches the glob pattern; exits when there is none."""
    found = sorted(glob.glob(os.path.expanduser(pattern)), key=os.path.getmtime)
    if not found:
        sys.exit(f"not found: {pattern}")
    return found[-1]


def shot(out, device=None):
    """Screenshot to `out`: the HMI frame, or a display of the 6WB run when `device` names one."""
    if device:
        sock = runs.require(runs.sixwb_run(), "6WB cluster") / "qmp.sock"
        qmp.command(sock, "screendump", filename=os.path.abspath(out), device=device, format="png")
    else:
        try:
            # What the HMI really drew (the ANGLE frame the page server shows); QEMU's own display
            # stays black in some runs.
            frames.save("hmi", out)
        except Exception:
            sock = runs.require(runs.head_unit_run(), "head unit") / "qmp.sock"
            qmp.command(sock, "screendump", filename=os.path.abspath(out), format="png")
    print(out)


def keys(names):
    """Sends controller keys by name or code, 0.6 s apart, to the newest graphics run."""
    path = latest("/tmp/idrive6-omap5-graphics.*/controller.sock")
    s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    for name in names:
        code = KEYS[name] if name in KEYS else int(name)
        s.sendto(bytes((code,)), path)
        time.sleep(0.6)


def main(argv):
    if len(argv) < 2:
        sys.exit(__doc__)
    mode, rest = argv[1], argv[2:]
    if mode == "shot":
        shot(rest[0])
    elif mode in ("cluster", "hud"):
        shot(rest[0], device=mode)
    elif mode == "keys":
        out = None
        if "--shot" in rest:
            i = rest.index("--shot")
            out, rest = rest[i + 1], rest[:i]
        keys(rest)
        if out:
            time.sleep(1.5)
            shot(out)
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv)
