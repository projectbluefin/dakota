#!/usr/bin/env python3
"""Regression coverage for #1926's installed bootc lifecycle validator."""

import json
from pathlib import Path
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import bootc_lifecycle as lifecycle  # noqa: E402
import installed_lifecycle as harness  # noqa: E402


BASE = "sha256:" + "a" * 64
CANDIDATE = "sha256:" + "b" * 64
REPO = "ghcr.io/projectbluefin/dakota"


def status(booted: str, staged: str | None = None, rollback: str | None = None,
           booted_verity: str = "1" * 64, staged_verity: str = "2" * 64,
           rollback_verity: str = "3" * 64) -> dict:
    def entry(digest: str, verity: str) -> dict:
        return {"image": {"image": {"image": REPO}, "imageDigest": digest},
                "composefs": {"verity": verity}}
    return {"status": {
        "booted": entry(booted, booted_verity),
        "staged": entry(staged, staged_verity) if staged else None,
        "rollback": entry(rollback, rollback_verity) if rollback else None,
    }}


def bls_listing(*entries: tuple[str, str]) -> str:
    blocks = []
    for filename, verity in entries:
        blocks.append(
            f"=== ENTRY {filename} ===\n"
            "title Dakota\n"
            "linux /EFI/Linux/bootc.conf\n"
            "initrd /EFI/Linux/initrd.img\n"
            f"options rw composefs={verity}\n"
            "=== END ===\n"
        )
    return "\n".join(blocks)


class PhaseTransitionTests(unittest.TestCase):
    def test_baseline_requires_booted_digest(self) -> None:
        self.assertTrue(lifecycle.validate_phase_transition("baseline", status(BASE), BASE)[0])
        self.assertFalse(lifecycle.validate_phase_transition("baseline", status(""))[0])

    def test_staged_accepts_candidate_and_rejects_baseline(self) -> None:
        staged = status(BASE, CANDIDATE)
        ok, _ = lifecycle.validate_phase_transition(
            "staged", staged, BASE, CANDIDATE, f"{REPO}@{CANDIDATE}")
        self.assertTrue(ok)
        # Booted must not change before the reboot.
        self.assertFalse(lifecycle.validate_phase_transition(
            "staged", status(CANDIDATE, CANDIDATE), BASE, CANDIDATE, f"{REPO}@{CANDIDATE}")[0])
        # Staging the baseline digest means nothing was upgraded.
        ok, msg = lifecycle.validate_phase_transition(
            "staged", status(BASE, BASE), BASE, BASE, f"{REPO}@{BASE}")
        self.assertFalse(ok)
        self.assertIn("nothing was upgraded", msg)

    def test_upgraded_requires_candidate_and_baseline_rollback(self) -> None:
        upgraded = status(CANDIDATE, None, BASE)
        ok, _ = lifecycle.validate_phase_transition(
            "upgraded", upgraded, BASE, CANDIDATE)
        self.assertTrue(ok)
        self.assertFalse(lifecycle.validate_phase_transition(
            "upgraded", status(BASE, None, CANDIDATE), BASE, CANDIDATE)[0])
        self.assertFalse(lifecycle.validate_phase_transition(
            "upgraded", status(CANDIDATE, None, None), BASE, CANDIDATE)[0])

    def test_rollback_must_boot_baseline(self) -> None:
        ok, _ = lifecycle.validate_phase_transition("rollback", status(BASE), BASE)
        self.assertTrue(ok)
        ok, msg = lifecycle.validate_phase_transition("rollback", status(CANDIDATE), BASE)
        self.assertFalse(ok)
        self.assertIn("Rollback booted", msg)

    def test_image_repository_strips_tag_and_digest(self) -> None:
        self.assertEqual(lifecycle.image_repository(f"{REPO}:testing"), REPO)
        self.assertEqual(lifecycle.image_repository(f"{REPO}@{CANDIDATE}"), REPO)


class BootmgrTests(unittest.TestCase):
    def test_composefs_entries_match_deployments(self) -> None:
        state = status(BASE, CANDIDATE, BASE,
                       booted_verity="1" * 64, staged_verity="2" * 64, rollback_verity="3" * 64)
        listing = bls_listing(("boot-a.conf", "1" * 64), ("boot-b.conf", "2" * 64),
                              ("boot-c.conf", "3" * 64))
        ok, msg = lifecycle.validate_bootmgr_entries(state, listing, ("booted", "staged"))
        self.assertTrue(ok, msg)

    def test_missing_entry_for_a_deployment_fails(self) -> None:
        state = status(BASE, CANDIDATE, None, booted_verity="1" * 64, staged_verity="2" * 64)
        listing = bls_listing(("boot-a.conf", "1" * 64))
        ok, msg = lifecycle.validate_bootmgr_entries(state, listing, ("booted", "staged"))
        self.assertFalse(ok)
        self.assertIn("No BLS entry found for staged", msg)

    def test_missing_kernel_file_fails(self) -> None:
        state = status(BASE, None, None, booted_verity="1" * 64)
        listing = bls_listing(("boot-a.conf", "1" * 64))
        listing += "STAT boot-a.conf /EFI/Linux/vmlinuz missing\n"
        ok, msg = lifecycle.validate_bootmgr_entries(state, listing, ("booted",))
        self.assertFalse(ok)
        self.assertIn("missing files", msg)

    def test_unparseable_entry_fails(self) -> None:
        state = status(BASE, None, None, booted_verity="1" * 64)
        listing = "=== ENTRY bogus.conf ===\ntitle Dakota\n=== END ===\n"
        self.assertFalse(lifecycle.validate_bootmgr_entries(state, listing, ("booted",))[0])


class HarnessAndWorkflowTests(unittest.TestCase):
    def test_all_four_phases_are_driven_and_status_is_parsed(self) -> None:
        self.assertEqual(harness.PHASES, ("baseline", "staged", "upgraded", "rollback"))
        text = (
            "boot noise\n" + harness.STATUS_BEGIN + "\n{\"status\": {}}\n" + harness.STATUS_END + "\n"
            + harness.BLS_BEGIN + "\n=== ENTRY a.conf ===\n=== END ===\n" + harness.BLS_END + "\n"
            + harness.PHASE_OK + "\n"
        )
        self.assertEqual(harness.extract_between(text, harness.STATUS_BEGIN, harness.STATUS_END), '{"status": {}}')
        self.assertIn("=== ENTRY a.conf ===", harness.extract_between(text, harness.BLS_BEGIN, harness.BLS_END))

    def test_guest_credentials_are_gated_on_multi_user_target(self) -> None:
        creds = harness.guest_unit("staged", f"{REPO}@{CANDIDATE}")
        self.assertIn("Wants=dakota-lifecycle.service", creds["systemd.unit-dropin.multi-user.target"])
        self.assertIn(f"bootc switch {REPO}@{CANDIDATE}", creds["systemd.extra-unit.dakota-lifecycle.service"])
        self.assertIn("bootc rollback", harness.guest_unit("upgraded", f"{REPO}@{CANDIDATE}")["systemd.extra-unit.dakota-lifecycle.service"])

    def test_summary_reports_missing_phase_as_failure(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            evidence = Path(directory)
            self.assertEqual(lifecycle.generate_lifecycle_summary(evidence)["status"], "FAIL")

    def test_workflow_skips_when_candidate_equals_baseline_and_uploads_evidence(self) -> None:
        workflow = (ROOT / ".github/workflows/e2e-lifecycle.yml").read_text()
        self.assertIn("Publish Bluefin dakota", workflow)
        self.assertIn("scripts/installed_lifecycle.py", workflow)
        self.assertIn("$status\" -eq 2", workflow)
        self.assertIn("e2e-lifecycle-evidence-", workflow)
        self.assertIn("digest-default", workflow)


if __name__ == "__main__":
    unittest.main()
