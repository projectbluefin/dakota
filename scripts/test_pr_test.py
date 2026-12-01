#!/usr/bin/env python3
"""Tests for the decisions in scripts/pr_test.py and scripts/live_iso.py.

Nothing here touches a registry, a bucket, a VM or BuildStream.
"""
from __future__ import annotations

import hashlib
import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from scripts import live_iso, pr_test

DIGEST = "sha256:" + "a" * 64
IMAGE = "ghcr.io/projectbluefin/dakota"


class IsoChanged(unittest.TestCase):
    def test_iso_sources_count(self) -> None:
        for path in ("elements/iso/live.bst", "files/live-iso/build.py", "patches/btrfs-progs/0001-x.patch",
                     "scripts/iso_smoke_boot.py", "scripts/live_iso.py", "scripts/pr_test.py",
                     "scripts/iso_install_test.py", "scripts/iso_install_guest.py"):
            self.assertTrue(pr_test.iso_changed(["README.md", path]), path)

    def test_other_changes_do_not(self) -> None:
        self.assertFalse(pr_test.iso_changed(["elements/oci/bluefin.bst", "docs/live-iso.md",
                                              "scripts/iso_smoke_boot.py.orig", "x/elements/iso/a", ""]))


class Names(unittest.TestCase):
    def test_iso_is_named_after_image_and_tag(self) -> None:
        self.assertEqual(pr_test.iso_name(IMAGE, "pr-12"), "dakota-pr-12.iso")
        self.assertEqual(pr_test.iso_name("dakota-nvidia", "pr-12"), "dakota-nvidia-pr-12.iso")

    def test_cleanup_names_only_this_pull_requests_objects(self) -> None:
        self.assertEqual(pr_test.iso_objects(["dakota", "dakota-nvidia"], "pr-7"), [
            "dakota-pr-7.iso", "dakota-pr-7.iso-CHECKSUM",
            "dakota-nvidia-pr-7.iso", "dakota-nvidia-pr-7.iso-CHECKSUM"])


class ImageProblem(unittest.TestCase):
    def test_matching_revision_is_accepted(self) -> None:
        inspect = {"Digest": DIGEST, "Labels": {pr_test.REVISION_LABEL: "abc"}}
        self.assertEqual(pr_test.image_problem(inspect, "abc"), "")

    def test_image_without_the_label_is_refused(self) -> None:
        self.assertIn("unknown commit", pr_test.image_problem({"Digest": DIGEST, "Labels": None}, "abc"))

    def test_other_revision_is_refused(self) -> None:
        inspect = {"Digest": DIGEST, "Labels": {pr_test.REVISION_LABEL: "old"}}
        self.assertIn("built from old", pr_test.image_problem(inspect, "abc"))

    def test_missing_digest_is_refused(self) -> None:
        self.assertIn("digest", pr_test.image_problem({"Digest": "latest"}, "abc"))

    def test_empty_head_sha_checks_digest_only(self) -> None:
        self.assertEqual(pr_test.image_problem({"Digest": DIGEST, "Labels": None}), "")
        self.assertIn("digest", pr_test.image_problem({"Digest": "testing"}))


class Rotation(unittest.TestCase):
    def test_rotates_highest_slot_down_and_prunes_overflow(self) -> None:
        present = {
            "dakota-live-testing.iso", "dakota-live-testing.iso-CHECKSUM",
            "dakota-live-testing-backup-1.iso", "dakota-live-testing-backup-1.iso-CHECKSUM",
            "dakota-live-testing-backup-2.iso", "dakota-live-testing-backup-2.iso-CHECKSUM",
            "dakota-live-testing-backup-3.iso", "dakota-live-testing-backup-4.iso",
            "dakota-live-testing-backup-5.iso-CHECKSUM", "dakota-live-latest.iso", "dakota-pr-12.iso",
        }
        moves, deletes = pr_test.rotation_moves(present, "dakota-live-testing.iso")
        self.assertEqual(moves, [
            ("dakota-live-testing-backup-2.iso", "dakota-live-testing-backup-3.iso"),
            ("dakota-live-testing-backup-2.iso-CHECKSUM", "dakota-live-testing-backup-3.iso-CHECKSUM"),
            ("dakota-live-testing-backup-1.iso", "dakota-live-testing-backup-2.iso"),
            ("dakota-live-testing-backup-1.iso-CHECKSUM", "dakota-live-testing-backup-2.iso-CHECKSUM"),
            ("dakota-live-testing.iso", "dakota-live-testing-backup-1.iso"),
            ("dakota-live-testing.iso-CHECKSUM", "dakota-live-testing-backup-1.iso-CHECKSUM"),
        ])
        self.assertEqual(deletes, ["dakota-live-testing-backup-4.iso", "dakota-live-testing-backup-5.iso-CHECKSUM"])

    def test_empty_bucket_is_noop(self) -> None:
        self.assertEqual(pr_test.rotation_moves(set(), "dakota-live-testing.iso"), ([], []))

    def test_rotates_stable_iso_without_touching_testing_isos(self) -> None:
        present = {
            "bluefin-stable-x86_64.iso", "bluefin-stable-x86_64.iso-CHECKSUM",
            "bluefin-stable-x86_64-backup-1.iso", "bluefin-stable-x86_64-backup-1.iso-CHECKSUM",
            "bluefin-testing-x86_64.iso", "bluefin-testing-x86_64-backup-1.iso",
        }
        moves, deletes = pr_test.rotation_moves(present, "bluefin-stable-x86_64.iso")
        self.assertEqual(moves, [
            ("bluefin-stable-x86_64-backup-1.iso", "bluefin-stable-x86_64-backup-2.iso"),
            ("bluefin-stable-x86_64-backup-1.iso-CHECKSUM", "bluefin-stable-x86_64-backup-2.iso-CHECKSUM"),
            ("bluefin-stable-x86_64.iso", "bluefin-stable-x86_64-backup-1.iso"),
            ("bluefin-stable-x86_64.iso-CHECKSUM", "bluefin-stable-x86_64-backup-1.iso-CHECKSUM"),
        ])
        self.assertEqual(deletes, [])


class MetadataProblem(unittest.TestCase):
    good = {"manifest_digest": DIGEST, "image_reference": f"{IMAGE}:pr-1", "esp_mb": 256}

    def test_matching_metadata_is_accepted(self) -> None:
        self.assertEqual(pr_test.metadata_problem(self.good, DIGEST, f"{IMAGE}:pr-1"), "")

    def test_each_mismatch_is_named(self) -> None:
        self.assertIn("carries", pr_test.metadata_problem({**self.good, "manifest_digest": "sha256:b"}, DIGEST, f"{IMAGE}:pr-1"))
        self.assertIn("updates from", pr_test.metadata_problem(self.good, DIGEST, f"{IMAGE}:testing"))
        self.assertIn("ESP", pr_test.metadata_problem({**self.good, "esp_mb": 264}, DIGEST, f"{IMAGE}:pr-1"))
        self.assertIn("ESP", pr_test.metadata_problem({**self.good, "esp_mb": None}, DIGEST, f"{IMAGE}:pr-1"))


class Upload(unittest.TestCase):
    def test_checksum_line_is_what_sha256sum_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "dakota-pr-1.iso"
            path.write_bytes(b"iso")
            self.assertEqual(pr_test.checksum_line(path), f"{hashlib.sha256(b'iso').hexdigest()}  dakota-pr-1.iso\n")

    def test_rclone_needs_all_three_credentials(self) -> None:
        full = {"R2_ACCESS_KEY": "k", "R2_SECRET_KEY": "s", "R2_ENDPOINT": "https://e"}
        self.assertEqual(pr_test.rclone_environment(full)["RCLONE_CONFIG_R2_ACCESS_KEY_ID"], "k")
        self.assertEqual(pr_test.rclone_environment(full)["RCLONE_CONFIG_R2_NO_HEAD"], "true")
        for missing in full:
            self.assertIsNone(pr_test.rclone_environment({**full, missing: ""}))

    def test_upload_without_credentials_fails_the_step(self) -> None:
        with mock.patch.dict(os.environ, {"R2_ACCESS_KEY": ""}), redirect_stdout(io.StringIO()) as out:
            self.assertEqual(pr_test.main(["upload-iso", "--iso", "/nonexistent.iso"]), 1)
        self.assertIn("::error::R2 credentials are not configured", out.getvalue())

    def test_upload_rotate_signs_bundle_and_legacy_pair(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            iso = Path(tmp) / "dakota-live-testing.iso"
            iso.write_bytes(b"iso")
            checksum = iso.with_name("dakota-live-testing.iso-CHECKSUM")
            calls: list[list[str]] = []

            def fake_run(cmd: list[str], **kwargs):
                calls.append(cmd)
                if cmd[:2] == ["rclone", "lsf"]:
                    return mock.Mock(stdout="")
                return mock.Mock(stdout="")

            env = {"R2_ACCESS_KEY": "k", "R2_SECRET_KEY": "s", "R2_ENDPOINT": "https://e"}
            with mock.patch.dict(os.environ, env), \
                    mock.patch.object(pr_test, "run", side_effect=fake_run), \
                    redirect_stdout(io.StringIO()):
                self.assertEqual(pr_test.main(["upload-iso", "--iso", str(iso), "--rotate"]), 0)

        self.assertEqual(calls[0], [
            "cosign", "sign-blob", "--yes", "--bundle", f"{checksum}.sigstore.json", str(checksum),
        ])
        self.assertEqual(calls[1], [
            "cosign", "sign-blob", "--yes", "--new-bundle-format=false", "--use-signing-config=false",
            "--output-signature", f"{checksum}.sig", "--output-certificate", f"{checksum}.pem", str(checksum),
        ])
        uploaded = [cmd[-1] for cmd in calls if cmd[:2] == ["rclone", "copyto"]]
        self.assertEqual(uploaded, [
            f"{pr_test.R2_BUCKET}/dakota-live-testing.iso-CHECKSUM",
            f"{pr_test.R2_BUCKET}/dakota-live-testing.iso-CHECKSUM.sigstore.json",
            f"{pr_test.R2_BUCKET}/dakota-live-testing.iso-CHECKSUM.sig",
            f"{pr_test.R2_BUCKET}/dakota-live-testing.iso-CHECKSUM.pem",
            f"{pr_test.R2_BUCKET}/dakota-live-testing.iso",
        ])


class DailyIsoWorkflow(unittest.TestCase):
    def test_channel_choice_for_dakota_nvidia(self) -> None:
        workflow = (pr_test.ROOT / ".github/workflows/daily-iso.yml").read_text(encoding="utf-8")
        self.assertIn("channel:", workflow)
        self.assertIn("default: 'testing'", workflow)
        self.assertIn("type: choice", workflow)
        self.assertIn("- testing", workflow)
        self.assertIn("- stable", workflow)
        self.assertIn("IMAGE: ghcr.io/${{ github.repository_owner }}/dakota-nvidia", workflow)
        self.assertIn("TAG: ${{ inputs.channel || 'testing' }}", workflow)
        self.assertIn("ISO_NAME: bluefin-${{ inputs.channel || 'testing' }}-x86_64.iso", workflow)
        self.assertIn('--name "$ISO_NAME"', workflow)


class VerifyIso(unittest.TestCase):
    ISO_NAME = "bluefin-testing-x86_64.iso"
    IDENTITY = "https://github.com/projectbluefin/dakota/.github/workflows/daily-iso.yml@refs/heads/testing"
    ISSUER = "https://token.actions.githubusercontent.com"
    SHA = "a" * 64

    def test_parse_checksum_valid_and_invalid(self) -> None:
        self.assertEqual(pr_test.parse_checksum(f"{self.SHA}  {self.ISO_NAME}\n", self.ISO_NAME), self.SHA)
        for bad in (
            "",
            f"{self.SHA}  other.iso\n",
            f"{'A' * 64}  {self.ISO_NAME}\n",
            f"short  {self.ISO_NAME}\n",
            f"{self.SHA}  {self.ISO_NAME}\n{self.SHA}  {self.ISO_NAME}\n",
        ):
            with self.assertRaises(pr_test.StepFailed, msg=bad):
                pr_test.parse_checksum(bad, self.ISO_NAME)

    def _run_verify(self, published_checksum_text: str, stream_digest: str, expected_checksum: Path | None = None):
        calls: list[list[str]] = []

        def fake_run(cmd: list[str], **kwargs):
            calls.append(cmd)
            if cmd[0] == "curl":
                dest = Path(cmd[cmd.index("-o") + 1])
                dest.write_text(published_checksum_text if dest.name.endswith("-CHECKSUM") else "stub", encoding="utf-8")
            return mock.Mock(stdout="")

        argv = [
            "verify-iso", "--name", self.ISO_NAME,
            "--identity", self.IDENTITY, "--issuer", self.ISSUER,
        ]
        if expected_checksum is not None:
            argv.extend(["--expected-checksum", str(expected_checksum)])
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": ""}), \
                mock.patch.object(pr_test, "run", side_effect=fake_run), \
                mock.patch.object(pr_test, "stream_sha256", return_value=stream_digest) as stream_mock, \
                redirect_stdout(out):
            rc = pr_test.main(argv)
        return rc, calls, stream_mock, out.getvalue()

    def test_verify_iso_checks_both_signatures_and_streamed_iso(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            expected = Path(tmp) / f"{self.ISO_NAME}-CHECKSUM"
            expected.write_text(f"{self.SHA}  {self.ISO_NAME}\n", encoding="utf-8")
            rc, calls, stream_mock, out = self._run_verify(f"{self.SHA}  {self.ISO_NAME}\n", self.SHA, expected)

        self.assertEqual(rc, 0)
        stream_mock.assert_called_once_with(f"{pr_test.PUBLIC_URL}/{self.ISO_NAME}")
        urls = [cmd[-1] for cmd in calls if cmd[0] == "curl"]
        self.assertEqual(urls, [
            f"{pr_test.PUBLIC_URL}/{self.ISO_NAME}-CHECKSUM",
            f"{pr_test.PUBLIC_URL}/{self.ISO_NAME}-CHECKSUM.sigstore.json",
            f"{pr_test.PUBLIC_URL}/{self.ISO_NAME}-CHECKSUM.sig",
            f"{pr_test.PUBLIC_URL}/{self.ISO_NAME}-CHECKSUM.pem",
        ])
        cosign_calls = [cmd for cmd in calls if cmd[0] == "cosign"]
        self.assertEqual(len(cosign_calls), 2)
        self.assertEqual(cosign_calls[0][:3], ["cosign", "verify-blob", "--bundle"])
        self.assertIn("--certificate-identity", cosign_calls[0])
        self.assertIn(self.IDENTITY, cosign_calls[0])
        self.assertIn("--certificate-oidc-issuer", cosign_calls[0])
        self.assertIn(self.ISSUER, cosign_calls[0])
        self.assertEqual(cosign_calls[1][:3], ["cosign", "verify-blob", "--signature"])
        self.assertIn("--certificate", cosign_calls[1])
        self.assertIn(self.IDENTITY, cosign_calls[1])
        self.assertIn(self.ISSUER, cosign_calls[1])
        self.assertIn("Verified published", out)

    def test_verify_iso_fails_when_published_iso_sha256_mismatches(self) -> None:
        rc, _, _, out = self._run_verify(f"{self.SHA}  {self.ISO_NAME}\n", "b" * 64)
        self.assertEqual(rc, 1)
        self.assertIn(f"::error::published {self.ISO_NAME} sha256", out)

    def test_verify_iso_fails_when_published_checksum_mismatches_expected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            expected = Path(tmp) / f"{self.ISO_NAME}-CHECKSUM"
            expected.write_text(f"{'b' * 64}  {self.ISO_NAME}\n", encoding="utf-8")
            rc, _, stream_mock, out = self._run_verify(f"{self.SHA}  {self.ISO_NAME}\n", self.SHA, expected)
        self.assertEqual(rc, 1)
        stream_mock.assert_not_called()
        self.assertIn("::error::published checksum", out)

    def test_daily_iso_workflow_wires_verify_iso(self) -> None:
        workflow = (pr_test.ROOT / ".github/workflows/daily-iso.yml").read_text(encoding="utf-8")
        self.assertIn(f"ISO_COSIGN_IDENTITY: {self.IDENTITY}", workflow)
        self.assertIn('python3 scripts/pr_test.py verify-iso\n          --name "$ISO_NAME"', workflow)
        self.assertIn('--identity "$ISO_COSIGN_IDENTITY"', workflow)
        self.assertIn('--issuer "$COSIGN_ISSUER"', workflow)


class LiveIso(unittest.TestCase):
    def test_origin_has_to_be_a_tagged_reference(self) -> None:
        self.assertEqual(live_iso.origin_problem("ghcr.io/projectbluefin/dakota:pr-12"), "")
        for bad in ("", "dakota", "ghcr.io/projectbluefin/dakota", "docker://ghcr.io/a/b:c", "ghcr.io/a/b@sha256:1"):
            self.assertTrue(live_iso.origin_problem(bad), bad)

    def test_sandbox_only_writes_to_mounts(self) -> None:
        command = live_iso.sandbox_command("ghcr.io/projectbluefin/dakota:pr-12")
        mounts = [command[i + 1:i + 3] for i, word in enumerate(command) if word == "--mount"]
        self.assertEqual(mounts, [["/src/.build-iso/image", "/image"], ["/src/.build-iso/work", "/build"],
                                  ["/src/.build-iso/out", "/out"]])
        self.assertEqual(command[-3:], ["/image", "/out", "ghcr.io/projectbluefin/dakota:pr-12"])
        self.assertIn("SOURCE_DATE_EPOCH=1321009871", command)

    def test_bad_origin_stops_before_anything_is_removed(self) -> None:
        with mock.patch.object(live_iso.shutil, "rmtree") as rmtree, mock.patch.object(live_iso.subprocess, "run") as run:
            self.assertEqual(live_iso.main(["docker://x", "not-a-reference"]), 1)
        rmtree.assert_not_called()
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
