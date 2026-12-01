#!/usr/bin/env python3
"""Tests for bin/obs-launch. Run: python3 tests/test_obs_launch.py

A stand-in `obs` records its environment and arguments; a stand-in `pgrep`
says whether OBS is "running". Nothing real is started.
"""
import os, shutil, subprocess, tempfile, unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
LAUNCH = os.path.join(ROOT, "bin", "obs-launch")


class ObsLaunch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.conf = os.path.join(self.tmp, "obs-studio")
        self.sentinel = os.path.join(self.conf, ".sentinel")
        os.makedirs(self.sentinel)
        self.bin = os.path.join(self.tmp, "bin")
        os.makedirs(self.bin)
        self.record = os.path.join(self.tmp, "obs-ran")
        self.write_tool("obs", f'echo "$QT_QPA_PLATFORM|$*" > "{self.record}"\n')
        self.set_running(False)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def write_tool(self, name, body):
        path = os.path.join(self.bin, name)
        with open(path, "w") as f:
            f.write("#!/bin/sh\n" + body)
        os.chmod(path, 0o755)

    def set_running(self, running):
        # Answers "running" only to the exact call obs-launch must make.
        code = 0 if running else 1
        self.write_tool("pgrep", f'[ "$*" = "-x obs" ] || exit 2\nexit {code}\n')

    def marker(self, name):
        path = os.path.join(self.sentinel, name)
        open(path, "w").close()
        return path

    def launch(self, *args):
        env = {**os.environ, "OBS_CONFIG_DIR": self.conf, "PATH": self.bin + os.pathsep + os.environ["PATH"]}
        env.pop("QT_QPA_PLATFORM", None)
        subprocess.run(["sh", LAUNCH, *args], env=env, check=True)
        with open(self.record) as f:
            return f.read().strip()

    def test_stale_markers_are_removed_before_obs_starts(self):
        a, b = self.marker("run_aaaa"), self.marker("run_bbbb")
        self.launch()
        self.assertFalse(os.path.exists(a))
        self.assertFalse(os.path.exists(b))

    def test_markers_are_left_alone_while_obs_is_running(self):
        self.set_running(True)
        a = self.marker("run_aaaa")
        self.launch()
        self.assertTrue(os.path.exists(a))

    def test_other_files_in_the_sentinel_folder_stay(self):
        self.marker("run_aaaa")
        keep = self.marker("something_else")
        self.launch()
        self.assertTrue(os.path.exists(keep))

    def test_obs_runs_under_x11_with_the_given_arguments(self):
        self.assertEqual(self.launch("--startstreaming", "x y"), "xcb|--startstreaming x y")

    def test_a_marker_that_cannot_be_removed_still_starts_obs(self):
        os.makedirs(os.path.join(self.sentinel, "run_dir"))
        self.assertEqual(self.launch(), "xcb|")

    def test_no_sentinel_folder_is_fine(self):
        shutil.rmtree(self.sentinel)
        self.assertEqual(self.launch(), "xcb|")


class Launcher(unittest.TestCase):
    def test_desktop_entry_starts_obs_launch_and_keeps_obs_app_id(self):
        path = os.path.join(ROOT, "kde", "applications", "com.obsproject.Studio.desktop")
        with open(path) as f:
            lines = dict(line.rstrip("\n").split("=", 1) for line in f if "=" in line)
        self.assertEqual(lines["Exec"], "obs-launch")
        self.assertEqual(lines["StartupWMClass"], "obs")


if __name__ == "__main__":
    unittest.main()
