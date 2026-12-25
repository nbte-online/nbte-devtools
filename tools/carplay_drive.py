#!/usr/bin/env python3
"""carplay_drive.py - a CarPlay drive without a phone, end to end in the emulator (T12, docs/carplay-nav.md).

  tools/carplay_drive.py              the demo drive: iAP2 bytes -> hints -> sdk/native/hudsend in the head unit -> 6WB
  tools/carplay_drive.py --steps 3    only the first hints
  tools/carplay_drive.py --keep       leave the last hint on the displays (default: hide it at the end)
  tools/carplay_drive.py --app        the same drive through the installed app (apps/playnav): the bytes go into
                                      its stream file in the guest, its daemon decodes and sends on its own

Emulator only. The iAP2 stream is synthetic (sdk/nbte/iap2.py builds it); nbte.iap2 decodes it the way the
head unit side will, every hint goes out through the real HudSend binary in the guest, and the check is the
cluster side: kombi-sim's call history must hold exactly the messages of each hint, sent by the head unit and
answered with a result. Exit 0 when every hint arrived.
"""
import json
import os
import sys
import tempfile
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "sdk"), os.path.join(ROOT, "vendor")]  # monorepo / exported repo

from nbte import hudterm, iap2, nav                                         # noqa: E402
from nbte.emu import guest, runs                                            # noqa: E402

HUDSEND = os.path.join(ROOT, "sdk", "native", "hudsend", "build", "hudsend")
GUEST_HUDSEND = "/dev/shmem/hudsend"
OP_RESULT_ACK = 0xD
APP_STATE = "/dev/shmem/playnav"


def history(base_url):
    with urllib.request.urlopen(base_url.rstrip("/") + "/api/v1/hudterm", timeout=10) as reply:
        return json.load(reply)["messages"]


def arrived(messages, calls):
    """True when the newest calls in the cluster's history are these messages from the head unit, all answered."""
    newest = calls[-len(messages):]
    if len(newest) != len(messages):
        return False
    return all(call["source"] == "hu" and (call["inst"], call["fkt"], call["data_hex"]) == (inst, fkt, data.hex())
               and any(answer["op"] == OP_RESULT_ACK for answer in call["replies"])
               for call, (inst, fkt, data) in zip(newest, messages))


def send(messages):
    """Runs HudSend in the guest; True on exit 0 (every message answered with a result)."""
    done = guest.ssh(hudterm.hudsend_command(messages, GUEST_HUDSEND) + " -t 8", capture=True)
    return done.returncode == 0


def app_calls(hint, shown):
    """What apps/playnav sends for a hint when `shown` is on the displays: only the texts while the arrow stays."""
    messages = nav.show_messages(*hint)
    if shown and shown[0] == hint[0]:
        messages = [message for message in messages if message[1] == hudterm.TEXTAREA_SET_TEXT]
    return messages


def wait_arrived(messages, base_url, timeout=12):
    """True when all messages reached the cluster history within `timeout` seconds."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if arrived(messages, history(base_url)):
            return True
        time.sleep(0.5)
    return False


def append_to_stream(data):
    """Appends bytes to the stand-in iAP2 stream the guest app reads."""
    with tempfile.TemporaryFile() as piece:
        piece.write(data)
        piece.seek(0)
        guest.ssh("cat >> %s/stream" % APP_STATE, stdin=piece)


def drive_app(base_url, steps, keep):
    """The demo drive through the PlayNav daemon; returns the number of hints that did not arrive."""
    if guest.ssh("test -f %s/playnav.pid" % APP_STATE, capture=True).returncode:
        sys.exit("PlayNav is not running in the guest (tools/dev.py PlayNav)")
    guest.ssh("rm -f %s/off %s/hold; : > %s/stream" % (APP_STATE, APP_STATE, APP_STATE))
    time.sleep(1)                                                           # the daemon sees the file start over
    route = list(nav.DEMO_ROUTE)[:steps]
    failed, done, shown = 0, 0, None
    for count in range(1, len(route) + 1):
        stream = iap2.demo_stream(route[:count])
        append_to_stream(stream[done:])
        done = len(stream)
        hint = tuple(route[count - 1])
        ok = hint == shown or wait_arrived(app_calls(hint, shown), base_url)
        shown = hint
        failed += not ok
        print("%-6s %s" % ("ok" if ok else "FAILED", " ".join(hint)), flush=True)
    print(guest.ssh("cat %s/screen.txt" % APP_STATE, capture=True).stdout.rstrip())
    if not keep:
        append_to_stream(iap2.link_packet(b"", 0, control=iap2.SYN))        # the phone's link starts over: no route
        ok = wait_arrived(nav.hide_messages(), base_url)
        failed += not ok
        print("%-6s (hidden: the phone's link started over)" % ("ok" if ok else "FAILED"))
    print("%d hints, %d failed" % (len(route), failed))
    return failed


def main(argv):
    steps = int(argv[argv.index("--steps") + 1]) if "--steps" in argv else None
    if not os.path.exists(HUDSEND):
        sys.exit("build sdk/native/hudsend first (sdk/native/hudsend/build.sh)")
    base_url = runs.kombi_url()
    if not base_url:
        sys.exit("no 6WB with kombi-sim is running (tools/emu.py up)")
    if "--app" in argv:
        sys.exit(1 if drive_app(base_url, steps, "--keep" in argv) else 0)
    guest.upload(HUDSEND, GUEST_HUDSEND)
    hints = iap2.Session().feed(iap2.demo_stream())[:steps]
    failed = 0
    for hint in hints:
        messages = nav.show_messages(*hint) if hint else nav.hide_messages()
        ok = send(messages) and arrived(messages, history(base_url))
        failed += not ok
        print("%-6s %s" % ("ok" if ok else "FAILED", " ".join(hint) if hint else "(hidden)"), flush=True)
    if "--keep" not in argv:
        send(nav.hide_messages())
    print("%d hints, %d failed" % (len(hints), failed))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main(sys.argv[1:])
