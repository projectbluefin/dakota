#!/usr/bin/env python3
"""Regression coverage for shipped desktop defaults and the preinstall probe."""

import ast
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile
import types
import unittest


ROOT = Path(__file__).resolve().parents[1]
CONDITION = ROOT / "files/service-overrides/flatpak-preinstall.service.d/condition-check.conf"
EXTENSIONS = ROOT / "elements/bluefin/shell-extensions/disable-ext-validator.bst"
NOTIFY_SCRIPT = ROOT / "files/firstboot/dakota-flatpak-preinstall-notify"
_notify_loader = importlib.machinery.SourceFileLoader(
    "dakota_flatpak_preinstall_notify", str(NOTIFY_SCRIPT)
)
notify = importlib.util.module_from_spec(
    importlib.util.spec_from_loader(_notify_loader.name, _notify_loader)
)
_notify_loader.exec_module(notify)


class FlatpakPreinstallTests(unittest.TestCase):
    def run_condition(self, status: int | None) -> tuple[int, list[str]]:
        # Execute the actual unit's condition, not a copy of its implementation.
        commands = [
            line.split("=", 1)[1]
            for line in CONDITION.read_text().splitlines()
            if line.startswith("ExecCondition=")
        ]
        self.assertEqual(len(commands), 1)
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            log = temp / "arguments"
            if status is not None:
                binary = temp / "flatpak"
                binary.write_text(
                    '#!/bin/sh\n'
                    'printf "%s\\n" "$@" > "$PROBE_LOG"\n'
                    '[ "$#" -eq 2 ] && [ "$1" = preinstall ] && '
                    '[ "$2" = --help ] || exit 99\n'
                    # Successful help need not mention an English command name.
                    'printf "Aide disponible\\n"\n'
                    'exit "$PROBE_STATUS"\n'
                )
                binary.chmod(0o755)
            result = subprocess.run(
                shlex.split(commands[0]),
                env={
                    **os.environ,
                    "PATH": str(temp),
                    "PROBE_LOG": str(log),
                    "PROBE_STATUS": str(status),
                },
                capture_output=True,
                text=True,
                check=False,
                timeout=10,
            )
            arguments = log.read_text().splitlines() if log.exists() else []
        return result.returncode, arguments

    def test_supported_preinstall_is_not_skipped(self) -> None:
        status, arguments = self.run_condition(0)
        self.assertEqual(status, 0)
        self.assertEqual(arguments, ["preinstall", "--help"])

    def test_older_flatpak_skips_without_installing(self) -> None:
        status, arguments = self.run_condition(1)
        self.assertEqual(status, 1)
        self.assertEqual(arguments, ["preinstall", "--help"])

    def test_missing_flatpak_does_not_pass(self) -> None:
        status, arguments = self.run_condition(None)
        self.assertNotEqual(status, 0)
        self.assertEqual(arguments, [])

    def test_probe_error_is_not_mistaken_for_success(self) -> None:
        status, _ = self.run_condition(255)
        self.assertEqual(status, 255)

    def test_installer_records_a_preinstall_that_could_not_start(self) -> None:
        # A systemd-run failure must still leave a result, or the final
        # page reads "nothing to say" while the apps are missing.
        daemon = (ROOT / "files/live-iso/installer/daemon.py").read_text()
        start = daemon[daemon.index("def start_flatpak_preinstall():"):daemon.index("\ndef end_users(")]
        self.assertIn("APPS_RESULT", start[start.index("if r.returncode != 0:"):])
        self.assertIn("'failure\\n'", start)


class FakeClock:
    def __init__(self) -> None:
        self.t = 0.0

    def now(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += seconds


class FlatpakPreinstallNotifyTests(unittest.TestCase):
    """The login watcher for the installed system's own preinstall unit.

    The installer announces its transient unit in the live session, and is
    removed on the first real boot, so a restart or power-off part-way
    through leaves this watcher as the only voice.
    """

    def unit(self, load="loaded", active="inactive", sub="dead", result="success", exit_ts=0):
        return notify.Unit(load, active, sub, result, exit_ts)

    def watch(self, states, **kwargs):
        calls = []
        marked = []
        clock = FakeClock()
        sequence = iter(states)
        last = states[-1]

        def read():
            return next(sequence, last)

        outcome = notify.watch(
            read,
            lambda summary, body: calls.append((summary, body)),
            already_announced=kwargs.pop("already_announced", False),
            mark_announced=lambda: marked.append(True),
            sleep=clock.sleep,
            now=clock.now,
            **kwargs,
        )
        return outcome, calls, marked

    def test_logging_in_while_it_runs_announces_start_and_finish(self) -> None:
        running = self.unit(active="active")
        done = self.unit(active="inactive", result="success", exit_ts=10)
        outcome, calls, marked = self.watch([running, running, done])
        self.assertEqual(outcome, "done")
        self.assertEqual(
            calls,
            [notify.TEXT["installing"], notify.TEXT["done"]],
        )
        self.assertEqual(marked, [True])

    def test_already_in_before_login_is_silent_but_marked(self) -> None:
        done = self.unit(active="inactive", result="success", exit_ts=10)
        outcome, calls, marked = self.watch([done])
        self.assertEqual(outcome, "done")
        self.assertEqual(calls, [])
        self.assertEqual(marked, [True])

    def test_a_finished_run_that_remains_active_is_done(self) -> None:
        # The real unit sets RemainAfterExit=true, so success sits at
        # active/exited all boot, not at inactive/dead.
        running = self.unit(active="active", sub="start", result="success", exit_ts=0)
        exited = self.unit(active="active", sub="exited", result="success", exit_ts=10)
        outcome, calls, marked = self.watch([running, exited])
        self.assertEqual(outcome, "done")
        self.assertEqual(calls, [notify.TEXT["installing"], notify.TEXT["done"]])
        self.assertEqual(marked, [True])

    def test_exited_before_login_is_silent_but_marked(self) -> None:
        exited = self.unit(active="active", sub="exited", result="success", exit_ts=10)
        outcome, calls, marked = self.watch([exited])
        self.assertEqual(outcome, "done")
        self.assertEqual(calls, [])
        self.assertEqual(marked, [True])

    def test_failure_before_login_is_announced_once_without_a_marker(self) -> None:
        failed = self.unit(active="failed", result="exit-code", exit_ts=10)
        outcome, calls, marked = self.watch([failed])
        self.assertEqual(outcome, "failed")
        self.assertEqual(calls, [notify.TEXT["failed"]])
        self.assertEqual(marked, [])

    def test_failure_after_logging_in_announces_both(self) -> None:
        running = self.unit(active="active")
        failed = self.unit(active="inactive", result="exit-code", exit_ts=10)
        outcome, calls, marked = self.watch([running, failed])
        self.assertEqual(outcome, "failed")
        self.assertEqual(calls, [notify.TEXT["installing"], notify.TEXT["failed"]])
        self.assertEqual(marked, [])

    def test_masked_unit_on_the_live_iso_says_nothing(self) -> None:
        outcome, calls, marked = self.watch([self.unit(load="masked")])
        self.assertEqual(outcome, "not-available")
        self.assertEqual(calls, [])
        self.assertEqual(marked, [])

    def test_an_announced_user_is_never_watched_again(self) -> None:
        def read():
            raise AssertionError("the unit must not be read")

        outcome = notify.watch(
            read,
            lambda summary, body: self.fail("must not notify"),
            already_announced=True,
            mark_announced=lambda: self.fail("must not mark"),
            sleep=lambda seconds: None,
            now=lambda: 0.0,
        )
        self.assertEqual(outcome, "already-announced")

    def test_a_service_that_never_starts_times_out_silently(self) -> None:
        # Loaded but never run this boot: still queued behind the network,
        # or skipped by its condition. Either way there is nothing to say
        # yet, and waiting forever at every login would be wrong.
        queued = self.unit(active="inactive", result="success", exit_ts=0)
        outcome, calls, marked = self.watch(
            [queued], wait_for_start=10, poll=3
        )
        self.assertEqual(outcome, "did-not-start")
        self.assertEqual(calls, [])
        self.assertEqual(marked, [])

    def test_read_unit_parses_systemctl_show(self) -> None:
        shown = types.SimpleNamespace(
            returncode=0,
            stdout=(
                "LoadState=loaded\n"
                "ActiveState=active\n"
                "SubState=exited\n"
                "Result=success\n"
                "ExecMainExitTimestampMonotonic=12345\n"
            ),
        )
        unit = notify.read_unit(run=lambda *args, **kwargs: shown)
        self.assertEqual(unit, notify.Unit("loaded", "active", "exited", "success", 12345))
        self.assertFalse(unit.running)
        self.assertTrue(unit.ran_this_boot)

    def test_read_unit_is_unavailable_when_systemctl_fails(self) -> None:
        failed = types.SimpleNamespace(returncode=1, stdout="")
        self.assertIsNone(notify.read_unit(run=lambda *args, **kwargs: failed))

    def test_firstboot_element_installs_and_enables_the_notifier(self) -> None:
        element = (ROOT / "elements/bluefin/firstboot-services.bst").read_text()
        self.assertIn(
            'install -Dm755 dakota-flatpak-preinstall-notify '
            '"%{install-root}/usr/bin/dakota-flatpak-preinstall-notify"',
            element,
        )
        self.assertIn(
            'install -Dm644 dakota-flatpak-preinstall-notify.service '
            '"%{install-root}/usr/lib/systemd/user/dakota-flatpak-preinstall-notify.service"',
            element,
        )
        self.assertIn(
            'ln -sf ../dakota-flatpak-preinstall-notify.service '
            '"%{install-root}/usr/lib/systemd/user/default.target.wants/dakota-flatpak-preinstall-notify.service"',
            element,
        )
        service = (ROOT / "files/firstboot/dakota-flatpak-preinstall-notify.service").read_text()
        self.assertIn("ExecStart=/usr/bin/dakota-flatpak-preinstall-notify", service)
        self.assertIn("WantedBy=default.target", service)


class DesktopDefaultsTests(unittest.TestCase):
    def enabled_extensions(self) -> list[str]:
        matches = re.findall(r"^\s*enabled-extensions=(\[.*\])$", EXTENSIONS.read_text(), re.M)
        self.assertEqual(len(matches), 1)
        return ast.literal_eval(matches[0])

    def test_personal_integrations_are_opt_in_with_backends_shipped(self) -> None:
        enabled = self.enabled_extensions()
        for uuid in (
            "syncthing-toggle@rehhouari.github.com",
            "syncthing-toggle@projectbluefin.io",
            "tailscale-gnome-qs@tailscale-qs.github.io",
            "quicksettings-audio-devices-hider@marcinjahn.com",
            "quicksettings-audio-devices-renamer@marcinjahn.com",
            "power-status-color@projectbluefin.io",
        ):
            self.assertNotIn(uuid, enabled)
        self.assertIn("bluefin/syncthing.bst", (ROOT / "elements/bluefin/shell-extensions/syncthing-toggle.bst").read_text())
        self.assertIn("bluefin/tailscale-setup.bst", (ROOT / "elements/bluefin/shell-extensions/tailscale-qs.bst").read_text())
        # Native backends and interactive authorization ship with their controls.
        stack = (ROOT / "elements/bluefin/gnome-shell-extensions.bst").read_text()
        self.assertIn("bluefin/shell-extensions/syncthing-toggle.bst", stack)
        self.assertIn("bluefin/shell-extensions/tailscale-qs.bst", stack)
        self.assertIn("bluefin/tailscale.bst", (ROOT / "elements/bluefin/deps.bst").read_text())

    def test_supported_tiling_and_search_remain_enabled(self) -> None:
        enabled = self.enabled_extensions()
        self.assertNotIn("BudsLink-Companion@maniacx.github.com", enabled)
        self.assertFalse((ROOT / "elements/bluefin/shell-extensions/budslink-companion.bst").exists())
        self.assertFalse((ROOT / "elements/bluefin/flatpak-apps.bst").exists())
        self.assertFalse((ROOT / "files/oci/bluefin-flatpak/preinstall.d/io.github.maniacx.BudsLink.preinstall").exists())
        self.assertIn("tilingshell@ferrarodomenico.com", enabled)
        self.assertIn("fuzzy-application-search@mkhl.codeberg.page", enabled)
        self.assertEqual(len(enabled), len(set(enabled)))
        self.assertNotIn("dakota-desktop-extensions", EXTENSIONS.read_text())
        self.assertFalse((ROOT / "files/desktop-integration").exists())

    def test_vicinae_package_and_keyboard_override_are_removed(self) -> None:
        self.assertFalse((ROOT / "elements/bluefin/vicinae.bst").exists())
        self.assertNotIn("vicinae", (ROOT / "elements/bluefin/deps.bst").read_text())
        keybindings = (ROOT / "files/dconf/06-dakota-keybindings").read_text()
        self.assertNotIn("vicinae", keybindings.lower())
        self.assertNotIn("switch-input-source=", keybindings)
        self.assertIn("command='/usr/bin/xdg-terminal-exec'", keybindings)


@unittest.skipUnless(shutil.which("jq"), "jq is required to exercise the BST metadata guard")
class TilingCompatibilityTests(unittest.TestCase):
    def check_metadata(
        self, versions: list[str], uuid: str = "tilingshell@ferrarodomenico.com"
    ) -> int:
        element = ROOT / "elements/bluefin/shell-extensions/tilingshell.bst"
        commands = [
            line.strip() for line in element.read_text().splitlines()
            if line.strip().startswith("jq -e ")
        ]
        self.assertEqual(len(commands), 1)
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "metadata.json").write_text(
                json.dumps({"uuid": uuid, "shell-version": versions})
            )
            result = subprocess.run(
                ["/bin/sh", "-c", commands[0]],
                cwd=directory,
                capture_output=True,
                text=True,
                check=False,
                timeout=10,
            )
        return result.returncode

    def test_shell_51_package_is_accepted(self) -> None:
        self.assertEqual(self.check_metadata(["45", "46", "47", "48", "49", "50", "51"]), 0)

    def test_old_shell_50_package_is_rejected(self) -> None:
        self.assertNotEqual(self.check_metadata(["45", "46", "47", "48", "49", "50"]), 0)

    def test_wrong_extension_is_rejected(self) -> None:
        self.assertNotEqual(self.check_metadata(["51"], uuid="wrong@example.com"), 0)


if __name__ == "__main__":
    unittest.main()
