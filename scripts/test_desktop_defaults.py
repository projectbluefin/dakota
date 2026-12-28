#!/usr/bin/env python3
"""Regression coverage for shipped desktop defaults and the preinstall probe."""

import ast
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
CONDITION = ROOT / "files/service-overrides/flatpak-preinstall.service.d/condition-check.conf"
EXTENSIONS = ROOT / "elements/bluefin/shell-extensions/disable-ext-validator.bst"
GNOME_SOFTWARE_SHIM = ROOT / "files/gnome-software-shim/gnome-software"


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

    def test_dconf_defaults_do_not_leak_into_custom_command_menu(self) -> None:
        custom_command = (ROOT / "elements/bluefin/shell-extensions/custom-command-menu.bst").read_text()
        self.assertIn("directory: src", custom_command)
        self.assertIn("directory: dconf", custom_command)
        self.assertIn('cp -R src/* "%{install-root}/usr/share/gnome-shell/extensions/${_uuid}/"', custom_command)
        self.assertNotIn("cp -R ./*", custom_command)
        for keyfile in sorted((ROOT / "files/dconf").iterdir()):
            if keyfile.is_file():
                self.assertIn(f"install -Dm644 dconf/{keyfile.name}", custom_command)
                self.assertIn(f"%{{sysconfdir}}/dconf/db/distro.d/{keyfile.name}", custom_command)


class LocalBinDefaultsTests(unittest.TestCase):
    """Regression coverage for #2005: local bin paths exist on fresh installs."""

    COMMON = ROOT / "elements/bluefin/common.bst"

    def test_skel_and_usr_local_bin_are_created(self) -> None:
        common = self.COMMON.read_text()
        self.assertIn('install -d -m 0755 "%{install-root}%{sysconfdir}/skel/.local/bin"', common)
        self.assertIn("bluefin-usr-local.conf", common)
        self.assertIn("d /usr/local/bin 0755 root root -", common)


class WallpaperRotationTests(unittest.TestCase):
    """Regression coverage for #2214: only common's rotator owns rotation."""

    COMMON = ROOT / "elements/bluefin/common.bst"

    def test_common_rotator_is_the_only_mechanism(self) -> None:
        common = self.COMMON.read_text()
        self.assertNotIn("current-bluefin.xml", common)
        self.assertNotIn("bluefin-wallpaper-month", common)
        self.assertNotIn("files/wallpaper-month", common)
        self.assertFalse((ROOT / "files/wallpaper-month").exists())


@unittest.skipUnless(shutil.which("jq"), "jq is required to exercise the BST metadata guard")
class NautilusTerminalTests(unittest.TestCase):
    """Regression coverage for #2237: one neutral terminal action in Nautilus."""

    GHOSTTY = ROOT / "elements/bluefin/ghostty.bst"

    def test_ghostty_nautilus_extension_is_dropped(self) -> None:
        ghostty = self.GHOSTTY.read_text()
        self.assertIn(
            'rm -f "%{install-root}%{datadir}/nautilus-python/extensions/ghostty.py"',
            ghostty,
        )
        # The org.gnome.Console shim must remain so "Open in Terminal" still
        # launches Ghostty.
        self.assertIn('dakota-console-shim "%{install-root}%{libexecdir}/dakota-console-shim"', ghostty)
        self.assertIn("org.gnome.Console.service", ghostty)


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


class GnomeSoftwareShimTests(unittest.TestCase):
    def run_shim(
        self, args: list[str], *, installed: bool = True
    ) -> tuple[subprocess.CompletedProcess[str], list[list[str]]]:
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            log = temp / "calls"
            flatpak = temp / "flatpak"
            flatpak.write_text(
                '#!/bin/sh\n'
                'printf "%s\\0" "$@" >> "$FAKE_LOG"\n'
                'printf "\\n" >> "$FAKE_LOG"\n'
                'if [ "${1:-}" = info ]; then\n'
                '    exit "$INFO_STATUS"\n'
                'fi\n'
                'exit 0\n'
            )
            flatpak.chmod(0o755)
            result = subprocess.run(
                [str(GNOME_SOFTWARE_SHIM), *args],
                env={
                    **os.environ,
                    "PATH": str(temp),
                    "FAKE_LOG": str(log),
                    "INFO_STATUS": "0" if installed else "1",
                },
                capture_output=True,
                text=True,
                check=False,
                timeout=10,
            )
            calls: list[list[str]] = []
            if log.exists():
                for line in log.read_bytes().splitlines():
                    calls.append([part.decode() for part in line.split(b"\0") if part])
        return result, calls

    def test_search_normalizes_scheme_and_mime_types(self) -> None:
        for arg, expected in (
            ("--search=x-scheme-handler/ftp", "ftp"),
            ("--search=application/x-krita", "krita"),
            ("--search=application/pdf", "pdf"),
        ):
            with self.subTest(arg=arg):
                result, calls = self.run_shim([arg])
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(
                    calls,
                    [
                        ["info", "io.github.kolunmi.Bazaar"],
                        [
                            "run",
                            "--command=bazaar-daemon",
                            "io.github.kolunmi.Bazaar",
                            f"--search-for={expected}",
                        ],
                    ],
                )

    def test_overview_and_no_args_open_bazaar_without_search(self) -> None:
        for args in (["--mode=overview"], []):
            with self.subTest(args=args):
                result, calls = self.run_shim(args)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(
                    calls,
                    [
                        ["info", "io.github.kolunmi.Bazaar"],
                        ["run", "--command=bazaar-daemon", "io.github.kolunmi.Bazaar"],
                    ],
                )

    def test_missing_bazaar_exits_nonzero_without_running(self) -> None:
        result, calls = self.run_shim(["--search=x-scheme-handler/ftp"], installed=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("io.github.kolunmi.Bazaar", result.stderr)
        self.assertEqual(calls, [["info", "io.github.kolunmi.Bazaar"]])

    def test_deps_includes_shim_element(self) -> None:
        deps = (ROOT / "elements/bluefin/deps.bst").read_text()
        self.assertIn("bluefin/gnome-software-shim.bst", deps)


if __name__ == "__main__":
    unittest.main()
