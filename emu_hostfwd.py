#!/usr/bin/env python3
"""emu_hostfwd.py - add/list UDP/TCP port forwards into the running emulator (QEMU user net) over its QMP socket.

  python3 emu_hostfwd.py list
  python3 emu_hostfwd.py add udp 50010            127.0.0.1:50010 -> guest 160.48.199.225:50010
  python3 emu_hostfwd.py add udp 50020 --bind 0.0.0.0   (reachable from the LAN, e.g. a real ESP32 on home Wi-Fi)

The run dir defaults to the newest ~/.cache/idrive6/runs/* that has a qmp.sock. Nothing is restarted.
"""
import argparse
import glob
import json
import os
import socket
import sys

GUEST = "160.48.199.225"
NETDEV = "idrive-net"


def newest_run():
    socks = sorted(glob.glob(os.path.expanduser("~/.cache/idrive6/runs/*/qmp.sock")), key=os.path.getmtime)
    if not socks:
        sys.exit("no running emulator (no qmp.sock under ~/.cache/idrive6/runs)")
    return os.path.dirname(socks[-1])


def hmp(run, line):
    s = socket.socket(socket.AF_UNIX)
    s.settimeout(5)
    s.connect(os.path.join(run, "qmp.sock"))
    f = s.makefile("rwb")

    def call(obj):
        f.write(json.dumps(obj).encode() + b"\n")
        f.flush()
        while True:
            msg = json.loads(f.readline())
            if "return" in msg or "error" in msg:
                return msg

    json.loads(f.readline())                     # greeting
    call({"execute": "qmp_capabilities"})
    r = call({"execute": "human-monitor-command", "arguments": {"command-line": line}})
    s.close()
    if "error" in r:
        sys.exit("QMP error: %s" % r["error"].get("desc"))
    return r["return"]


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--run", help="emulator run dir (default: newest with qmp.sock)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    a = sub.add_parser("add")
    a.add_argument("proto", choices=["udp", "tcp"])
    a.add_argument("port", type=int)
    a.add_argument("--guest-port", type=int)
    a.add_argument("--bind", default="127.0.0.1")
    r = sub.add_parser("remove")
    r.add_argument("proto", choices=["udp", "tcp"])
    r.add_argument("port", type=int)
    r.add_argument("--bind", default="127.0.0.1")
    args = p.parse_args()
    run = args.run or newest_run()
    if args.cmd == "list":
        out = hmp(run, "info usernet")
        print("\n".join(l for l in out.splitlines() if "HOST_FORWARD" in l or "Protocol" in l) or out)
    elif args.cmd == "add":
        gp = args.guest_port or args.port
        out = hmp(run, "hostfwd_add %s %s:%s:%d-%s:%d" % (NETDEV, args.proto, args.bind, args.port, GUEST, gp))
        print(out.strip() or "ok %s %s:%d -> %s:%d" % (args.proto, args.bind, args.port, GUEST, gp))
    else:
        out = hmp(run, "hostfwd_remove %s %s:%s:%d" % (NETDEV, args.proto, args.bind, args.port))
        print(out.strip() or "removed")


if __name__ == "__main__":
    main()
