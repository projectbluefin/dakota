#!/usr/bin/env python3
"""Tests for the decisions in scripts/pr_test.py and scripts/live_iso.py.

Nothing here touches a registry, a bucket, a VM or BuildStream.
"""
from __future__ import annotations

import hashlib
import io
import json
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


class UpdateChanged(unittest.TestCase):
    def test_what_an_update_depends_on(self) -> None:
        for path in ("elements/gnomeos-deps/bootc.bst", "elements/core/linux-fdsdk.bst",
                     "elements/gnome-build-meta.bst", "elements/freedesktop-sdk.bst",
                     "elements/oci/layers/bluefin-stack.bst", "elements/bluefin/boot-splash-kargs.bst",
                     "elements/bluefin/signed-modules.bst", "patches/gnome-build-meta/0001-x.patch",
                     "scripts/installed_lifecycle.py"):
            self.assertTrue(pr_test.update_changed(["README.md", path]), path)

    def test_other_changes_do_not(self) -> None:
        for path in ("elements/bluefin/common.bst", "elements/gaming/gamescope.bst", "elements/core/linux-ogc.bst",
                     "elements/oci/layers/bluefin-nvidia.bst", "files/live-iso/installer/daemon.py",
                     "scripts/pr_test.py", "docs/ci.md", "Justfile", ""):
            self.assertFalse(pr_test.update_changed([path]), path)

    def test_only_the_chunkify_recipe_of_the_justfile_counts(self) -> None:
        text = (pr_test.ROOT / "Justfile").read_text()
        self.assertEqual(len(pr_test.CHUNKIFY_RECIPE.findall(text)), 1)
        self.assertFalse(pr_test.update_changed(["Justfile"], (text, text + "\nnew-recipe:\n    true\n")))
        recipe = pr_test.CHUNKIFY_RECIPE.findall(text)[0]
        changed = text.replace(recipe, recipe.rstrip("\n") + " --new\n\n")
        self.assertTrue(pr_test.update_changed(["Justfile"], (text, changed)))


class TestUpdate(unittest.TestCase):
    def update(self, status: int) -> tuple[list[str], str]:
        with tempfile.TemporaryDirectory() as directory:
            summary = Path(directory) / "summary"
            with mock.patch.dict(os.environ, {"RUNNER_TEMP": directory, "GITHUB_STEP_SUMMARY": str(summary)}), \
                    mock.patch.object(pr_test, "run_status", return_value=status) as run:
                args = pr_test.parser().parse_args(
                    ["test-update", "--image", IMAGE, "--tag", "pr-7", "--digest", DIGEST, "--logs", directory])
                pr_test.update_from_stable(args)
                self.assertEqual(run.call_args.kwargs["env"]["TMPDIR"], directory)
            return run.call_args.args[0], summary.read_text()

    def test_updates_from_stable_to_the_pushed_digest(self) -> None:
        command, summary = self.update(0)
        self.assertEqual(command[command.index("--baseline") + 1], f"{IMAGE}:stable")
        self.assertEqual(command[command.index("--candidate") + 1], f"{IMAGE}@{DIGEST}")
        self.assertIn("rolls back", summary)

    def test_identical_images_are_reported_as_not_tested(self) -> None:
        self.assertIn("no update to test", self.update(pr_test.EXIT_SKIPPED)[1])

    def test_a_failed_update_or_bad_arguments_fail_the_step(self) -> None:
        for status in (1, 2):
            with self.subTest(status=status), self.assertRaises(pr_test.StepFailed):
                self.update(status)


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

    def test_torrent_command_uses_projectbluefin_dev_webseed_and_trackers(self) -> None:
        command = pr_test.torrent_command("bluefin-testing-x86_64.iso", "2026-12-10")
        self.assertEqual(command[0], "mktorrent")
        for tracker in pr_test.TORRENT_TRACKERS:
            self.assertIn(tracker, command)
        self.assertEqual(len(pr_test.TORRENT_TRACKERS), 11)
        self.assertIn("https://projectbluefin.dev/bluefin-testing-x86_64.iso", command)
        self.assertNotIn("https://download.projectbluefin.io/bluefin-testing-x86_64.iso", command)
        piece_flag = command.index("-l")
        self.assertEqual(command[piece_flag:piece_flag + 2], ["-l", "22"])
        self.assertEqual(command[-3:], ["-o", "bluefin-testing-x86_64.iso.torrent", "bluefin-testing-x86_64.iso"])

    def test_upload_rotate_with_torrent_uploads_torrent_after_iso(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            iso = Path(tmp) / "bluefin-testing-x86_64.iso"
            iso.write_bytes(b"iso")
            torrent = iso.with_name("bluefin-testing-x86_64.iso.torrent")
            torrent_checksum = iso.with_name("bluefin-testing-x86_64.iso.torrent-CHECKSUM")
            calls: list[tuple[list[str], dict]] = []

            def fake_run(cmd: list[str], **kwargs):
                calls.append((cmd, kwargs))
                if cmd[0] == "mktorrent":
                    torrent.write_bytes(b"torrent")
                return mock.Mock(stdout="")

            env = {"R2_ACCESS_KEY": "k", "R2_SECRET_KEY": "s", "R2_ENDPOINT": "https://e"}
            with mock.patch.dict(os.environ, env), \
                    mock.patch.object(pr_test, "run", side_effect=fake_run), \
                    redirect_stdout(io.StringIO()):
                self.assertEqual(pr_test.main(["upload-iso", "--iso", str(iso), "--rotate", "--torrent"]), 0)

            self.assertTrue(torrent_checksum.exists())
            self.assertEqual(
                torrent_checksum.read_text(encoding="utf-8"),
                f"{hashlib.sha256(b'torrent').hexdigest()}  bluefin-testing-x86_64.iso.torrent\n",
            )

        mktorrent_calls = [(cmd, kw) for cmd, kw in calls if cmd[0] == "mktorrent"]
        self.assertEqual(len(mktorrent_calls), 1)
        self.assertEqual(mktorrent_calls[0][1].get("cwd"), iso.parent)
        uploaded = [cmd[-1] for cmd, _ in calls if cmd[:2] == ["rclone", "copyto"]]
        self.assertEqual(uploaded, [
            f"{pr_test.R2_BUCKET}/bluefin-testing-x86_64.iso-CHECKSUM",
            f"{pr_test.R2_BUCKET}/bluefin-testing-x86_64.iso-CHECKSUM.sigstore.json",
            f"{pr_test.R2_BUCKET}/bluefin-testing-x86_64.iso-CHECKSUM.sig",
            f"{pr_test.R2_BUCKET}/bluefin-testing-x86_64.iso-CHECKSUM.pem",
            f"{pr_test.R2_BUCKET}/bluefin-testing-x86_64.iso",
            f"{pr_test.R2_BUCKET}/bluefin-testing-x86_64.iso.torrent-CHECKSUM",
            f"{pr_test.R2_BUCKET}/bluefin-testing-x86_64.iso.torrent",
        ])


class IsoComment(unittest.TestCase):
    """The pull request comment offers the ISOs a run built, and says
    nothing about ISOs when it built none."""
    NOTES = [pr_test.iso_note("dakota-nvidia-pr-7.iso", 6 << 30, "b" * 64),
             pr_test.iso_note("dakota-pr-7.iso", 5 << 30, "a" * 64)]

    def test_a_note_names_the_download(self) -> None:
        self.assertEqual(self.NOTES[1], {"name": "dakota-pr-7.iso", "url": "https://projectbluefin.dev/dakota-pr-7.iso",
                                         "size": "5.00 GiB", "sha256": "a" * 64})

    def test_no_iso_no_section(self) -> None:
        self.assertEqual(pr_test.iso_section([]), "")
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()) as out:
            self.assertEqual(pr_test.main(["iso-section", "--notes", str(Path(tmp) / "missing")]), 0)
        self.assertEqual(out.getvalue(), "")

    def test_each_iso_is_a_row_with_link_size_and_checksum(self) -> None:
        section = pr_test.iso_section(self.NOTES)
        self.assertTrue(section.startswith("### Live ISO ready\n"))
        self.assertIn(f"| [dakota-pr-7.iso](https://projectbluefin.dev/dakota-pr-7.iso) | 5.00 GiB | `{'a' * 64}` |", section)
        self.assertLess(section.index("dakota-nvidia-pr-7.iso"), section.index("[dakota-pr-7.iso]"))
        self.assertIn("sha256sum -c dakota-nvidia-pr-7.iso-CHECKSUM", section)
        self.assertIn("deleted automatically when this PR closes", section)

    def test_the_notes_are_read_from_the_folder_the_job_downloads(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for note in self.NOTES:
                (Path(tmp) / f"{note['name']}.json").write_text(json.dumps(note))
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(pr_test.main(["iso-section", "--notes", tmp]), 0)
        self.assertEqual(out.getvalue(), pr_test.iso_section(self.NOTES))

    def test_the_workflow_passes_the_details_from_the_test_to_the_comment(self) -> None:
        workflow = (Path(__file__).resolve().parent.parent / ".github/workflows/build.yml").read_text()
        self.assertIn('--note "$RUNNER_TEMP/iso-note/${{ matrix.image }}.json"', workflow)
        self.assertIn("name: pr-iso-${{ matrix.image }}", workflow)
        self.assertIn("pattern: pr-iso-*", workflow)
        self.assertIn('iso-section --notes "$RUNNER_TEMP/iso-notes"', workflow)


class DailyIsoWorkflow(unittest.TestCase):
    def test_channel_choice_for_dakota_nvidia(self) -> None:
        workflow = (pr_test.ROOT / ".github/workflows/build-iso.yml").read_text(encoding="utf-8")
        self.assertIn("channel:", workflow)
        self.assertIn("default: 'testing'", workflow)
        self.assertIn("type: choice", workflow)
        self.assertIn("- testing", workflow)
        self.assertIn("- stable", workflow)
        self.assertIn("IMAGE: ghcr.io/${{ github.repository_owner }}/dakota-nvidia", workflow)
        self.assertIn("TAG: ${{ inputs.channel || 'testing' }}", workflow)
        self.assertIn("ISO_NAME: bluefin-${{ inputs.channel || 'testing' }}-x86_64.iso", workflow)
        self.assertIn('--name "$ISO_NAME"', workflow)
        self.assertIn('if [ "$TAG" = "stable" ]; then', workflow)
        self.assertIn('args+=(--torrent)', workflow)
        self.assertNotIn('upload-iso --iso "$ISO" --rotate --torrent', workflow)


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

    def test_graphics_vm_does_not_share_the_normal_iso_workspace(self) -> None:
        flags = ('-o', 'sysext_test', 'ogc', '-o', 'sysext_graphics', 'true')
        command = live_iso.sandbox_command('localhost/dakota-ogc:offline', graphics=True,
                                           workspace=live_iso.ROOT / '.build-sysext-test', options=flags)
        self.assertEqual(command[:9], ['just', 'bst', *flags, 'shell'])
        mounts = [command[i+1] for i, arg in enumerate(command) if arg == '--mount']
        self.assertEqual(mounts, ['/src/.build-sysext-test/' + name for name in ('image', 'work', 'out')])
        self.assertIn('GRAPHICS_DIR=/build/graphics', command)

    def test_graphics_input_is_opt_in_and_does_not_mount_the_source(self) -> None:
        origin = "ghcr.io/projectbluefin/dakota:testing"
        plain = live_iso.sandbox_command(origin)
        command = live_iso.sandbox_command(origin, graphics=True)
        command.remove("GRAPHICS_DIR=/build/graphics")
        self.assertEqual(command, plain)

    def test_incomplete_graphics_stop_before_removing_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(live_iso, "OUT", Path(tmp, "out")):
            live_iso.OUT.mkdir()
            previous = live_iso.OUT / "dakota-live.iso"
            previous.touch()
            Path(tmp, "modules.raw").touch()
            Path(tmp, "runtime.raw").symlink_to("modules.raw")
            with self.assertRaises(SystemExit):
                live_iso.main(["oci:source", "localhost/dakota:testing", tmp])
            self.assertTrue(previous.exists())

    def test_bad_origin_stops_before_anything_is_removed(self) -> None:
        with mock.patch.object(live_iso.shutil, "rmtree") as rmtree, mock.patch.object(live_iso.subprocess, "run") as run:
            self.assertEqual(live_iso.main(["docker://x", "not-a-reference"]), 1)
        rmtree.assert_not_called()
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
