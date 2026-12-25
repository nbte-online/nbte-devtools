"""nbt_dev: argument checks, emulator-only restart, crash report from the HMI log (fake SSH session, no network)."""
import io
import tempfile
import os
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import nbt_dev  # noqa: E402


class FakeSession:
    """Answers the few commands nbt_dev sends; `alive` is a list of pidin results consumed per check."""

    def __init__(self, alive, has_script=True):
        self.alive, self.has_script, self.cmds = list(alive), has_script, []

    def run(self, cmd, data=None, timeout=60):
        self.cmds.append(cmd)
        if cmd.startswith("test -f"):
            return (0 if self.has_script else 1), "", ""
        if cmd.startswith("pidin"):
            up = self.alive.pop(0) if self.alive else True
            return 0, "  3158076   1 HmiMain3D  10r READY\n" if up else "", ""
        if cmd.startswith("tail") and nbt_dev.HMI_LOG in cmd:
            return 0, "terminate called after throwing an instance of 'std::length_error'\n", ""
        if cmd.startswith("tail"):
            return 0, "pad table: 1 cells, 1 columns\n", ""
        return 0, "", ""


class WatchTest(unittest.TestCase):
    def test_alive_shows_app_log(self):
        out = io.StringIO()
        with redirect_stdout(out):
            nbt_dev.watch(FakeSession([True, True]), "/dev/shmem/weather-app.log", seconds=10, sleep=lambda s: None)
        self.assertIn("HMI alive after 10 s", out.getvalue())
        self.assertIn("pad table: 1 cells", out.getvalue())

    def test_crash_reports_hmi_log_tail(self):
        with self.assertRaises(nbt_dev.DevError) as cm:
            nbt_dev.watch(FakeSession([True, False]), None, seconds=20, sleep=lambda s: None)
        self.assertIn("HMI died after start", str(cm.exception))
        self.assertIn("length_error", str(cm.exception))
        self.assertNotIn("never seen", str(cm.exception))

    def test_never_running(self):
        with self.assertRaises(nbt_dev.DevError) as cm:
            nbt_dev.watch(FakeSession([False]), None, seconds=20, sleep=lambda s: None)
        self.assertIn("never seen running", str(cm.exception))


class RestartTest(unittest.TestCase):
    def test_restart_uses_logging_copy_of_start_script(self):
        s = FakeSession([])
        with redirect_stdout(io.StringIO()), mock.patch.object(nbt_dev, "free_mailbox"):
            nbt_dev.restart_hmi(s)
        start = s.cmds[-2]
        self.assertEqual(s.cmds[-1], "sh /dev/shmem/hmi-dev.sh")
        self.assertIn("slay -f HmiMain3D", start)
        self.assertIn(nbt_dev.HMI_LOG, start)
        self.assertIn(nbt_dev.HMI_SCRIPT, start)

    def test_mailbox_of_a_killed_hmi_is_freed(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "angle-mailbox.bin")
            for before, after in ((b"I6MB\x04rest", b"I6MB\x00rest"), (b"I6MB\x01rest", b"I6MB\x00rest"),
                                  (b"I6MB\x02rest", b"I6MB\x02rest"), (b"none\x04rest", b"none\x04rest")):
                with open(path, "wb") as handle:
                    handle.write(before)
                nbt_dev.free_mailbox(path)
                with open(path, "rb") as handle:
                    self.assertEqual(handle.read(), after)

    def test_restart_refused_without_emulator_script(self):
        with self.assertRaises(nbt_dev.DevError):
            nbt_dev.restart_hmi(FakeSession([], has_script=False))


class MainTest(unittest.TestCase):
    def run_main(self, argv):
        err = io.StringIO()
        with redirect_stderr(err), redirect_stdout(io.StringIO()):
            try:
                rc = nbt_dev.main(argv)
            except SystemExit as e:
                rc = e.code
        return rc, err.getvalue()

    def test_rejects_third_party_app(self):
        rc, err = self.run_main(["deploy", "OtherApp", "--no-build"])
        self.assertEqual(rc, 2)
        self.assertIn("not one of ours", err)

    def test_deploy_needs_app(self):
        self.assertEqual(self.run_main(["deploy"])[0], 2)

    def test_car_deploy_never_restarts(self):
        session = mock.MagicMock()
        with mock.patch.object(nbt_dev.nbt_apps, "SshBootstrap", return_value=session) as boot, \
                mock.patch.object(nbt_dev, "restart_hmi") as restart:
            rc, _ = self.run_main(["deploy", "Weather", "--no-build", "--host", "169.254.199.119"])
        self.assertEqual(rc, 0)
        self.assertEqual(boot.call_args.kwargs["port"], 22)
        session.install.assert_called_once()
        self.assertEqual(session.install.call_args.args[2], nbt_dev.BACKUP_ROOT)
        restart.assert_not_called()
        session.close.assert_called_once()

    def test_emulator_deploy_restarts_and_watches(self):
        session = mock.MagicMock()
        with mock.patch.object(nbt_dev.nbt_apps, "SshBootstrap", return_value=session) as boot, \
                mock.patch.object(nbt_dev, "restart_hmi") as restart, mock.patch.object(nbt_dev, "watch") as watch:
            rc, _ = self.run_main(["deploy", "Weather", "--no-build"])
        self.assertEqual(rc, 0)
        self.assertEqual(boot.call_args.kwargs["port"], nbt_dev.EMU_PORT)
        restart.assert_called_once_with(session)
        self.assertEqual(watch.call_args.args[1], "/dev/shmem/weather-app.log")


class HotTest(unittest.TestCase):
    def test_plugin_message_layout(self):
        # u16 handle 0001, MOST string 01 'Weather' 00, location 01 (rw)
        self.assertEqual(nbt_dev.plugin_message(nbt_dev.PLUGIN_LOAD, "Weather"),
                         "1:c32:00010157656174686572" + "0001")
        self.assertTrue(nbt_dev.plugin_message(nbt_dev.PLUGIN_UNLOAD, "Weather").startswith("1:c33:"))

    def test_parse_ls(self):
        text = ("total 8\n-rwxr-xr-x  1 root  root  30904 Jan 01 15:20 Weather\n"
                "-rw-r--r--  1 root  root   4503 Jan 01 15:21 Weather.xml\ndrwxr-xr-x 2 root root 0 Jan 01 15:20 .\n")
        self.assertEqual(nbt_dev.parse_ls(text), {"Weather": (30904, "Jan 01 15:20"),
                                                  "Weather.xml": (4503, "Jan 01 15:21")})

    def test_changed_files(self):
        local = {"Weather": ("aa", 10), "Weather.xml": ("bb", 5), "new.ini": ("cc", 1)}
        remote = {"Weather": (10, "Jan 01 15:20"), "Weather.xml": (5, "Jan 01 15:21")}
        last = {"Weather": {"sha256": "aa", "size": 10, "stamp": "Jan 01 15:20"},
                "Weather.xml": {"sha256": "old", "size": 5, "stamp": "Jan 01 15:21"}}
        self.assertEqual(nbt_dev.changed_files(local, remote, last), ["Weather.xml", "new.ini"])
        # someone else rewrote the remote binary since our last hot deploy
        remote["Weather"] = (10, "Jan 01 16:00")
        self.assertIn("Weather", nbt_dev.changed_files(local, remote, last))
        self.assertEqual(sorted(nbt_dev.changed_files(local, remote, {})), sorted(local))

    def test_pad_report_filters_app_lines(self):
        text = "\n".join([
            "T [x] [DHCtrl] Loading plug-in: Weather.",
            "T [x] [CAbstractPadView::load] RHMI pad view  0.950: model=96 widgetType='LT_Table_ID6L_CDr_Pad'",
            "T [x] unrelated line",
            "T [x] Integration of application 33 (Weather) took 42 ms and 16384 memory.",
            "T [x] Model appID=33 ID=96 line=0 cell=1 (-> 1): STRING: \"Weather today\"",
            "T [x] Model appID=34 ID=96 line=0 cell=1 (-> 1): STRING: \"other app\"",
        ])
        lines = nbt_dev.pad_report(text, "Weather")
        self.assertEqual(len(lines), 4)
        self.assertFalse(any("other app" in l or "unrelated" in l for l in lines))

    def test_hot_refused_off_emulator(self):
        err = io.StringIO()
        with redirect_stderr(err), redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit) as cm:
                nbt_dev.main(["deploy", "Weather", "--no-build", "--hot", "--host", "169.254.199.119"])
        self.assertEqual(cm.exception.code, 2)

    def test_hot_deploy_reloads_instead_of_restart(self):
        session = mock.MagicMock()
        session.run.return_value = (0, "FreeMem:800Mb/2048Mb", "")
        with mock.patch.object(nbt_dev.nbt_apps, "SshBootstrap", return_value=session), \
                mock.patch.object(nbt_dev, "hot_install") as install, \
                mock.patch.object(nbt_dev, "hot_reload") as reload, \
                mock.patch.object(nbt_dev, "restart_hmi") as restart, redirect_stdout(io.StringIO()):
            rc = nbt_dev.main(["deploy", "Weather", "--no-build", "--hot"])
        self.assertEqual(rc, 0)
        install.assert_called_once()
        reload.assert_called_once_with(session, "Weather")
        restart.assert_not_called()
        session.install.assert_not_called()


class BuiltFolderTest(unittest.TestCase):
    def test_accepts_a_folder_with_binary_and_manifest(self):
        with tempfile.TemporaryDirectory() as folder:
            for name in ("MyApp", "MyApp.manifest"):
                open(os.path.join(folder, name), "w").close()
            self.assertEqual(nbt_dev.built_folder("MyApp", folder), os.path.abspath(folder))

    def test_accepts_a_web_app(self):
        with tempfile.TemporaryDirectory() as folder:
            with open(os.path.join(folder, "nbtapp.ini"), "w") as fh:
                fh.write("title=Dial\nweb=index.html\n")
            self.assertFalse(nbt_dev.is_web_app(folder))
            open(os.path.join(folder, "index.html"), "w").close()
            self.assertEqual(nbt_dev.built_folder("Dial", folder), os.path.abspath(folder))
            open(os.path.join(folder, "Dial.manifest"), "w").close()     # a plugin with a page of its own
            self.assertFalse(nbt_dev.is_web_app(folder))

    def test_names_what_a_folder_lacks(self):
        with tempfile.TemporaryDirectory() as folder:
            open(os.path.join(folder, "MyApp"), "w").close()
            with self.assertRaises(nbt_dev.DevError) as cm:
                nbt_dev.built_folder("MyApp", folder)
            self.assertIn("MyApp.manifest", str(cm.exception))

    def test_refuses_a_name_that_is_a_path(self):
        with tempfile.TemporaryDirectory() as folder, self.assertRaises(nbt_dev.DevError):
            nbt_dev.built_folder("../x", folder)


class MemorySession:
    """Answers `pidin info` with a fixed amount of free memory and records every command."""

    def __init__(self, free_mb):
        self.free_mb, self.cmds = free_mb, []

    def run(self, cmd, data=None, timeout=60):
        self.cmds.append(cmd)
        if cmd == "pidin info":
            return 0, "CPU:ARM Release:6.5.0  FreeMem:%dMb/2048Mb BootTime:Jan 01\n" % self.free_mb, ""
        return 0, "", ""


class LowMemoryTest(unittest.TestCase):
    def test_reads_free_memory(self):
        self.assertEqual(nbt_dev.free_memory_mb(MemorySession(823)), 823)

    def test_enough_memory_keeps_the_hmi(self):
        s = MemorySession(nbt_dev.LOW_MEMORY_MB + 1)
        with mock.patch.object(nbt_dev, "restart_hmi") as restart:
            self.assertFalse(nbt_dev.restart_when_low(s, "Weather"))
        restart.assert_not_called()

    def test_low_memory_restarts_the_hmi(self):
        s = MemorySession(nbt_dev.LOW_MEMORY_MB - 1)
        with mock.patch.object(nbt_dev, "restart_hmi") as restart, mock.patch.object(nbt_dev, "watch") as watch, \
                redirect_stdout(io.StringIO()):
            self.assertTrue(nbt_dev.restart_when_low(s, "Weather"))
        restart.assert_called_once_with(s)
        watch.assert_called_once_with(s, "/dev/shmem/weather-app.log")


if __name__ == "__main__":
    unittest.main()
