#!/usr/bin/env python3
"""Tests for the decisions in scripts/pr_testsuite.py.

Nothing here touches GitHub, a registry, a bucket or a VM.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from scripts import pr_testsuite

DIGEST = "sha256:" + "a" * 64
REF = f"ghcr.io/projectbluefin/dakota:pr-12@{DIGEST}"
NVIDIA_REF = f"ghcr.io/projectbluefin/dakota-nvidia:pr-12@{DIGEST}"
NO_COUNTS = {"passed": 0, "failed": 0, "skipped": 0}


KNOWN = "No failed systemd units at boot"


def job(image: str, suite: str, url: str = "u") -> dict:
    return {"name": f"{image} / smoke,common / GNOME — {suite}", "conclusion": "failure", "url": url}


def scenario(name: str, status: str) -> dict:
    return {"type": "scenario", "name": name, "status": status}


def result(image: str, ref: str, **changes) -> dict:
    base = {"image": image, "ref": ref, "failed_jobs": [], "jobs_ran": 4,
            "counts": dict(NO_COUNTS, passed=10), "suites": {}, "shot": ""}
    base.update(changes)
    return base


class PrImageRan(unittest.TestCase):
    def test_pushed_images_count(self) -> None:
        for conclusion in ("success", "failure"):
            jobs = [{"name": "build (standard)", "conclusion": "success"},
                    {"name": "pr-image (standard, false, , -nvidia)", "conclusion": conclusion}]
            self.assertTrue(pr_testsuite.pr_image_ran(jobs), conclusion)

    def test_skipped_or_missing_pr_image_does_not(self) -> None:
        self.assertFalse(pr_testsuite.pr_image_ran([]))
        self.assertFalse(pr_testsuite.pr_image_ran([{"name": "pr-image (standard)", "conclusion": "skipped"},
                                                    {"name": "pr-image (gaming)", "conclusion": None}]))
        self.assertFalse(pr_testsuite.pr_image_ran([{"name": "pr-test (dakota)", "conclusion": "success"}]))


class References(unittest.TestCase):
    def test_ref_keeps_the_tag_and_pins_the_digest(self) -> None:
        self.assertEqual(pr_testsuite.test_ref("dakota", "pr-12", DIGEST), REF)

    def test_image_of_ref(self) -> None:
        self.assertEqual(pr_testsuite.image_of_ref(REF), "dakota")
        self.assertEqual(pr_testsuite.image_of_ref(NVIDIA_REF), "dakota-nvidia")
        self.assertEqual(pr_testsuite.image_of_ref(f"ghcr.io/projectbluefin/dakota@{DIGEST}"), "dakota")

    def test_screenshot_objects(self) -> None:
        self.assertEqual(pr_testsuite.shot_objects(["dakota", "dakota-nvidia"], "pr-12"),
                         ["dakota-pr-12-fastfetch.png", "dakota-nvidia-pr-12-fastfetch.png"])


class Suites(unittest.TestCase):
    def test_baseline_always_runs(self) -> None:
        self.assertEqual(pr_testsuite.suites_for([]), ["smoke", "common"])
        self.assertEqual(pr_testsuite.suites_for(["elements/bluefin/tailscale.bst", "docs/ci.md"]),
                         ["smoke", "common"])

    def test_changed_paths_add_suites_once(self) -> None:
        self.assertEqual(
            pr_testsuite.suites_for(["elements/bluefin/shell-extensions/bazaar-companion.bst",
                                     "files/flatpak/remotes.conf", "elements/bluefin/brew.bst"]),
            ["smoke", "common", "software", "developer"])

    def test_rules_only_name_suites_e2e_boots_by_digest(self) -> None:
        hosted = {"smoke", "developer", "dx", "software", "vanilla-gnome", "common", "installer"}
        for _pattern, suites in pr_testsuite.SUITE_RULES:
            self.assertTrue(set(suites) <= hosted, suites)


class ScenarioResults(unittest.TestCase):
    def test_counts_and_failures(self) -> None:
        report = [{"elements": [{"type": "background", "status": "failed"},
                                scenario("No failed systemd units at boot", "failed"),
                                scenario("Desktop loads", "passed"),
                                scenario("Firefox", "skipped"),
                                scenario("Hook", "hook_error")]}]
        counts, names, complete = pr_testsuite.scenario_results(json.dumps(report))
        self.assertEqual(counts, {"passed": 1, "failed": 2, "skipped": 1})
        self.assertEqual(names, ["No failed systemd units at boot", "Hook"])
        self.assertTrue(complete)

    def test_any_other_status_is_a_failure_and_junk_is_ignored(self) -> None:
        report = [{"elements": [scenario("Undefined", "undefined"), scenario("Hung", "executing"),
                                {"type": "scenario", "name": "No status"}, "junk", None,
                                scenario("Not run", "untested")]},
                  "junk", {"elements": "junk"}]
        counts, names, complete = pr_testsuite.scenario_results(json.dumps(report))
        self.assertEqual(counts, {"passed": 0, "failed": 3, "skipped": 1})
        self.assertEqual(names, ["Undefined", "Hung", "No status"])
        self.assertTrue(complete)

    def test_truncated_report_is_incomplete(self) -> None:
        counts, names, complete = pr_testsuite.scenario_results('[{"elements": [')
        self.assertEqual((counts, names, complete), (NO_COUNTS, [], False))
        self.assertFalse(pr_testsuite.scenario_results("{}")[2])


class Screenshots(unittest.TestCase):
    def test_png_check(self) -> None:
        self.assertTrue(pr_testsuite.is_png(pr_testsuite.PNG_MAGIC + b"data"))
        self.assertFalse(pr_testsuite.is_png(b"<html>"))
        self.assertFalse(pr_testsuite.is_png(pr_testsuite.PNG_MAGIC + b"x" * pr_testsuite.SHOT_LIMIT))

    def test_smoke_a_first(self) -> None:
        shots = {"smoke-b": Path("b.png"), "smoke-a": Path("a.png"), "other": Path("o.png")}
        self.assertEqual(pr_testsuite.pick_screenshot(shots), Path("a.png"))
        self.assertEqual(pr_testsuite.pick_screenshot({"other": Path("o.png")}), Path("o.png"))
        self.assertIsNone(pr_testsuite.pick_screenshot({}))


class Jobs(unittest.TestCase):
    def test_jobs_are_matched_by_image_prefix(self) -> None:
        jobs = [{"name": "dakota / smoke,common / GNOME — smoke-a", "conclusion": "success", "url": "u1"},
                {"name": "dakota / smoke,common / GNOME — common", "conclusion": "failure", "url": "u2"},
                {"name": "dakota / smoke,common / Compose E2E test image", "conclusion": "skipped", "url": "u3"},
                {"name": "dakota-nvidia / smoke,common / GNOME — smoke-a", "conclusion": "failure", "url": "u4"}]
        failed, ran = pr_testsuite.job_failures(jobs, "dakota")
        self.assertEqual([job["url"] for job in failed], ["u2"])
        self.assertEqual(ran, 2)
        self.assertEqual(pr_testsuite.job_failures(jobs, "dakota-nvidia")[1], 1)


class Render(unittest.TestCase):
    def render(self, results: list[dict]) -> str:
        return pr_testsuite.render(head_sha="0123456789abcdef", tag="pr-12", run_url="https://run",
                                   suites="smoke,common", results=results)

    def test_pass_has_marker_counts_switch_and_hero_shot(self) -> None:
        body = self.render([result("dakota", REF, shot="https://projectbluefin.dev/dakota-pr-12-fastfetch.png?sha=1"),
                            result("dakota-nvidia", NVIDIA_REF, shot="https://projectbluefin.dev/n.png")])
        self.assertTrue(body.startswith(pr_testsuite.MARKER))
        self.assertIn("### Testsuite passed on `0123456`: 20 passed, 0 failed, 0 skipped", body)
        self.assertIn("# dakota\nsudo bootc switch ghcr.io/projectbluefin/dakota:pr-12\n\n"
                      "# dakota-nvidia\nsudo bootc switch ghcr.io/projectbluefin/dakota-nvidia:pr-12", body)
        self.assertIn('<img src="https://projectbluefin.dev/dakota-pr-12-fastfetch.png?sha=1"', body)
        # Only the first image is the hero shot; the rest fold away.
        self.assertIn("<details><summary><code>dakota-nvidia:pr-12</code> desktop</summary>", body)
        self.assertIn("not a required check", body)

    def test_known_nvidia_vm_failure_alone_does_not_fail(self) -> None:
        body = self.render([result("dakota", REF),
                            result("dakota-nvidia", NVIDIA_REF,
                                   failed_jobs=[job("dakota-nvidia", "smoke-a")],
                                   counts={"passed": 9, "failed": 1, "skipped": 0},
                                   suites={"smoke-a": {"complete": True, "failed": [KNOWN]},
                                           "common": {"complete": True, "failed": []}})])
        self.assertIn("### Testsuite passed", body)
        self.assertIn("known VM failure only", body)
        self.assertIn(f"{KNOWN} (1)", body)
        self.assertIn("(1) Expected in CI", body)

    def test_known_failure_plus_a_suite_that_died_before_results_fails(self) -> None:
        # smoke-a fails only the known scenario; common dies before results.json.
        body = self.render([result("dakota-nvidia", NVIDIA_REF,
                                   failed_jobs=[job("dakota-nvidia", "smoke-a"), job("dakota-nvidia", "common", "https://common")],
                                   suites={"smoke-a": {"complete": True, "failed": [KNOWN]}})])
        self.assertIn("### Testsuite failed", body)
        self.assertIn("| failed |", body)
        self.assertIn("[GNOME — common](https://common) failed without results", body)
        self.assertNotIn("[GNOME — smoke-a]", body)

    def test_known_failure_plus_a_non_suite_job_failure_fails(self) -> None:
        body = self.render([result("dakota-nvidia", NVIDIA_REF,
                                   failed_jobs=[job("dakota-nvidia", "smoke-a"),
                                                {"name": "dakota-nvidia / smoke,common / Resolve test matrix", "url": "u"}],
                                   suites={"smoke-a": {"complete": True, "failed": [KNOWN]}})])
        self.assertIn("### Testsuite failed", body)
        self.assertIn("[Resolve test matrix](u) failed outside any suite", body)

    def test_failed_job_whose_complete_results_show_no_failure_fails(self) -> None:
        body = self.render([result("dakota-nvidia", NVIDIA_REF,
                                   failed_jobs=[job("dakota-nvidia", "smoke-a"), job("dakota-nvidia", "smoke-b")],
                                   suites={"smoke-a": {"complete": True, "failed": [KNOWN]},
                                           "smoke-b": {"complete": True, "failed": []}})])
        self.assertIn("### Testsuite failed", body)
        self.assertIn("[GNOME — smoke-b](u) failed though its results show no failing scenario", body)
        self.assertNotIn("[GNOME — smoke-a]", body)

    def test_incomplete_suite_without_a_failed_job_is_noted(self) -> None:
        body = self.render([result("dakota", REF, suites={"common": {"complete": False, "failed": []}})])
        self.assertIn("### Testsuite failed", body)
        self.assertIn("common: results incomplete", body)

    def test_known_failure_with_incomplete_results_fails(self) -> None:
        body = self.render([result("dakota-nvidia", NVIDIA_REF, failed_jobs=[job("dakota-nvidia", "smoke-a")],
                                   suites={"smoke-a": {"complete": False, "failed": [KNOWN]}})])
        self.assertIn("### Testsuite failed", body)
        self.assertIn("[GNOME — smoke-a](u) failed with incomplete results", body)
        self.assertIn("smoke-a: results incomplete", body)

    def test_the_same_scenario_on_dakota_is_a_failure(self) -> None:
        body = self.render([result("dakota", REF, failed_jobs=[job("dakota", "smoke-a")],
                                   suites={"smoke-a": {"complete": True, "failed": [KNOWN]}},
                                   counts={"passed": 9, "failed": 1, "skipped": 0})])
        self.assertIn("### Testsuite failed", body)
        self.assertNotIn("(1)", body)

    def test_a_failed_job_without_results_is_listed(self) -> None:
        body = self.render([result("dakota", REF, counts=NO_COUNTS,
                                   failed_jobs=[job("dakota", "smoke-a", "https://job")])])
        self.assertIn("| failed |", body)
        self.assertIn("[GNOME — smoke-a](https://job) failed without results", body)

    def test_image_whose_jobs_never_ran(self) -> None:
        body = self.render([result("dakota", REF, jobs_ran=0)])
        self.assertIn("| not run |", body)
        self.assertIn("### Testsuite failed", body)

    def test_scenario_names_are_escaped_and_capped(self) -> None:
        names = ["evil | name <script>`code` @castrojo\nsecond line", "x" * 500] + [f"n{i}" for i in range(30)]
        body = self.render([result("dakota", REF, failed_jobs=[job("dakota", "smoke-a")],
                                   suites={"smoke-a": {"complete": True, "failed": names}})])
        self.assertIn("evil &#124; name &#60;script&#62;&#96;code&#96; &#64;castrojo second line", body)
        self.assertNotIn("@castrojo", body)
        self.assertNotIn("<script>", body)
        self.assertNotIn("x" * pr_testsuite.NAME_LIMIT, body)
        self.assertIn("and 12 more (see the run)", body)

    def test_scenario_names_cannot_render_as_markdown(self) -> None:
        name = "[click](https://evil) **bold** _it_ # head \\ x"
        body = self.render([result("dakota", REF, failed_jobs=[job("dakota", "smoke-a")],
                                   suites={"smoke-a": {"complete": True, "failed": [name]}})])
        self.assertIn("&#91;click&#93;(https://evil) &#42;&#42;bold&#42;&#42; &#95;it&#95; &#35; head &#92; x", body)
        self.assertNotIn("[click]", body)
        self.assertNotIn("**bold**", body)

    def test_body_stays_under_the_comment_limit(self) -> None:
        names = [f"scenario {i} " + "y" * 190 for i in range(2000)]
        failed = [job("dakota", f"suite-{i}") for i in range(500)]
        body = self.render([result("dakota", REF, failed_jobs=failed,
                                   suites={"smoke-a": {"complete": True, "failed": names}}),
                            result("dakota-nvidia", NVIDIA_REF, failed_jobs=failed,
                                   suites={"smoke-a": {"complete": True, "failed": names}})])
        self.assertLessEqual(len(body), 65536)
        self.assertTrue(body.startswith(pr_testsuite.MARKER))


class Helpers(unittest.TestCase):
    def test_suite_of_job(self) -> None:
        self.assertEqual(pr_testsuite.suite_of_job("dakota / smoke,common / GNOME — smoke-a"), "smoke-a")
        self.assertEqual(pr_testsuite.suite_of_job("dakota / smoke,common / Resolve test matrix"), "")

    def test_pull_problem(self) -> None:
        pull = {"head": {"sha": "f" * 40, "repo": {"full_name": "projectbluefin/dakota"}},
                "labels": [{"name": "build"}]}
        self.assertEqual(pr_testsuite.pull_problem(pull, "f" * 40, "projectbluefin/dakota"), "")
        self.assertIn("head moved", pr_testsuite.pull_problem(pull, "e" * 40, "projectbluefin/dakota"))
        self.assertIn("not in this repository", pr_testsuite.pull_problem(pull, "f" * 40, "other/dakota"))
        self.assertIn("build label", pr_testsuite.pull_problem(dict(pull, labels=[{"name": "kind/bug"}]),
                                                               "f" * 40, "projectbluefin/dakota"))


OPEN = mock.Mock(stdout="open\n")


class Report(unittest.TestCase):
    """The report command against downloaded artifacts, with GitHub and R2 stubbed."""

    def test_report_reads_artifacts_and_uploads_one_shot_per_image(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "results"
            for name, ref, suite, results in (
                    ("a", REF, "smoke-a", [{"elements": [scenario("Desktop", "passed")]}]),
                    ("b", REF, "common", [{"elements": [scenario("SSH", "failed")]}]),
                    ("c", NVIDIA_REF, "smoke-b", [{"elements": [scenario("Desktop", "skipped")]}])):
                directory = root / name
                directory.mkdir(parents=True)
                (directory / "artifact-metadata.json").write_text(json.dumps({"image": ref, "suite": suite}))
                (directory / "results.json").write_text(json.dumps(results))
                if suite.startswith("smoke"):
                    (directory / f"screenshot_{suite}_fastfetch_end_of_run.png").write_bytes(pr_testsuite.PNG_MAGIC)
            out = Path(temp) / "comment.md"
            uploads = []
            jobs = [{"name": "dakota / smoke,common / GNOME — common", "conclusion": "failure", "url": "u"},
                    {"name": "dakota-nvidia / smoke,common / GNOME — smoke-b", "conclusion": "success", "url": "v"}]
            env = {"R2_ACCESS_KEY": "k", "R2_SECRET_KEY": "s", "R2_ENDPOINT": "e", "GITHUB_STEP_SUMMARY": ""}
            with mock.patch.object(pr_testsuite, "gh_jobs", return_value=jobs), \
                    mock.patch.object(pr_testsuite, "run", return_value=OPEN), \
                    mock.patch.object(pr_testsuite, "install"), \
                    mock.patch.object(pr_testsuite, "upload_shot",
                                      side_effect=lambda path, name, environment: uploads.append(name) or f"https://x/{name}"), \
                    mock.patch.dict("os.environ", env):
                code = pr_testsuite.main(["report", "--pr", "12", "--run-id", "1", "--run-url", "https://run",
                                          "--images", json.dumps([{"image": "dakota", "ref": REF},
                                                                  {"image": "dakota-nvidia", "ref": NVIDIA_REF}]),
                                          "--tag", "pr-12", "--suites", "smoke,common", "--head-sha", "f" * 40,
                                          "--results", str(root), "--out", str(out)])
            self.assertEqual(code, 0)
            self.assertEqual(uploads, ["dakota-pr-12-fastfetch.png", "dakota-nvidia-pr-12-fastfetch.png"])
            body = out.read_text()
            self.assertIn("1 passed, 1 failed, 1 skipped", body)
            self.assertIn("| failed | 1 | 1 | 0 | SSH |", body)
            self.assertNotIn("failed without", body)
            self.assertNotIn("results incomplete", body)
            self.assertIn('<img src="https://x/dakota-pr-12-fastfetch.png?sha=ffffffffffff"', body)

    def test_no_r2_credentials_means_no_screenshot(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "comment.md"
            with mock.patch.object(pr_testsuite, "gh_jobs", return_value=[]), \
                    mock.patch.object(pr_testsuite, "run", return_value=OPEN), \
                    mock.patch.object(pr_testsuite, "upload_shot") as upload, \
                    mock.patch.dict("os.environ", {"R2_ACCESS_KEY": "", "GITHUB_STEP_SUMMARY": ""}):
                pr_testsuite.main(["report", "--pr", "12", "--run-id", "1", "--run-url", "u", "--images",
                                   json.dumps([{"image": "dakota", "ref": REF}]), "--tag", "pr-12",
                                   "--suites", "smoke,common", "--head-sha", "f" * 40,
                                   "--results", str(Path(temp) / "none"), "--out", str(out)])
            upload.assert_not_called()
            self.assertNotIn("<img", out.read_text())

    def test_closed_pr_gets_no_upload_and_no_comment(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "comment.md"
            closed = mock.Mock(stdout="closed\n")
            with mock.patch.object(pr_testsuite, "run", return_value=closed), \
                    mock.patch.object(pr_testsuite, "gh_jobs") as jobs, \
                    mock.patch.object(pr_testsuite, "upload_shot") as upload, \
                    mock.patch.dict("os.environ", {"R2_ACCESS_KEY": "k", "R2_SECRET_KEY": "s", "R2_ENDPOINT": "e"}):
                code = pr_testsuite.main(["report", "--pr", "12", "--run-id", "1", "--run-url", "u", "--images",
                                          json.dumps([{"image": "dakota", "ref": REF}]), "--tag", "pr-12",
                                          "--suites", "smoke,common", "--head-sha", "f" * 40,
                                          "--results", temp, "--out", str(out)])
            self.assertEqual(code, 0)
            jobs.assert_not_called()
            upload.assert_not_called()
            self.assertFalse(out.exists())


if __name__ == "__main__":
    unittest.main()
