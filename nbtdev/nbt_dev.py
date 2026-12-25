#!/usr/bin/env python3
"""Developer deploy loop for our own apps: build -> install (backup, write, sha256 read-back) -> restart -> watch.

    python3 devtools/nbtdev/nbt_dev.py deploy Weather                 emulator: build, install, restart HMI, watch
    python3 devtools/nbtdev/nbt_dev.py deploy Weather --no-build      install what is staged in packages/
    python3 devtools/nbtdev/nbt_dev.py deploy UiLab --log /dev/shmem/uilab.log
    python3 devtools/nbtdev/nbt_dev.py restart                        emulator HMI restart + watch only
    python3 devtools/nbtdev/nbt_dev.py deploy Weather --host 169.254.199.119 --port 22    car: no restart (knob)
    python3 devtools/nbtdev/nbt_dev.py deploy Weather --hot           emulator: changed files only + plugin hot reload
    python3 devtools/nbtdev/nbt_dev.py deploy MyApp --from ~/MyApp/out --hot    emulator: somebody's built app folder

--from DIR (emulator only) installs a built app folder from anywhere on this computer: DIR holds the plugin binary
<App>, <App>.manifest and the app's other files, as an app's build leaves them. Nothing is built; the app does not
have to be one of this repository.

--hot (emulator only, opt-in) skips the HMI restart: it uploads only the files that differ from the last --hot
deploy (backup, write, sha256 read-back as usual), then asks HmiMain3D to unload and load the one plugin through
its own MOST HMIControl FBlock (0xCF.01 PluginUnload 0xC33 / PluginLoad 0xC32, sent by devtools/hmictl), and
prints the pad pipeline lines of the OTF trace. The pad is unregistered by the unload and registered again by the
load; the tile choice (Options > Contents of main menu) is stored per pad UUID and comes back by itself, so it has
to be made again only for a pad with a new UUID.
Each hot reload leaves about 10 MB of the guest's memory with HmiMain3D (measured 2026-12-07); after a few hundred
the HMI ends with IntentionalResetDueTo_OutOfMemory. So when free memory falls below LOW_MEMORY_MB after a reload,
the HMI is restarted in full, which gives the memory back.

Without paramiko in the running Python the script re-runs itself under installer/.venv (paramiko<5, which still
speaks ssh-rsa to the HU's OpenSSH 5.2). Before replacing files the installer stops the app's helper daemons
(<name>-qnx stop, other helpers by slay), so the new build is what runs after the restart.
Install uses the same SshBootstrap as the installer GUI/web, so every deploy also rehearses the user's update flow.
The HMI restart is emulator-only: it is started from the SSH session (the serial console sends Ctrl-C, which kills
an HMI started there), with output in /dev/shmem/hmi.log, and the HMI is watched for WATCH_SECONDS so a crash on
load (e.g. a bad XML / model) is reported with the tail of that log instead of a silent black screen.
"""
import argparse
import glob
import hashlib
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, "..", ".."))
INSTALLER = os.environ.get("NBTE_INSTALLER") or os.path.join(REPO, "installer")   # nbt_apps: the SSH install engine
sys.path.insert(0, INSTALLER)
import nbt_apps  # noqa: E402
EMU_HOST, EMU_PORT = "127.0.0.1", 2222
DEFAULT_USER, DEFAULT_PASS = "root", "ts&SK412"      # widely published NBT Evo defaults (also the emulator image)
BACKUP_ROOT = os.path.join(REPO, "local", "backups", "dev-deploy")
HMI_SCRIPT = "/var/opt/hstest/hmi.sh"                  # the stock HMI start line, taken from BOOT_SCRIPT (RAM disk)
BOOT_SCRIPT = "/proc/boot/finish-root.sh"             # emulator image: boot script holding that line
HMI_BINARY = "/opt/hmi/ID5/bin/HmiMain3D"
HMI_LOG = "/dev/shmem/hmi.log"
MAILBOX = "/tmp/idrive6-omap5-graphics.*/angle-mailbox.bin"  # on this computer: the emulator's graphics requests
OTF_LIB = "/dev/shmem/libotftrace.so"                 # emulator only, see devtools/otftrace
OTF_LOG = "/dev/shmem/otf.log"
WATCH_SECONDS = 40
LOW_MEMORY_MB = 300                                     # emulator: below this a hot reload ends in a full restart
HMICTL_LOCAL = os.path.join(REPO, "devtools", "hmictl", "build", "hmictl")
HMICTL = "/dev/shmem/hmictl"                           # emulator only, see devtools/hmictl
HOT_STATE = os.path.join(BACKUP_ROOT, "hot-state.json")
PLUGIN_LOAD, PLUGIN_UNLOAD = 0xC32, 0xC33               # MOST HMIControl (FBlock 0xCF, instance 1) methods
PLUGIN_LOCATION_RW = 1                                  # 0 = /opt/hmi/data/ro/Plugins, 1 = .../rw/Plugins


class DevError(Exception):
    """An expected failure of a dev step; the message is shown to the developer as is."""


def build(app):
    """Runs apps/<app>/build.sh; raises DevError with the tail of its output when it fails."""
    script = os.path.join(REPO, "apps", nbt_apps.app_folder(app), "build.sh")
    if not os.path.isfile(script):
        raise DevError("no build script %s" % script)
    print("build %s ..." % app)
    r = subprocess.run([script], cwd=os.path.dirname(script), capture_output=True, text=True)
    if r.returncode:
        raise DevError("build failed:\n%s%s" % (r.stdout[-2000:], r.stderr[-2000:]))
    print(r.stdout.strip().splitlines()[-1] if r.stdout.strip() else "built")


def is_web_app(folder):
    """True for a web app: nbtapp.ini names a page (web=), there is no plugin library to load into the HMI."""
    meta = nbt_apps.nbt_eco.load(folder) or {}
    if any(name.endswith(".manifest") for name in os.listdir(folder)):
        return False                                 # a plugin that also has a page (App Installer)
    return bool(meta.get("web")) and os.path.isfile(os.path.join(folder, meta["web"]))


def built_folder(app, folder):
    """Absolute path of a built app folder given with --from; DevError when it is not one."""
    folder = os.path.abspath(os.path.expanduser(folder))
    if not nbt_apps.NAME_RE.match(app):
        raise DevError("bad app name %r" % app)
    if is_web_app(folder):
        return folder
    missing = [name for name in (app, app + ".manifest") if not os.path.isfile(os.path.join(folder, name))]
    if missing:
        raise DevError("%s is not a built %s: no %s" % (folder, app, ", ".join(missing)))
    return folder


def free_mailbox(pattern=MAILBOX):
    """Frees the emulator's graphics mailbox: a request that a killed HMI left there stops the next one for good."""
    for name in glob.glob(pattern):
        with open(name, "r+b") as handle:
            head = handle.read(5)
            if head[:4] == b"I6MB" and head[4:] in (b"\x01", b"\x04"):         # being written, answered
                handle.seek(4)
                handle.write(b"\x00")


def restart_hmi(s):
    """Emulator only: restart HmiMain3D detached from any console, logging to HMI_LOG."""
    rc, _, err = s.run("test -f %s || { test -f %s && mkdir -p %s && "
                       "{ grep '^export ' %s; echo \"trap '' HUP\"; grep 'exec %s' %s; } > %s; }"
                       % (HMI_SCRIPT, BOOT_SCRIPT, os.path.dirname(HMI_SCRIPT), BOOT_SCRIPT, HMI_BINARY, BOOT_SCRIPT,
                          HMI_SCRIPT))
    if rc:
        raise DevError("%s not found: HMI restart is for the emulator image only" % BOOT_SCRIPT)
    # devtools/otftrace: when its library is in the guest, preload it so the HMI's OTF trace lands in OTF_LOG.
    cmd = ("P=; test -f %s && P=%s: && rm -f %s; "
           "sed -e 's#>/dev/ser1#>%s#' -e \"s#LD_PRELOAD=#LD_PRELOAD=$P#\" %s > /dev/shmem/hmi-dev.sh && "
           "slay -f HmiMain3D 2>/dev/null; sleep 2; true"
           % (OTF_LIB, OTF_LIB, OTF_LOG, HMI_LOG, HMI_SCRIPT))
    rc, _, err = s.run(cmd, timeout=30)
    if not rc:
        free_mailbox()
        rc, _, err = s.run("sh /dev/shmem/hmi-dev.sh", timeout=30)
    if rc:
        raise DevError("HMI start failed: %s" % err.strip())
    print("HMI restarted, watching %d s ..." % WATCH_SECONDS)


def hmi_running(s):
    rc, out, _ = s.run("pidin -p HmiMain3D 2>/dev/null")
    return "HmiMain3D" in out


def watch(s, app_log, seconds=WATCH_SECONDS, interval=5, sleep=time.sleep):
    """Checks that the HMI stays alive for `seconds`; raises DevError with the HMI log tail when it dies."""
    seen = False
    for _ in range(max(1, seconds // interval)):
        sleep(interval)
        if hmi_running(s):
            seen = True
            continue
        _, tail, _ = s.run("tail -n 15 %s" % HMI_LOG)
        raise DevError("HMI died after start%s. Tail of %s:\n%s"
                       % ("" if seen else " (never seen running)", HMI_LOG, tail.rstrip()))
    print("HMI alive after %d s" % seconds)
    if app_log:
        _, tail, _ = s.run("tail -n 8 %s 2>/dev/null" % app_log)
        print("--- %s\n%s" % (app_log, tail.rstrip() or "(empty)"))


# ---- --hot: delta upload + plugin hot reload (emulator only) ---------------------------------------------------
def plugin_message(function, app):
    """hmictl argument for PluginLoad / PluginUnload: u16 sender handle, MOST string (0x01 = ISO 8859-1, NUL), u8
    location. Layout from CStbHMIControl::CPluginLoad/CPluginUnload in HmiMain3D (both decode it the same way)."""
    data = b"\x00\x01" + b"\x01" + app.encode("latin-1") + b"\x00" + bytes([PLUGIN_LOCATION_RW])
    return "1:%x:%s" % (function, data.hex())


def parse_ls(text):
    """`ls -l` lines -> {name: (size, stamp)}; stamp is the date/time text, enough to notice a foreign rewrite."""
    files = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 9 and parts[0].startswith("-") and parts[4].isdigit():
            files[parts[-1]] = (int(parts[4]), " ".join(parts[5:8]))
    return files


def changed_files(local, remote, last):
    """Names to upload: content differs from the last hot deploy, or the remote file is missing / was rewritten.
    local {name: (sha256, size)}, remote {name: (size, stamp)}, last {name: {"sha256", "size", "stamp"}}."""
    out = []
    for name, (digest, size) in sorted(local.items()):
        was = last.get(name)
        if (name not in remote or was is None or was["sha256"] != digest
                or list(remote[name]) != [was["size"], was["stamp"]] or remote[name][0] != size):
            out.append(name)
    return out


def _load_state(path, app):
    try:
        with open(path) as fh:
            return json.load(fh).get(app, {})
    except (OSError, ValueError):
        return {}


def _save_state(path, app, files):
    try:
        with open(path) as fh:
            state = json.load(fh)
    except (OSError, ValueError):
        state = {}
    state[app] = files
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        json.dump(state, fh, indent=1)


def hot_install(s, app, src_dir, backup_root, state_path=HOT_STATE):
    """Upload only the changed files of the staged plugin folder; same safety steps as SshBootstrap.install
    (stop helper daemons, back up what is overwritten, write .part, sha256 read-back, mv). Returns the names sent."""
    names = sorted(n for n in os.listdir(src_dir) if os.path.isfile(os.path.join(src_dir, n))
                   and nbt_apps.NAME_RE.match(n))
    refused = sorted(n for n in os.listdir(src_dir) if not n.startswith(".") and n not in names
                     and os.path.isfile(os.path.join(src_dir, n)))
    if refused:
        raise DevError("the installer would skip these files, shorten their names: %s" % ", ".join(refused))
    if app not in names and not is_web_app(src_dir):
        raise DevError("%s has no %s binary" % (src_dir, app))
    local = {}
    for n in names:
        with open(os.path.join(src_dir, n), "rb") as fh:
            data = fh.read()
        local[n] = (hashlib.sha256(data).hexdigest(), len(data))
    dest = "%s/%s" % (s.plugins_dir, app)
    s.run("mkdir -p %s" % nbt_apps._q(dest))
    _, listing, _ = s.run("ls -l %s" % nbt_apps._q(dest))
    todo = changed_files(local, parse_ls(listing), _load_state(state_path, app))
    if not todo:
        print("hot: nothing changed in %s" % src_dir)
        return []
    s._stop_daemons(app, dest, todo)
    old = [n for n in todo if n in parse_ls(listing)]
    if old:
        bdir = os.path.join(backup_root, "%s-hot-%s" % (app, time.strftime("%Y%m%d-%H%M%S")))
        os.makedirs(bdir, exist_ok=True)
        for n in old:
            with open(os.path.join(bdir, n), "wb") as fh:
                fh.write(s.read(dest + "/" + n))
    for n in todo:
        with open(os.path.join(src_dir, n), "rb") as fh:
            data = fh.read()
        part, final = nbt_apps._q("%s/.%s.part" % (dest, n)), nbt_apps._q(dest + "/" + n)
        rc, _, err = s.run("cat > %s" % part, data=data)
        if rc or hashlib.sha256(s.read("%s/.%s.part" % (dest, n))).digest() != hashlib.sha256(data).digest():
            s.run("rm -f %s" % part)
            raise DevError("%s: write/verify failed %s" % (n, err.strip()))
        mode = "chmod 755 %s; " % final if os.access(os.path.join(src_dir, n), os.X_OK) or n == app else ""
        rc, _, err = s.run("mv -f %s %s && %strue" % (part, final, mode))
        if rc:
            raise DevError("mv %s: %s" % (n, err.strip()))
        print("  %-24s %7d bytes  verified" % (n, len(data)))
    _, listing, _ = s.run("ls -l %s" % nbt_apps._q(dest))
    remote = parse_ls(listing)
    _save_state(state_path, app, {n: {"sha256": local[n][0], "size": remote[n][0], "stamp": remote[n][1]}
                                  for n in names if n in remote})
    return todo


def ensure_hmictl(s):
    """Uploads the hmictl helper to the guest unless it is there already."""
    if s.run("test -x %s" % HMICTL)[0] == 0:
        return
    if not os.path.isfile(HMICTL_LOCAL):
        raise DevError("%s missing: run devtools/hmictl/build.sh" % HMICTL_LOCAL)
    with open(HMICTL_LOCAL, "rb") as fh:
        data = fh.read()
    # /dev/shmem has no rename: rm + cat, then check the size.
    rc, _, err = s.run("rm -f %s; cat > %s && chmod 755 %s" % (HMICTL, HMICTL, HMICTL), data=data)
    if rc:
        raise DevError("upload of hmictl failed: %s" % err.strip())


def _otf_size(s):
    rc, out, _ = s.run("ls -l %s 2>/dev/null" % OTF_LOG)
    parts = out.split()
    return int(parts[4]) if rc == 0 and len(parts) > 4 and parts[4].isdigit() else None


def pad_report(text, app):
    """The OTF trace lines that show how the reloaded plugin's pad came up (DHCtrl result, pad view, cells)."""
    m = re.search(r"Integration of application (\d+) \(%s\)" % re.escape(app), text)
    model = "Model appID=%s " % m.group(1) if m else None
    keys = ("[DHCtrl]", "CAbstractPadView::load]", "successfully generated pad", "pad content by %s" % app,
            "Integration of application")
    out = []
    for line in text.splitlines():
        if any(k in line for k in keys) or (model and model in line) or (line.startswith("E ") and app in line):
            out.append(line.rstrip())
    return out


def hot_reload(s, app):
    """Unload + load one plugin inside the running HmiMain3D; prints the pad trace of the new instance."""
    ensure_hmictl(s)
    before = _otf_size(s)
    t0 = time.time()
    rc, out, _ = s.run("%s -t 60 %s" % (HMICTL, plugin_message(PLUGIN_UNLOAD, app)), timeout=70)
    if rc:
        print("hot: unload not acknowledged (plugin not loaded yet?): %s" % out.strip().splitlines()[0:1])
    rc, out, _ = s.run("%s -t 60 %s" % (HMICTL, plugin_message(PLUGIN_LOAD, app)), timeout=70)
    if rc:
        raise DevError("PluginLoad %s failed:\n%s" % (app, out.strip()))
    print("hot: %s reloaded in HmiMain3D (%.1f s)" % (app, time.time() - t0))
    after = _otf_size(s)
    if before is None or after is None or after < before:
        print("(no OTF trace to show: devtools/otftrace not preloaded, or the HMI restarted)")
        return
    _, text, _ = s.run("tail -c %d %s" % (after - before, OTF_LOG))
    for line in pad_report(text, app):
        print("  " + line[:220])


def free_memory_mb(s):
    """Free memory of the head unit in MB from `pidin info`, or None when it cannot be read."""
    _, out, _ = s.run("pidin info")
    found = re.search(r"FreeMem:(\d+)Mb", out)
    return int(found.group(1)) if found else None


def restart_when_low(s, app):
    """Emulator: a full HMI restart when hot reloads have used up the guest's memory; True when it restarted."""
    free = free_memory_mb(s)
    if free is None or free >= LOW_MEMORY_MB:
        return False
    print("hot: only %d MB free after the reloads, restarting the HMI to give the memory back" % free)
    restart_hmi(s)
    watch(s, "/dev/shmem/%s-app.log" % app.lower())
    return True


def ensure_paramiko():
    """Re-run under installer/.venv (paramiko<5, see requirements.txt) when this Python lacks paramiko."""
    try:
        import paramiko  # noqa: F401
        return
    except ImportError:
        pass
    venv = os.path.join(INSTALLER, ".venv", "bin", "python3")
    if os.path.exists(venv) and os.path.realpath(sys.executable) != os.path.realpath(venv):
        os.execv(venv, [venv, os.path.abspath(__file__)] + sys.argv[1:])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=("deploy", "restart"))
    ap.add_argument("app", nargs="?")
    ap.add_argument("--host", default=EMU_HOST)
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--user", default=DEFAULT_USER)
    ap.add_argument("--password", default=DEFAULT_PASS)
    ap.add_argument("--no-build", action="store_true")
    ap.add_argument("--no-restart", action="store_true")
    ap.add_argument("--hot", action="store_true",
                    help="emulator: upload changed files only and hot-reload the plugin instead of restarting the HMI")
    ap.add_argument("--from", dest="source", metavar="DIR",
                    help="emulator: install this built app folder instead of building an app of the repository")
    ap.add_argument("--log", help="app log on the head unit to show after the restart (default /dev/shmem/<app>-app.log)")
    a = ap.parse_args(argv)
    emulator = a.host == EMU_HOST
    port = a.port or (EMU_PORT if emulator else 22)
    if a.cmd == "deploy" and not a.app:
        ap.error("deploy needs an app name")
    if a.hot and (a.cmd != "deploy" or not emulator):
        ap.error("--hot is for deploy on the emulator only")
    if a.source and (a.cmd != "deploy" or not emulator):
        ap.error("--from is for deploy on the emulator only")
    if a.app and not a.source and a.app not in nbt_apps.OURS:
        ap.error("%s is not one of ours (%s)" % (a.app, ", ".join(nbt_apps.OURS)))
    try:
        if a.source:
            a.source = built_folder(a.app, a.source)
        elif a.cmd == "deploy" and not a.no_build:
            build(a.app)
        s = nbt_apps.SshBootstrap(a.host, a.user, a.password, port=port)
        s.connect()
        try:
            src = a.source or (os.path.join(REPO, "packages", a.app) if a.app else None)
            if a.hot:
                hot_install(s, a.app, src, BACKUP_ROOT)
                if not a.no_restart and not is_web_app(src):
                    hot_reload(s, a.app)
                    restart_when_low(s, a.app)
                return 0
            if a.cmd == "deploy":
                s.install(a.app, src, BACKUP_ROOT)
            if a.no_restart:
                return 0
            if not emulator:
                print("car: restart iDrive by holding the volume knob ~30 s (not automated)")
                return 0
            restart_hmi(s)
            log = a.log or ("/dev/shmem/%s-app.log" % a.app.lower() if a.app else None)
            watch(s, log)
        finally:
            s.close()
    except (DevError, nbt_apps.AppError) as e:
        print("ERROR: %s" % e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    ensure_paramiko()
    sys.exit(main())
