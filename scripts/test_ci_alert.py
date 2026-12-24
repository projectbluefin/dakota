#!/usr/bin/env python3
"""Regression coverage for #1927's scheduled workflow failure alerting."""

import json
from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import ci_alert  # noqa: E402


class CoverageTests(unittest.TestCase):
    def test_every_scheduled_workflow_is_listed(self) -> None:
        scheduled = ci_alert.scheduled_workflows()
        self.assertTrue(scheduled)
        listed = ci_alert.workflow_run_names(ci_alert.WORKFLOWS / "ci-alert.yml")
        self.assertEqual(set(listed), scheduled)
        self.assertEqual(len(listed), len(set(listed)))

    def test_workflow_passes_name_only_through_env(self) -> None:
        workflow = (ci_alert.WORKFLOWS / "ci-alert.yml").read_text()
        self.assertIn("github.event.workflow_run.event == 'schedule'", workflow)
        self.assertIn("issues: write", workflow)
        self.assertIn("WF_TITLE: ${{ format('[ci] {0} scheduled run failed', github.event.workflow_run.name) }}", workflow)
        self.assertIn("RUN_BRANCH: ${{ github.event.workflow_run.head_branch }}", workflow)
        self.assertIn("run: python3 scripts/ci_alert.py", workflow)
        self.assertNotIn("github.event.workflow_run.name", workflow.split("    steps:", 1)[1])


class AlertActionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.issues: list[dict] = []
        self.newer = False
        self.head = "sha-head"

        self.orig_gh = ci_alert.gh
        self.orig_head = ci_alert.head_sha
        self.orig_newer = ci_alert.has_newer_scheduled_run

        def fake_gh(*args: str) -> str:
            self.calls.append(args)
            if args[:2] == ("issue", "list"):
                return json.dumps(self.issues)
            return ""

        ci_alert.gh = fake_gh
        ci_alert.head_sha = lambda repo, branch="testing": self.head
        ci_alert.has_newer_scheduled_run = lambda repo, wf, run: self.newer
        self.addCleanup(setattr, ci_alert, "gh", self.orig_gh)
        self.addCleanup(setattr, ci_alert, "head_sha", self.orig_head)
        self.addCleanup(setattr, ci_alert, "has_newer_scheduled_run", self.orig_newer)

    def test_failure_creates_comments_then_reopens_one_issue(self) -> None:
        title = ci_alert.alert_title("Build ISO")
        self.assertEqual(title, "[ci] Build ISO scheduled run failed")
        self.assertEqual(
            ci_alert.act("org/repo", title, "failure", "https://run/1", "sha1", "1", "10"),
            "created",
        )
        self.assertTrue(any(call[:5] == ("issue", "create", "--repo", "org/repo", "--title") and call[5] == title for call in self.calls))
        # Existing OPEN issue only gets a comment, not a redundant reopen.
        self.issues = [{"number": 7, "title": title, "state": "OPEN"}]
        self.calls.clear()
        self.assertEqual(
            ci_alert.act("org/repo", title, "failure", "https://run/2", "sha2", "1", "11"),
            "commented",
        )
        self.assertNotIn(("issue", "reopen", "7", "--repo", "org/repo"), self.calls)
        self.assertIn(("issue", "comment", "7", "--repo", "org/repo", "--body", "https://run/2"), self.calls)
        # Existing CLOSED issue gets reopened and commented.
        self.issues = [{"number": 7, "title": title, "state": "CLOSED"}]
        self.calls.clear()
        self.assertEqual(
            ci_alert.act("org/repo", title, "failure", "https://run/3", "sha3", "1", "12"),
            "reopened",
        )
        self.assertIn(("issue", "reopen", "7", "--repo", "org/repo"), self.calls)
        self.assertIn(("issue", "comment", "7", "--repo", "org/repo", "--body", "https://run/3"), self.calls)

    def test_duplicate_issues_fail_loudly(self) -> None:
        title = ci_alert.alert_title("Prow")
        self.issues = [
            {"number": 3, "title": title, "state": "OPEN"},
            {"number": 4, "title": title, "state": "CLOSED"},
        ]
        with self.assertRaises(RuntimeError):
            ci_alert.act("org/repo", title, "failure", "https://run/1", "sha1", "1", "10")

    def test_green_closes_only_open_issue_at_head_sha(self) -> None:
        title = ci_alert.alert_title("Vulnerability Scan")
        self.issues = [{"number": 9, "title": title, "state": "CLOSED"}]
        self.assertEqual(
            ci_alert.act("org/repo", title, "success", "https://run/0", self.head, "1", "9"),
            "ignored",
        )
        self.issues = [{"number": 9, "title": title, "state": "OPEN"}]
        self.assertEqual(
            ci_alert.act("org/repo", title, "success", "https://run/1", "sha-old", "1", "10"),
            "ignored",
        )
        self.assertEqual(
            ci_alert.act("org/repo", title, "success", "https://run/2", self.head, "1", "11"),
            "closed",
        )
        self.assertTrue(any(call[:4] == ("issue", "close", "9", "--repo") for call in self.calls))

    def test_has_newer_scheduled_run_parses_object_payload(self) -> None:
        orig_newer = ci_alert.has_newer_scheduled_run
        ci_alert.has_newer_scheduled_run = self.orig_newer
        orig_fake = ci_alert.gh
        ci_alert.gh = lambda *args: json.dumps({"workflow_runs": [{"id": 20}, {"id": 15}]})
        try:
            self.assertTrue(ci_alert.has_newer_scheduled_run("org/repo", "wf", "10"))
            self.assertFalse(ci_alert.has_newer_scheduled_run("org/repo", "wf", "20"))
        finally:
            ci_alert.gh = orig_fake
            ci_alert.has_newer_scheduled_run = orig_newer

    def test_superseded_cancellation_is_ignored(self) -> None:
        title = ci_alert.alert_title("Nightly next build")
        self.newer = True
        self.assertEqual(
            ci_alert.act("org/repo", title, "cancelled", "https://run/1", "sha1", "1", "10"),
            "ignored",
        )
        self.newer = False
        self.assertEqual(
            ci_alert.act("org/repo", title, "cancelled", "https://run/1", "sha1", "1", "10"),
            "created",
        )


if __name__ == "__main__":
    unittest.main()
