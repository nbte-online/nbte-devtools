#!/usr/bin/env python3
"""Walk the HMI menus of the emulator and report the screens that hurt it.

Emulator-only developer tool. Opens every main-menu tile and each entry in it
(sdk/nbte/emu/menu.py: every step waits for the screen, so the walk ends
where it says), and reads the run logs after each screen: a shader that got a
stand-in (widget not drawn), a failed shader load or an HMI crash is printed
with the menu path where it happened.

    python3 tools/hmi_crawl.py                      # every tile, every entry
    python3 tools/hmi_crawl.py --tile 4             # only the fifth tile
    python3 tools/hmi_crawl.py --tile 4 --sub 6     # and up to 6 entries below each

--sub presses whatever the entries below are, settings included: use it on an
emulator whose settings do not matter.
"""
import argparse
import hashlib
import os
import re
import sys
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "sdk"), os.path.join(HERE, "..", "vendor")]
import hmi_drive
import shader_coverage
from nbte.emu import menu

EVENT = re.compile(rb"outcome=(FRAGMENT_STAND_IN|VERTEX_STAND_IN|GL_INVALID_ENUM)")
CAPTURE_PATH = re.compile(rb"path=(\S+)")
HMI_CRASH = b"(HmiMain3D) terminated"
MAX_TILES = 8
MAX_ENTRIES = 40


def asset_index():
    """Map the sha256 of every theme shader binary to its asset path."""
    index = {}
    for root in shader_coverage.THEME_ROOTS:
        for path in (shader_coverage.DATA / root).rglob("*.shd"):
            index.setdefault(shader_coverage.digest(path), str(path.relative_to(shader_coverage.DATA)))
    return index


class Watch:
    """Reads what the run logs gained since the previous look."""

    def __init__(self, run_dir, assets):
        self.angle = Path(run_dir) / "angle-server.log"
        self.serial = Path(run_dir) / "serial.log"
        self.assets = assets
        self.offsets = {self.angle: self.angle.stat().st_size, self.serial: self.serial.stat().st_size}

    def _new(self, path):
        with open(path, "rb") as log:
            log.seek(self.offsets[path])
            data = log.read()
        self.offsets[path] += len(data)
        return data

    def events(self):
        """Return (list of 'KIND asset', crashed) for the log lines added since the last call."""
        found = []
        for line in self._new(self.angle).splitlines():
            kind = EVENT.search(line)
            if not kind:
                continue
            capture = CAPTURE_PATH.search(line)
            name = "?"
            if capture and os.path.exists(capture.group(1)):
                sha = hashlib.sha256(Path(capture.group(1).decode()).read_bytes()).hexdigest()
                name = self.assets.get(sha, sha[:16])
            found.append("%s %s" % (kind.group(1).decode(), name))
        return found, HMI_CRASH in self._new(self.serial)


def visit(walk, path):
    """Open a menu path from the main menu; False when one of its lists is shorter than the path asks."""
    try:
        walk.open("m", *path)
        return True
    except SystemExit:
        return False


def paths(walk, tiles, sub):
    """Yield every menu path to look at: tile, tile > entry, and with sub also tile > entry > sub-entry."""
    for tile in tiles:
        for entry in range(MAX_ENTRIES):
            if not visit(walk, (tile, entry)):
                break
            yield (tile, entry)
            for below in range(sub):
                if not visit(walk, (tile, entry, below)):
                    break
                yield (tile, entry, below)
        else:
            continue
        if entry == 0:
            return


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--tile", type=int, help="walk only this main-menu tile (0 = first)")
    parser.add_argument("--sub", type=int, default=0, help="entries to open below each entry")
    args = parser.parse_args(argv)

    run_dir = hmi_drive.latest("~/.cache/idrive6/runs/2*/qmp.sock").rsplit("/", 1)[0]
    watch = Watch(run_dir, asset_index())
    tiles = [args.tile] if args.tile is not None else range(MAX_TILES)
    seen, visited = set(), 0
    with menu.Walker() as walk:
        for path in paths(walk, tiles, args.sub):
            visited += 1
            where = "menu > " + " > ".join(str(step) for step in path)
            events, crashed = watch.events()
            for event in events:
                if event not in seen:
                    seen.add(event)
                    print("%s: %s" % (where, event), flush=True)
            if crashed:
                print("%s: HMI CRASHED, stopping" % where, flush=True)
                return 1
        walk.open("m")
    print("opened %d screens, %d distinct shader events, no crash" % (visited, len(seen)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
