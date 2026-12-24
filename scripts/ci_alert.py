#!/usr/bin/env python3
"""One GitHub issue per failing scheduled workflow (#1927).

Suppressed when a newer scheduled run supersedes a cancelled one, reopened
or created on failure, and closed on a green run only when that run's SHA
equals HEAD of testing. Workflow names arrive through env vars, never
interpolated into shell commands.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github/workflows"
LABEL = "ci"


def alert_title(workflow_name: str) -> str:
    return f"[ci] {workflow_name} scheduled run failed"


def scheduled_workflows(directory: Path = WORKFLOWS) -> set[str]:
    """Find workflow `name:` values for every workflow with a `schedule:` trigger."""
    names: set[str] = set()
    for path in sorted(directory.glob("*.yml")):
        lines = path.read_text().splitlines()
        name: str | None = None
        in_on = False
        on_indent = 0
        for line in lines:
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            indent = len(line) - len(line.lstrip())
            stripped = line.strip()
            if match := re.match(r"^name:\s*(.+?)\s*$", stripped):
                if indent == 0:
                    name = match.group(1).strip("'\"")
                continue
            if indent == 0 and stripped == "on:":
                in_on = True
                on_indent = 0
                continue
            if indent == 0 and stripped.startswith(("jobs:", "permissions:", "env:", "concurrency:")):
                in_on = False
            if in_on and indent == on_indent + 2 and stripped == "schedule:":
                if name:
                    names.add(name)
    return names


def workflow_run_names(workflow_path: Path) -> list[str]:
    """Extract `workflow_run.workflows` entries (block or inline list)."""
    text = workflow_path.read_text()
    match = re.search(r"^  workflow_run:\n(?P<body>(?:    .*\n|\s*\n)*)", text, re.M)
    if not match:
        return []
    body = match.group("body")
    inline = re.search(r"^    workflows:\s*\[(?P<list>[^\]]*)\]", body, re.M)
    if inline:
        return [item.strip().strip("'\"") for item in inline.group("list").split(",") if item.strip()]
    block = re.search(r"^    workflows:\s*$\n(?P<items>(?:      - .*\n)+)", body, re.M)
    if not block:
        return []
    return [line.strip()[2:].strip().strip("'\"") for line in block.group("items").splitlines()]


def gh(*args: str) -> str:
    result = subprocess.run(["gh", *args], text=True, capture_output=True, check=False,
                            env=os.environ.copy())
    if result.returncode:
        raise RuntimeError(f"gh {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


def find_alert_issues(repo: str, title: str) -> list[tuple[int, str]]:
    out = gh(
        "issue", "list", "--repo", repo, "--state", "all",
        "--limit", "100", "--search", f'in:title "{title}"',
        "--json", "number,title,state",
    )
    return sorted(
        (int(item["number"]), str(item.get("state", "OPEN")).upper())
        for item in json.loads(out)
        if item["title"] == title
    )


def has_newer_scheduled_run(repo: str, workflow_id: str, run_id: str) -> bool:
    """True when a newer scheduled run exists for this workflow."""
    out = gh(
        "api",
        f"repos/{repo}/actions/workflows/{workflow_id}/runs?event=schedule&per_page=100",
    )
    payload = json.loads(out)
    for run in payload.get("workflow_runs", []):
        if int(run["id"]) > int(run_id):
            return True
    return False


def head_sha(repo: str, branch: str = "testing") -> str:
    return gh("api", f"repos/{repo}/commits/{branch}", "--jq", ".sha").strip()


def act(repo: str, title: str, conclusion: str, run_url: str, run_sha: str,
        workflow_id: str, run_id: str, *, branch: str = "testing",
        skip_cancelled: bool = False) -> str:
    """Perform one alert action; return 'created' | 'reopened' | 'commented' | 'closed' | 'ignored'."""
    if conclusion == "cancelled":
        if skip_cancelled or has_newer_scheduled_run(repo, workflow_id, run_id):
            return "ignored"

    issues = find_alert_issues(repo, title)
    if len(issues) > 1:
        raise RuntimeError(f"duplicate alert issues for '{title}': {[n for n, _ in issues]}")

    if conclusion in ("failure", "cancelled", "timed_out", "action_required"):
        if issues:
            number, state = issues[0]
            if state == "CLOSED":
                gh("issue", "reopen", str(number), "--repo", repo)
                gh("issue", "comment", str(number), "--repo", repo, "--body", run_url)
                return "reopened"
            gh("issue", "comment", str(number), "--repo", repo, "--body", run_url)
            return "commented"
        gh("issue", "create", "--repo", repo, "--title", title,
           "--body", f"Scheduled workflow failed: {run_url}", "--label", LABEL)
        return "created"

    if conclusion == "success":
        if issues and issues[0][1] == "OPEN" and run_sha and run_sha == head_sha(repo, branch):
            gh("issue", "close", str(issues[0][0]), "--repo", repo,
               "--comment", f"Green at {run_sha}: {run_url}")
            return "closed"
    return "ignored"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-coverage", action="store_true",
                        help="verify every scheduled workflow is listed in ci-alert.yml")
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    parser.add_argument("--title", default=os.environ.get("WF_TITLE", ""))
    parser.add_argument("--conclusion", default=os.environ.get("RUN_CONCLUSION", ""))
    parser.add_argument("--run-url", default=os.environ.get("RUN_URL", ""))
    parser.add_argument("--run-sha", default=os.environ.get("RUN_SHA", ""))
    parser.add_argument("--branch", default=os.environ.get("RUN_BRANCH", "testing"))
    parser.add_argument("--workflow-id", default=os.environ.get("WORKFLOW_ID", ""))
    parser.add_argument("--run-id", default=os.environ.get("RUN_ID", ""))
    parser.add_argument("--skip-cancelled", action="store_true")
    args = parser.parse_args(argv)

    if args.check_coverage:
        scheduled = scheduled_workflows()
        listed = set(workflow_run_names(WORKFLOWS / "ci-alert.yml"))
        missing = sorted(scheduled - listed)
        if missing:
            print("Scheduled workflows missing from ci-alert.yml: " + ", ".join(missing),
                  file=sys.stderr)
            return 1
        print(f"All {len(scheduled)} scheduled workflows are covered by ci-alert.yml")
        return 0

    required = ("repo", "title", "conclusion", "run_url", "run_sha", "workflow_id", "run_id")
    missing = [name for name in required if not getattr(args, name)]
    if missing:
        parser.error("missing required inputs: " + ", ".join(missing))
    action = act(args.repo, args.title, args.conclusion, args.run_url, args.run_sha,
                 args.workflow_id, args.run_id, branch=args.branch,
                 skip_cancelled=args.skip_cancelled)
    print(f"ci-alert: {action} ({args.title})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
