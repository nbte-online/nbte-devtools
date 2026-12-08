#!/usr/bin/env python3 -I
"""padspec - read the stock HMI widget specs (protobuf .pbw) of an extracted NBT Evo firmware, as data only.

The widget DB (opt/hmi/ID5/data/ro/common/widget/generated/Spec_*.pbw) stores every name as a numeric gfx id; the
names are the eGfxId* string table of opt/hmi/ID5/lib/libhmigraphicbase.so (wire id = table index + 1). This tool
resolves them and answers the two questions needed to pick a pad widget for sdk/nbte/c/nbte_pad.hpp:

  padspec.py pads [FILTER]      table interfaces whose name contains FILTER (default "Pad") with their params:
                                [img] Asset, [txt] String, [b] Boolean / other
  padspec.py widget NAME        compact tree of one widget type (children, params) from all Spec files
  padspec.py dump FILE.pbw      compact dump of one spec file

The firmware root is $QNX_FW_ROOT or the newest ~/.cache/idrive6/firmware/.generations/*/rootfs.
Findings made with it: docs/connecteddrive-weather.md sections 18.9-18.11.
"""
import glob
import os
import re
import struct
import sys

WIDGET_DIR = "opt/hmi/ID5/data/ro/common/widget/generated"
GFX_LIB = "opt/hmi/ID5/lib/libhmigraphicbase.so"
PARAM_KINDS = {11: "[img]", 3: "[txt]"}


def firmware_root():
    root = os.environ.get("QNX_FW_ROOT")
    if not root:
        found = sorted(glob.glob(os.path.expanduser("~/.cache/idrive6/firmware/.generations/*/rootfs")),
                       key=os.path.getmtime)
        if not found:
            sys.exit("no firmware rootfs: set QNX_FW_ROOT")
        root = found[-1]
    return root


def gfx_names(lib_path):
    """The eGfxId name table: the longest run of 32-bit pointers that all point at 'eGfxId...' strings."""
    data = open(lib_path, "rb").read()
    phoff, = struct.unpack_from("<I", data, 0x1c)
    phentsize, phnum = struct.unpack_from("<HH", data, 0x2a)
    loads = []
    for i in range(phnum):
        p_type, p_off, p_vaddr, _, p_filesz = struct.unpack_from("<5I", data, phoff + i * phentsize)
        if p_type == 1:
            loads.append((p_off, p_vaddr, p_filesz))

    def offset(vaddr):
        for off, base, size in loads:
            if base <= vaddr < base + size:
                return off + vaddr - base
        return None

    def name_at(vaddr):
        off = offset(vaddr)
        if off is None or data[off:off + 6] != b"eGfxId":
            return None
        return data[off:data.index(b"\0", off)].decode("latin1")[len("eGfxId"):]

    best, run = [], []
    for off, _, size in loads:
        for pos in range(off, off + size - 3, 4):
            name = name_at(struct.unpack_from("<I", data, pos)[0])
            if name is not None:
                run.append(name)
                continue
            if len(run) > len(best):
                best = run
            run = []
    return best if len(best) > len(run) else run


def parse(blob):
    """One protobuf message -> [(field, kind, value)]; raises ValueError when blob is not a message."""
    pos, items = 0, []

    def varint():
        nonlocal pos
        value = shift = 0
        while True:
            if pos >= len(blob):
                raise ValueError
            byte = blob[pos]
            pos += 1
            value |= (byte & 0x7f) << shift
            shift += 7
            if not byte & 0x80:
                return value

    while pos < len(blob):
        key = varint()
        field, wire = key >> 3, key & 7
        if field == 0:
            raise ValueError
        if wire == 0:
            items.append((field, "v", varint()))
        elif wire == 5:
            items.append((field, "f", struct.unpack_from("<f", blob, pos)[0]))
            pos += 4
        elif wire == 1:
            items.append((field, "d", blob[pos:pos + 8]))
            pos += 8
        elif wire == 2:
            size = varint()
            if pos + size > len(blob):
                raise ValueError
            items.append((field, "b", blob[pos:pos + size]))
            pos += size
        else:
            raise ValueError
    return items


class Spec:
    def __init__(self, root):
        self.root = root
        self.names = gfx_names(os.path.join(root, GFX_LIB))

    def name(self, wire_id):
        index = wire_id - 1
        return self.names[index] if 0 <= index < len(self.names) else "?%d" % wire_id

    def files(self):
        return sorted(glob.glob(os.path.join(self.root, WIDGET_DIR, "*.pbw")))

    def render(self, blob):
        """A one-line string, or a list of lines for a message too long for one line."""
        if len(blob) > 2 and all(32 <= c < 127 for c in blob):
            return '"%s"' % blob.decode()
        try:
            items = parse(blob)
        except ValueError:
            return repr(blob[:60])
        if len(items) == 1 and items[0][:2] == (1, "v"):
            return "<%s>" % self.name(items[0][2])
        parts = []
        for field, kind, value in items:
            if kind == "v":
                parts.append((field, str(value)))
            elif kind == "f":
                parts.append((field, "%gf" % value))
            elif kind == "d":
                parts.append((field, "d"))
            else:
                parts.append((field, self.render(value)))
        if all(isinstance(text, str) for _, text in parts):
            line = "{%s}" % " ".join("%d:%s" % part for part in parts)
            if len(line) < 160:
                return line
        lines = []
        for field, text in parts:
            if isinstance(text, str):
                lines.append("%d: %s" % (field, text))
            else:
                lines.append("%d: {" % field)
                lines.extend("  " + line for line in text)
                lines.append("}")
        return lines

    def top_level(self):
        """(file name, blob) of every top-level message of every spec file."""
        for path in self.files():
            try:
                items = parse(open(path, "rb").read())
            except ValueError:
                continue
            for _, kind, value in items:
                if kind == "b":
                    yield os.path.basename(path), value

    def text(self, blob):
        rendered = self.render(blob)
        return rendered if isinstance(rendered, str) else "\n".join(rendered)


def first_name(spec, blob):
    """Name of the first {1:id} found depth-first: the widget type / interface a top-level message defines."""
    try:
        items = parse(blob)
    except ValueError:
        return None
    if len(items) == 1 and items[0][:2] == (1, "v"):
        return spec.name(items[0][2])
    for _, kind, value in items:
        if kind == "b":
            found = first_name(spec, value)
            if found:
                return found
    return None


def cmd_pads(spec, needle):
    for _, blob in spec.top_level():
        name = first_name(spec, blob) or ""
        if not name.startswith("ImportDefinition_WID_Table") or needle not in name:
            continue
        params = []
        for field, kind, value in parse(blob):
            if field != 21 or kind != "b":
                continue
            inner = parse(value)
            key = spec.name(parse(inner[0][2])[0][2]).replace("Parameter_", "")
            kinds = [f for f, k, _ in parse(inner[1][2])] if len(inner) > 1 and inner[1][1] == "b" else []
            params.append(key + next((PARAM_KINDS[f] for f in kinds if f in PARAM_KINDS), "[b]"))
        print("%s: %s" % (name.replace("ImportDefinition_WID_", "LT_"), " ".join(params)))


def cmd_widget(spec, wanted):
    hit = False
    for file_name, blob in spec.top_level():
        name = first_name(spec, blob) or ""
        if name in ("WidgetType_" + wanted, wanted):
            hit = True
            # pass-through params (eParam_X bound to the parent's eParam_X) carry no layout information
            text = re.sub(r"\n *\d+: \{1:<Parameter_(eParam_\w+)> 2:\{1:<Parameter_\1> 2:\{4:0\}\}\}", "",
                          spec.text(blob))
            print("== %s (%s)\n%s" % (name, file_name, text))
    if not hit:
        sys.exit("no widget type %s" % wanted)


def main():
    args = sys.argv[1:]
    if not args or args[0] not in ("pads", "widget", "dump") or (args[0] != "pads" and len(args) < 2):
        sys.exit(__doc__)
    spec = Spec(firmware_root())
    if args[0] == "pads":
        cmd_pads(spec, args[1] if len(args) > 1 else "Pad")
    elif args[0] == "widget":
        cmd_widget(spec, args[1])
    else:
        print(spec.text(open(args[1], "rb").read()))


if __name__ == "__main__":
    main()
