#!/usr/bin/env python3
"""Regression coverage for #1924's serial boot contract and boot-test gate."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
CONTRACT = ROOT / "files/boot-contract/dakota-boot-contract"
JUSTFILE = ROOT / "Justfile"
BUILD = ROOT / ".github/workflows/build.yml"


class BootContractScriptTests(unittest.TestCase):
    def run_contract(self, *, fail_unit: str = "", fail_bootc: bool = False,
                     zram: bool = False, early_error: bool = False) -> tuple[int, str]:
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            serial = temp / "serial"
            serial.touch()
            bin_dir = temp / "bin"
            bin_dir.mkdir()
            systemctl = bin_dir / "systemctl"
            systemctl.write_text(
                '#!/bin/sh\n'
                'if [ "$1" = is-active ] && [ "$3" = "' + fail_unit + '" ]; then exit 3; fi\n'
                'exit 0\n'
            )
            systemctl.chmod(0o755)
            bootc = bin_dir / "bootc"
            bootc.write_text('#!/bin/sh\n' + ('exit 1\n' if fail_bootc else 'exit 0\n'))
            bootc.chmod(0o755)
            if zram:
                (temp / "zram0").touch()
            script = CONTRACT.read_text()
            if early_error:
                script = script.replace(
                    "for unit in multi-user.target graphical.target gdm; do",
                    "false\nfor unit in multi-user.target graphical.target gdm; do",
                    1,
                )
            script_path = temp / "contract"
            script_path.write_text(script)
            script_path.chmod(0o755)
            result = subprocess.run(
                [str(script_path)],
                env={
                    **os.environ,
                    "PATH": f"{bin_dir}:{os.environ.get('PATH', '')}",
                    "DAKOTA_BOOT_CONTRACT_SERIAL": str(serial),
                    "DAKOTA_TEST_ZRAM_DEVICE": str(temp / "zram0"),
                },
                capture_output=True,
                text=True,
                check=False,
                timeout=10,
            )
            # Let the script refer to a test-controlled zram path without /sys writes.
            return result.returncode, serial.read_text()

    def test_healthy_boot_writes_ok_marker(self) -> None:
        status, serial = self.run_contract()
        self.assertEqual(status, 0)
        self.assertEqual(serial.strip(), "DAKOTA_BOOT_CONTRACT_OK")

    def test_inactive_unit_writes_fail_marker(self) -> None:
        status, serial = self.run_contract(fail_unit="gdm")
        self.assertNotEqual(status, 0)
        self.assertIn("DAKOTA_BOOT_CONTRACT_FAIL: gdm is not active", serial)

    def test_failed_bootc_status_writes_fail_marker(self) -> None:
        status, serial = self.run_contract(fail_bootc=True)
        self.assertNotEqual(status, 0)
        self.assertIn("DAKOTA_BOOT_CONTRACT_FAIL: bootc status failed", serial)

    def test_zram_device_writes_fail_marker(self) -> None:
        status, serial = self.run_contract(zram=True)
        self.assertNotEqual(status, 0)
        self.assertIn("DAKOTA_BOOT_CONTRACT_FAIL: unexpected zram device", serial)

    def test_early_error_trap_writes_fail_marker(self) -> None:
        status, serial = self.run_contract(early_error=True)
        self.assertNotEqual(status, 0)
        self.assertIn("DAKOTA_BOOT_CONTRACT_FAIL: unexpected exit", serial)


class BootTestGateTests(unittest.TestCase):
    def test_just_boot_test_fails_closed_without_kvm(self) -> None:
        recipe = JUSTFILE.read_text()
        body = recipe.split("boot-test: _ensure-bcvk\n", 1)[1].split("\n# ── SBOM", 1)[0]
        self.assertIn("[ ! -e /dev/kvm ]", body)
        self.assertNotIn("SKIP", body)
        self.assertIn("--karg dakota.boot_contract=1", body)
        self.assertIn("systemd.journald.forward_to_console=1", body)
        for token in (
            "DAKOTA_BOOT_CONTRACT_OK",
            "DAKOTA_BOOT_CONTRACT_FAIL",
            "Entering emergency mode",
            "Kernel panic",
            "Dracut Emergency Shell",
            "serial.log",
        ):
            self.assertIn(token, body)

    def test_build_workflow_boots_every_pr_image(self) -> None:
        build = BUILD.read_text()
        job = build.split("  boot-test:\n", 1)[1].split("  pr-comment:\n", 1)[0]
        for image in ("dakota", "dakota-nvidia", "dakota-gaming", "dakota-nvidia-gaming"):
            self.assertIn(f"image: {image}", job)
        self.assertIn("scripts/pr_test.py prepare", job)
        self.assertIn("virtiofsd", job)
        self.assertIn('just image_name="$IMAGE" image_tag="$PR_TAG" boot-test', job)
        self.assertIn("boot-test-serial-${{ matrix.image }}", job)
        self.assertIn("needs: pr-image\n", build.split("  boot-test:\n", 1)[1][:200])

    def test_boot_contract_unit_avoids_serial_getty_cycle(self) -> None:
        unit = (ROOT / "files/boot-contract/dakota-boot-contract.service").read_text()
        self.assertNotIn("Before=serial-getty@ttyS0.service", unit)
        self.assertIn("WantedBy=graphical.target", unit)
        bst = (ROOT / "elements/bluefin/boot-contract.bst").read_text()
        self.assertIn("graphical.target.wants/dakota-boot-contract.service", bst)


if __name__ == "__main__":
    unittest.main()
