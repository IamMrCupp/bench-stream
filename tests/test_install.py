#!/usr/bin/env python3
"""Tests for install.sh and the files it installs. Run: python3 tests/test_install.py

The user part runs against a throwaway HOME, with stand-ins for systemctl and
kbuildsycoca6 on PATH, so it never touches the real user's files or services.
The system part writes to /usr and /etc, so it runs on GitHub-hosted runners only.
"""
import configparser, os, shutil, stat, subprocess, sys, tempfile, unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
INSTALL = os.path.join(ROOT, "install.sh")
DROPIN = "50-portal-no-rt.conf"
NMCONN = "bench-thermal-camera.nmconnection"
NMCONN_SRC = os.path.join(ROOT, "networkmanager", "system-connections", NMCONN)
NMCONN_DST = os.path.join("/usr/lib/NetworkManager/system-connections", NMCONN)
CAMERA_MAC = "06:07:9B:E3:89:B2"


class UserInstall(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.bin = tempfile.mkdtemp()
        self.calls = os.path.join(self.bin, "calls")
        for tool in ("systemctl", "kbuildsycoca6", "kwriteconfig6", "qdbus6", "udevadm"):
            path = os.path.join(self.bin, tool)
            with open(path, "w") as f:
                f.write(f'#!/bin/sh\necho "{tool} $*" >> "{self.calls}"\n')
            os.chmod(path, 0o755)
        # No sudo here: --diff must not compare through the real one.
        with open(os.path.join(self.bin, "sudo"), "w") as f:
            f.write("#!/bin/sh\nexit 1\n")
        os.chmod(os.path.join(self.bin, "sudo"), 0o755)
        self.env = {**os.environ, "HOME": self.home, "PATH": self.bin + os.pathsep + os.environ["PATH"]}

    def tearDown(self):
        shutil.rmtree(self.home)
        shutil.rmtree(self.bin)

    def run_install(self, *args):
        return subprocess.run(["sh", INSTALL, *args], env=self.env, capture_output=True, text=True, check=True).stdout

    def test_portal_dropin_goes_where_pipewire_reads_client_config(self):
        self.run_install()
        dst = os.path.join(self.home, ".config", "pipewire", "client.conf.d", DROPIN)
        with open(dst) as got, open(os.path.join(ROOT, "pipewire", "client.conf.d", DROPIN)) as want:
            self.assertEqual(got.read(), want.read())
        self.assertEqual(stat.S_IMODE(os.stat(dst).st_mode), 0o644)

    def test_diff_lists_the_dropin_until_installed(self):
        dst = os.path.join(self.home, ".config", "pipewire", "client.conf.d", DROPIN)
        self.assertIn(f"not installed: {dst}", self.run_install("--diff"))
        self.run_install()
        self.assertNotIn(dst, self.run_install("--diff"))

    def test_diff_lists_the_camera_profile_until_installed(self):
        if os.path.exists(NMCONN_DST):
            self.skipTest("this machine already has the camera profile")
        self.assertIn(f"not installed: {NMCONN_DST}", self.run_install("--diff"))

    def test_diff_names_a_file_it_cannot_read_when_sudo_needs_a_password(self):
        # The NetworkManager profile is root-only once installed; --diff runs as yourself.
        self.run_install()
        dst = os.path.join(self.home, ".config", "pipewire", "client.conf.d", DROPIN)
        os.chmod(dst, 0)
        out = self.run_install("--diff")
        self.assertIn(f"root only:     {dst}", out)
        self.assertNotIn(f"differs:       {dst}", out)

    def test_obs_launcher_and_its_script_are_installed(self):
        self.run_install()
        script = os.path.join(self.home, ".local", "bin", "obs-launch")
        entry = os.path.join(self.home, ".local", "share", "applications", "com.obsproject.Studio.desktop")
        self.assertEqual(stat.S_IMODE(os.stat(script).st_mode), 0o755)
        self.assertEqual(stat.S_IMODE(os.stat(entry).st_mode), 0o644)

    def test_install_never_starts_or_restarts_anything(self):
        self.run_install()
        with open(self.calls) as f:
            calls = [line for line in f.read().split("\n") if line]
        # The only systemd call is the reload; the KDE app list rebuild is the only other tool.
        self.assertEqual([c for c in calls if c.startswith("systemctl")], ["systemctl --user daemon-reload"])
        self.assertEqual([c for c in calls if not c.startswith(("systemctl", "kbuildsycoca6"))], [])


class PortalDropin(unittest.TestCase):
    def test_rule_matches_only_the_portal_and_turns_module_rt_off(self):
        with open(os.path.join(ROOT, "pipewire", "client.conf.d", DROPIN)) as f:
            rules = [line.strip() for line in f if line.strip() and not line.lstrip().startswith("#")]
        text = " ".join(rules)
        self.assertTrue(text.startswith("context.properties.rules"), text)
        self.assertIn('matches = [ { application.process.binary = "xdg-desktop-portal" } ]', text)
        self.assertIn("update-props = { module.rt = false }", text)


class CameraProfile(unittest.TestCase):
    def setUp(self):
        self.kf = configparser.ConfigParser(interpolation=None)
        self.kf.optionxform = str
        self.kf.read(NMCONN_SRC)

    def test_matches_the_camera_by_mac_not_interface_name(self):
        self.assertEqual(self.kf["connection"]["type"], "ethernet")
        self.assertEqual(self.kf["ethernet"]["mac-address"].upper(), CAMERA_MAC)
        self.assertNotIn("interface-name", self.kf["connection"])

    def test_fixed_address_with_no_gateway_route_or_dns(self):
        v4 = self.kf["ipv4"]
        self.assertEqual(v4["method"], "manual")
        self.assertEqual(v4["address1"], "192.168.17.2/24")  # no ",gateway" after it
        self.assertNotIn("gateway", v4)
        self.assertNotIn("dns", v4)
        self.assertEqual(v4["never-default"], "true")
        self.assertEqual(v4["ignore-auto-dns"], "true")
        self.assertNotEqual(self.kf["ipv6"]["method"], "auto")  # no router solicitation either

    def test_outranks_the_auto_made_profile(self):
        # NetworkManager's auto-made "Wired connection N" profiles sit at -999.
        self.assertGreater(int(self.kf["connection"]["autoconnect-priority"]), -999)


NMCLI = r"""#!/bin/sh
echo "nmcli $*" >> "$CALLS"
case "$*" in
"-t -f UUID,TYPE connection show")
    echo "c2b71737-0755-4498-889b-308bd0f513c0:802-3-ethernet"
    echo "3c290c55-6222-39d7-b33f-fc9d2282e17d:802-3-ethernet"
    echo "11111111-1111-1111-1111-111111111111:802-3-ethernet"
    echo "22222222-2222-2222-2222-222222222222:802-3-ethernet"
    echo "33333333-3333-3333-3333-333333333333:802-11-wireless" ;;
"-g connection.interface-name,802-3-ethernet.mac-address connection show c2b71737-0755-4498-889b-308bd0f513c0")
    printf '\n06\\:07\\:9B\\:E3\\:89\\:B2\n' ;;
"-g connection.interface-name,802-3-ethernet.mac-address connection show 3c290c55-6222-39d7-b33f-fc9d2282e17d")
    printf 'enx06079be389b2\n\n' ;;
"-g connection.interface-name,802-3-ethernet.mac-address connection show 11111111-1111-1111-1111-111111111111")
    printf 'enp4s0\n\n' ;;
"-g connection.interface-name,802-3-ethernet.mac-address connection show 22222222-2222-2222-2222-222222222222")
    printf '\n06\\:07\\:9B\\:E3\\:89\\:B2\n' ;;
"-g connection.id connection show 3c290c55-6222-39d7-b33f-fc9d2282e17d") echo "Wired connection 2" ;;
"-g connection.id connection show 22222222-2222-2222-2222-222222222222") echo "camera by mac" ;;
"-t -f UUID,FILENAME connection show")
    [ -z "$NM_FROM" ] || echo "c2b71737-0755-4498-889b-308bd0f513c0:$NM_FROM"
    echo "3c290c55-6222-39d7-b33f-fc9d2282e17d:/run/NetworkManager/system-connections/netplan-NM-3c290c55.nmconnection" ;;
esac
"""


@unittest.skipUnless(
    os.environ.get("GITHUB_ACTIONS") == "true" and os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted",
    "installs into /usr and /etc: GitHub-hosted runners only")
class SystemInstall(unittest.TestCase):
    """Runs the real --system part under sudo, with stand-ins for nmcli and udevadm."""

    def setUp(self):
        if os.path.exists(NMCONN_DST):
            self.skipTest("this machine already has the camera profile")
        self.bin = tempfile.mkdtemp()
        self.addCleanup(subprocess.run, ["sudo", "-n", "rm", "-rf", self.bin], check=True)
        self.addCleanup(subprocess.run, ["sudo", "-n", "rm", "-f", NMCONN_DST], check=True)
        self.calls = os.path.join(self.bin, "calls")
        for tool, body in (("nmcli", NMCLI), ("udevadm", '#!/bin/sh\necho "udevadm $*" >> "$CALLS"\n')):
            with open(os.path.join(self.bin, tool), "w") as f:
                f.write(body)
            os.chmod(os.path.join(self.bin, tool), 0o755)

    def run_system(self, nm_from=NMCONN_DST):
        return subprocess.run(
            ["sudo", "-n", "env", f"PATH={self.bin}{os.pathsep}{os.environ['PATH']}", f"CALLS={self.calls}",
             f"NM_FROM={nm_from}", "sh", INSTALL, "--system"],
            capture_output=True, text=True, check=True)

    def nmcli_calls(self):
        with open(self.calls) as f:
            return [line for line in f.read().split("\n") if line.startswith("nmcli")]

    def test_profile_is_root_only_or_networkmanager_ignores_it(self):
        self.run_system()
        st = os.stat(NMCONN_DST)
        self.assertEqual((st.st_uid, stat.S_IMODE(st.st_mode)), (0, 0o600))
        got = subprocess.run(["sudo", "-n", "cat", NMCONN_DST], capture_output=True, text=True, check=True).stdout
        with open(NMCONN_SRC) as want:
            self.assertEqual(got, want.read())

    def test_reloads_networkmanager_but_never_brings_a_link_up_or_deletes_a_profile(self):
        self.run_system()
        calls = self.nmcli_calls()
        self.assertIn("nmcli connection reload", calls)
        for verb in (" up ", " down ", " delete ", " modify ", " mod "):
            self.assertEqual([c for c in calls if verb in c + " "], [], verb)

    def test_names_other_profiles_on_the_camera_link_and_how_to_remove_them(self):
        out = self.run_system().stdout
        self.assertIn("'Wired connection 2' (3c290c55-6222-39d7-b33f-fc9d2282e17d) is bound to the same link", out)
        self.assertIn("nmcli connection delete 3c290c55-6222-39d7-b33f-fc9d2282e17d", out)
        self.assertIn("'camera by mac' (22222222-2222-2222-2222-222222222222)", out)
        self.assertNotIn("c2b71737-0755-4498-889b-308bd0f513c0", out)  # the shipped profile itself
        self.assertNotIn("11111111", out)  # another wired link
        self.assertIn("nmcli connection up bench-thermal-camera", out)

    def test_says_so_when_networkmanager_did_not_load_the_profile(self):
        # reload exits 0 even when NetworkManager skips a file (bad permissions, a tombstone).
        got = self.run_system(nm_from="")
        self.assertIn("NetworkManager didn't load bench-thermal-camera", got.stderr)
        self.assertIn("/etc/NetworkManager/system-connections/c2b71737-0755-4498-889b-308bd0f513c0.nmmeta", got.stderr)
        self.assertNotIn("nmcli connection up", got.stdout)
        self.assertNotIn("nmcli connection delete", got.stdout)

    def test_says_so_when_an_nmcli_copy_hides_the_installed_profile(self):
        hidden = "/run/NetworkManager/system-connections/netplan-NM-c2b71737-0755-4498-889b-308bd0f513c0.nmconnection"
        got = self.run_system(nm_from=hidden)
        self.assertIn(f"bench-thermal-camera is loaded from {hidden}, which hides the installed one", got.stderr)
        self.assertNotIn("nmcli connection up", got.stdout)

    def test_diff_compares_the_root_only_profile_through_sudo(self):
        # As the runner's own user, whose sudo needs no password.
        self.run_system()
        diff = lambda: subprocess.run(["sh", INSTALL, "--diff"], capture_output=True, text=True, check=True).stdout
        self.assertNotIn(NMCONN_DST, diff())
        subprocess.run(["sudo", "-n", "sh", "-c", f"echo '# changed by hand' >> {NMCONN_DST}"], check=True)
        out = diff()
        self.assertIn(f"differs:       {NMCONN_DST}", out)
        self.assertIn("-# changed by hand", out)


if __name__ == "__main__":
    if os.geteuid() == 0:
        sys.exit("run as a normal user: install.sh refuses root for the user part")
    unittest.main()
