#!/usr/bin/env python3
"""List the HMI shader programs of the emulator theme that have no translation yet.

Emulator-only developer tool. A program without a translation gets an invisible
stand-in from the graphics server: the HMI stays up, but that widget is not
drawn (a missing vertex program hides the whole program, a missing fragment
program only its own layer). tools/hmi_crawl.py shows which screens hit one.

    python3 tools/shader_coverage.py            # summary per widget
    python3 tools/shader_coverage.py --list     # every unmapped asset
    python3 tools/shader_coverage.py --vertex   # only vertex programs
"""
import argparse
import collections
import hashlib
import json
import re
import sys
from pathlib import Path

REPO = Path.home() / "nbtevo_emu/bimmulator"
MAPS = REPO / "tools/shaders/native-reconstructions"
PROFILE = REPO / "profiles/f32-x20511i-id6-light.json"
DATA = (Path.home() / ".cache/idrive6/firmware/x20511i-007_030_001-v1/rootfs"
        / "opt/hmi/ID5/data/ro")
THEME_ROOTS = ("bmw/id6l", "common")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def active_maps():
    """Return the fragment and vertex map files named by the emulator profile."""
    text = PROFILE.read_text()
    names = set(re.findall(r"hmi-(?:fragment|vertex)-map-v\d+\.json", text))
    return sorted(MAPS / name for name in names)


def mapped_digests(manifest):
    """Collect the binary digests a map covers, following its base manifest."""
    data = json.loads(manifest.read_text())
    entries = data.get("mappings", []) + data.get("additions", []) + data.get("replacements", [])
    base = data.get("base_manifest")
    if base:
        base_data = json.loads((REPO / base).read_text())
        entries += base_data.get("mappings", [])
    found = set()
    for entry in entries:
        if entry.get("shader_sha256"):
            found.add(entry["shader_sha256"])
        elif (DATA / entry["asset_path"]).exists():
            found.add(digest(DATA / entry["asset_path"]))
    return found


def unmapped():
    """Yield (kind, widget, asset path) once per distinct unmapped binary."""
    covered = set()
    for manifest in active_maps():
        covered |= mapped_digests(manifest)
    seen = set()
    for root in THEME_ROOTS:
        for path in sorted((DATA / root).rglob("*.shd")):
            sha = digest(path)
            if sha in seen or sha in covered:
                continue
            seen.add(sha)
            asset = str(path.relative_to(DATA))
            name = path.name.lower()
            kind = "vertex" if ".vert." in name or "_vertex" in name else "fragment"
            widget = asset.split("/widgetasset/")[-1].split("/")[0]
            yield kind, widget, asset


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--list", action="store_true", help="print every unmapped asset")
    parser.add_argument("--vertex", action="store_true", help="only vertex programs")
    args = parser.parse_args(argv)

    rows = [row for row in unmapped() if not args.vertex or row[0] == "vertex"]
    print("maps: " + ", ".join(path.name for path in active_maps()))
    kinds = collections.Counter(kind for kind, _, _ in rows)
    print(f"unmapped (invisible stand-in): {kinds['vertex']} vertex, {kinds['fragment']} fragment")
    if args.list:
        for kind, _, asset in rows:
            print(f"{kind:8} {asset}")
    else:
        widgets = collections.defaultdict(collections.Counter)
        for kind, widget, _ in rows:
            widgets[widget][kind] += 1
        for widget, count in sorted(widgets.items(), key=lambda item: -sum(item[1].values())):
            print(f"{widget:28} vertex {count['vertex']:3}  fragment {count['fragment']:3}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
