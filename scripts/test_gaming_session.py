"""Tests for the Gaming Mode backends in files/gaming-session/.

The scripts are run for real with every command they call replaced by a stub
on PATH, so none of the tests needs root, GDM, polkit, Steam or a network.
"""
from __future__ import annotations

import os
import re
import stat
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "files" / "gaming-session"
ACTION_ID = "io.projectbluefin.dakota.session-switch"
HELPER = "/usr/libexec/dakota-session-switch"

# Each stub appends "name arg arg ..." to $STUB_LOG, prints $STUB_<NAME>_OUT
# if set, and exits with $STUB_<NAME>_RC (default 0).
STUB = """#!/usr/bin/bash
name=$(basename "$0")
echo "$name $*" >> "$STUB_LOG"
key=$(echo "$name" | tr 'a-z-' 'A-Z_')
out="STUB_${key}_OUT"
rc="STUB_${key}_RC"
[ -n "${!out:-}" ] && printf '%s\\n' "${!out}"
# Drain stdin so a writer upstream never sees a closed pipe. Tests run with
# stdin on /dev/null, so this returns at once when nothing is piped in.
[ -t 0 ] || cat >/dev/null
exit "${!rc:-0}"
"""


class ScriptCase(unittest.TestCase):
    stubs: tuple[str, ...] = ()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.bin = Path(tmp.name) / "bin"
        self.bin.mkdir()
        self.log = Path(tmp.name) / "log"
        self.log.touch()
        for name in self.stubs:
            stub = self.bin / name
            stub.write_text(STUB)
            stub.chmod(stub.stat().st_mode | stat.S_IXUSR)

    def run_script(self, script: str, *args: str, **env: str):
        full_env = {
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "STUB_LOG": str(self.log),
            **env,
        }
        return subprocess.run(
            ["bash", str(SRC / script), *args],
            env=full_env, stdin=subprocess.DEVNULL, capture_output=True,
            text=True, timeout=30,
        )

    def calls(self) -> list[str]:
        return self.log.read_text().splitlines()


class SessionSelect(ScriptCase):
    stubs = ("pkexec", "busctl", "steam", "gnome-session-quit")

    def test_steam_desktop_request_switches_to_gnome_and_ends_game_mode(self):
        for arg in ("plasma", "plasma-wayland-persistent", "desktop"):
            with self.subTest(arg=arg):
                self.log.write_text("")
                result = self.run_script(
                    "os-session-select", arg, XDG_CURRENT_DESKTOP="gamescope")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.calls(), [
                    f"pkexec --disable-internal-agent {HELPER} gnome",
                    "steam -shutdown",
                ])

    def test_launcher_switches_to_game_mode_and_logs_out_of_gnome(self):
        result = self.run_script(
            "os-session-select", "gamescope", XDG_CURRENT_DESKTOP="GNOME")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls(), [
            f"pkexec --disable-internal-agent {HELPER} gamescope-session-steam",
            "gnome-session-quit --logout --no-prompt",
        ])

    def test_refused_switch_still_ends_the_session(self):
        # Not opted in: pkexec refuses, busctl preselects the session, and the user lands at the greeter.
        result = self.run_script(
            "os-session-select", "plasma",
            XDG_CURRENT_DESKTOP="gamescope", STUB_PKEXEC_RC="127")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls(), [
            f"pkexec --disable-internal-agent {HELPER} gnome",
            f"busctl call org.freedesktop.Accounts /org/freedesktop/Accounts/User{os.getuid()} org.freedesktop.Accounts.User SetSession s gnome",
            "steam -shutdown",
        ])
        self.assertIn("not enabled", result.stderr)

    def test_already_in_the_requested_session_does_nothing(self):
        result = self.run_script(
            "os-session-select", "gamescope", XDG_CURRENT_DESKTOP="gamescope")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(self.calls(), [])

    def test_unknown_session_is_rejected_before_anything_runs(self):
        result = self.run_script(
            "os-session-select", "kde; reboot", XDG_CURRENT_DESKTOP="gamescope")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.calls(), [])


class SessionSwitchHelper(ScriptCase):
    def test_only_the_two_sessions_are_accepted(self):
        for args in ([], ["plasma"], ["gnome", "extra"], ["../gnome"],
                     ["--cleanup"], ["--cleanup", "abc", "1"]):
            with self.subTest(args=args):
                result = self.run_script("dakota-session-switch", *args)
                self.assertEqual(result.returncode, 2, result.stderr)

    @unittest.skipIf(os.geteuid() == 0, "needs an unprivileged user")
    def test_refuses_to_run_outside_pkexec(self):
        for args in (["gnome"], ["gamescope-session-steam"],
                     ["--cleanup", "1000", "3"]):
            with self.subTest(args=args):
                result = self.run_script(
                    "dakota-session-switch", *args, PKEXEC_UID="1000")
                self.assertEqual(result.returncode, 1, result.stderr)

    def test_user_is_never_taken_from_an_argument(self):
        text = (SRC / "dakota-session-switch").read_text()
        self.assertIn('uid="$PKEXEC_UID"', text)
        self.assertIn('user=$(id -nu "$uid")', text)

    def test_gdm_gets_all_four_keys(self):
        # GDM refuses a timed login unless AutomaticLogin names the same user.
        text = (SRC / "dakota-session-switch").read_text()
        for key in ("AutomaticLoginEnable=true", "AutomaticLogin=$user",
                    "TimedLoginEnable=true", "TimedLogin=$user",
                    "TimedLoginDelay=0"):
            self.assertIn(key, text)


class OsUpdate(ScriptCase):
    stubs = ("bootc", "uupd", "systemd-cat")
    NOT_STAGED = '{"status": {"staged": null, "booted": {}}}'
    STAGED = '{"status": {"staged": {"image": {}}, "booted": {}}}'

    def test_check_reports_an_available_update(self):
        result = self.run_script(
            "os-update", "check", STUB_BOOTC_OUT=self.NOT_STAGED)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("uupd update-check", self.calls())

    def test_check_reports_nothing_when_up_to_date(self):
        result = self.run_script(
            "os-update", "check",
            STUB_BOOTC_OUT=self.NOT_STAGED, STUB_UUPD_RC="77")
        self.assertEqual(result.returncode, 7)

    def test_check_reports_nothing_once_an_update_is_staged(self):
        result = self.run_script(
            "os-update", "check", STUB_BOOTC_OUT=self.STAGED)
        self.assertEqual(result.returncode, 7)
        self.assertNotIn("uupd update-check", self.calls())

    def test_check_fails_closed_when_bootc_gives_no_status(self):
        result = self.run_script(
            "os-update", "check", STUB_BOOTC_OUT="", STUB_UUPD_RC="1")
        self.assertEqual(result.returncode, 7)

    def test_update_prints_each_percentage_once(self):
        lines = "\n".join([
            '{"time":"t","level":"INFO","msg":"Updating","title":"System","overall":12.5}',
            '{"time":"t","level":"INFO","msg":"Updating","title":"System","overall":12.9}',
            '{"time":"t","level":"DEBUG","msg":"something else","overall":99}',
            '{"time":"t","level":"INFO","msg":"Updating","overall":40}',
            "not json at all",
        ])
        result = self.run_script("os-update", "update", STUB_UUPD_OUT=lines)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.split(), ["12%", "40%"])
        call = next(c for c in self.calls() if c.startswith("uupd "))
        for flag in ("--json", "--disable-module-flatpak",
                     "--disable-module-brew", "--disable-module-distrobox"):
            self.assertIn(flag, call)

    def test_update_failure_exits_7(self):
        result = self.run_script("os-update", "update", STUB_UUPD_RC="1")
        self.assertEqual(result.returncode, 7)

    def test_no_argument_means_update(self):
        result = self.run_script("os-update")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(any(c.startswith("uupd --hw-check") for c in self.calls()))

    def test_unknown_action_exits_7(self):
        result = self.run_script("os-update", "rollback")
        self.assertEqual(result.returncode, 7)
        self.assertEqual(self.calls(), [])


class Policy(unittest.TestCase):
    def setUp(self):
        tree = ET.parse(SRC / f"{ACTION_ID}.policy")
        (self.action,) = tree.getroot().findall("action")

    def test_action_is_refused_for_everyone_by_default(self):
        self.assertEqual(self.action.get("id"), ACTION_ID)
        defaults = {d.tag: d.text for d in self.action.find("defaults")}
        self.assertEqual(defaults, {
            "allow_any": "no", "allow_inactive": "no", "allow_active": "no"})

    def test_action_is_bound_to_the_helper(self):
        (annotate,) = self.action.findall("annotate")
        self.assertEqual(annotate.get("key"), "org.freedesktop.policykit.exec.path")
        self.assertEqual(annotate.text, HELPER)

    def test_ujust_opt_in_names_the_same_action(self):
        recipes = (ROOT / "files/just-overrides/default.just").read_text()
        recipe = recipes[recipes.index("toggle-session-switch:"):]
        recipe = recipe[:recipe.index("\n\n# ")]
        self.assertIn(f'action.id == "{ACTION_ID}"', recipe)
        self.assertRegex(recipe, r"subject\.local && subject\.active")
        self.assertIn("/etc/polkit-1/rules.d/", recipe)

    def test_element_installs_every_file_where_steam_looks(self):
        element = (ROOT / "elements/gaming/session-integration.bst").read_text()
        for path in ("/usr/libexec/ogc/os-update", "/usr/libexec/os-session-select",
                     HELPER):
            self.assertIn(path, element)
        for name in os.listdir(SRC):
            self.assertIn(name, element, f"{name} is not installed by the element")
        self.assertFalse(re.search(r"__pycache__", element))


if __name__ == "__main__":
    unittest.main()
