#!/usr/bin/env python3
"""Regression coverage for #1925's infrastructure-only rerun classifier."""

from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import e2e_infra_rerun as rerun  # noqa: E402


# Trimmed logs modeled on real GitHub Actions output from Dakota runs.
CAS_503_LOG = """##[group]Build OCI images with BuildStream
2026-12-01T10:00:00Z Loading elements
2026-12-01T10:01:00Z [cas.projectbluefin.io] received unexpected HTTP status: 503 Service Unavailable
2026-12-01T10:01:00Z ##[error]Process completed with exit code 1.
##[endgroup]
"""

RUNNER_SHUTDOWN_LOG = """##[group]Chunkify and lint images
2026-12-01T10:02:00Z Chunkifying dakota:latest
2026-12-01T10:02:05Z The runner has received a shutdown signal.
2026-12-01T10:02:05Z ##[error]Process completed with exit code 1.
##[endgroup]
"""

SIGSTORE_502_LOG = """##[group]Sign image
2026-12-01T10:03:00Z cosign sign ghcr.io/projectbluefin/dakota@sha256:...
2026-12-01T10:03:10Z GET https://rekor.sigstore.dev/api/v1/log/entries: 502 Bad Gateway
2026-12-01T10:03:10Z ##[error]Process completed with exit code 1.
##[endgroup]
"""

PRODUCT_FAILURE_LOG = """##[group]Build OCI images with BuildStream
2026-12-01T10:00:00Z [cas.projectbluefin.io] cache hit for freedesktop-sdk.bst
2026-12-01T10:01:00Z ERROR: bluefin/common.bst failed to build: command not found
2026-12-01T10:01:00Z ##[error]Process completed with exit code 1.
##[endgroup]
"""

BOOT_FAILURE_LOG = """##[group]Boot and verify serial contract
2026-12-01T10:01:00Z DAKOTA_BOOT_CONTRACT_FAIL: gdm is not active
2026-12-01T10:01:00Z ##[error]Process completed with exit code 4.
##[endgroup]
"""


class ClassifierTests(unittest.TestCase):
    def test_trim_log_keeps_failing_step_and_drops_other_steps(self) -> None:
        trimmed = rerun.trim_log(
            "##[group]Earlier step\nnoise with 503\n##[endgroup]\n"
            "##[group]Failing step\ncas.projectbluefin.io: 503\n"
            "##[error]Process completed with exit code 1.\n##[endgroup]\n"
            "##[group]Next step\nmore output\n"
        )
        self.assertIn("##[error]", trimmed)
        self.assertIn("cas.projectbluefin.io: 503", trimmed)
        self.assertNotIn("noise with 503", trimmed)
        self.assertNotIn("Next step", trimmed)

    def test_trim_log_without_error_is_empty(self) -> None:
        self.assertEqual(rerun.trim_log("all good\n"), "")

    def test_infrastructure_fixtures_are_classified(self) -> None:
        cases = [
            (CAS_503_LOG, "cas-unavailable"),
            (RUNNER_SHUTDOWN_LOG, "runner-shutdown"),
            (SIGSTORE_502_LOG, "sigstore-5xx"),
        ]
        for log, expected in cases:
            with self.subTest(expected=expected):
                signature, line = rerun.classify(rerun.trim_log(log))
                self.assertEqual(signature, expected)
                self.assertIsNotNone(line)

    def test_product_failures_do_not_match(self) -> None:
        for log in (PRODUCT_FAILURE_LOG, BOOT_FAILURE_LOG):
            with self.subTest(log=log[:60]):
                signature, line = rerun.classify(rerun.trim_log(log))
                self.assertIsNone(signature)
                self.assertIsNone(line)

    def test_earlier_signature_in_successful_step_does_not_match(self) -> None:
        log = (
            "##[group]Retryable network hiccup\n"
            "cas.projectbluefin.io: received unexpected HTTP status: 503\n"
            "##[endgroup]\n"
            "##[group]Compile element\n"
            + PRODUCT_FAILURE_LOG
        )
        self.assertIsNone(rerun.classify(rerun.trim_log(log))[0])

    def test_decide_requires_every_failed_job_to_match(self) -> None:
        jobs = [{"id": 1, "name": "build"}, {"id": 2, "name": "publish"}]
        logs = {1: RUNNER_SHUTDOWN_LOG, 2: SIGSTORE_502_LOG}
        should_rerun, verdicts = rerun.decide(jobs, logs.get)
        self.assertTrue(should_rerun)
        self.assertEqual([v.signature for v in verdicts], ["runner-shutdown", "sigstore-5xx"])

        mixed = {1: RUNNER_SHUTDOWN_LOG, 2: PRODUCT_FAILURE_LOG}
        should_rerun, verdicts = rerun.decide(jobs, mixed.get)
        self.assertFalse(should_rerun)
        self.assertIsNone(verdicts[1].signature)

    def test_decide_with_no_failed_jobs_does_not_rerun(self) -> None:
        should_rerun, verdicts = rerun.decide([], lambda _: "")
        self.assertFalse(should_rerun)
        self.assertEqual(verdicts, [])


    def test_fetch_failed_jobs_parses_paginated_objects(self) -> None:
        page1 = '{"total_count": 2, "jobs": [{"id": 1, "name": "a", "conclusion": "failure"}]}'
        page2 = '{"total_count": 2, "jobs": [{"id": 2, "name": "b", "conclusion": "success"}]}'
        orig_gh = rerun.gh
        rerun.gh = lambda *args: page1 + "\n" + page2
        try:
            failed = rerun.fetch_failed_jobs("org/repo", "123")
        finally:
            rerun.gh = orig_gh
        self.assertEqual([j["id"] for j in failed], [1])


class RerunWorkflowTests(unittest.TestCase):
    def test_workflow_is_first_attempt_only_and_waits_before_rerun(self) -> None:
        workflow = (ROOT / ".github/workflows/rerun-e2e-infra-failures.yml").read_text()
        self.assertIn("github.event.workflow_run.run_attempt == 1", workflow)
        self.assertIn("environment: infra-retry-wait", workflow)
        self.assertIn('needs.classify.outputs.rerun == \'true\'', workflow)
        self.assertIn('gh run rerun "$RUN_ID" --repo "$GH_REPO" --failed', workflow)
        self.assertIn("GH_REPO: ${{ github.repository }}", workflow)
        self.assertNotIn("ref: ${{ github.event.workflow_run.head_sha }}", workflow)
        self.assertIn("scripts/e2e_infra_rerun.py", workflow)
        for name in ("Build Bluefin dakota", "Publish Bluefin dakota"):
            self.assertIn(name, workflow)


if __name__ == "__main__":
    unittest.main()
