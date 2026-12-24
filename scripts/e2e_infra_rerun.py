#!/usr/bin/env python3
"""Classify failed workflow jobs and re-run only known infrastructure failures.

Port of utah's e2e-infra-rerun.py for Dakota (#1925). A run is retried once,
only on its first attempt, and only when *every* failed job's first error step
matches a known transient infrastructure signature. Product failures must
never be retried automatically.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import subprocess
import sys


@dataclass(frozen=True)
class Signature:
    name: str
    pattern: re.Pattern[str]
    evidence: str


SIGNATURES: tuple[Signature, ...] = (
    Signature(
        "runner-shutdown",
        re.compile(r"The runner has received a shutdown signal|lost communication with the server"),
        "lost ephemeral runner / server communication",
    ),
    Signature(
        "cas-unavailable",
        re.compile(r"cas\.projectbluefin\.io\S*.*(?:5\d\d|connection refused|unavailable|no such host)|Remote CAS\S*.*(?:5\d\d|unavailable|connection refused)", re.I),
        "BuildStream remote CAS outage",
    ),
    Signature(
        "sigstore-5xx",
        re.compile(r"(?:rekor|fulcio|tuf-repo-cdn)\.sigstore\.dev\S*.*(?:\b5\d\d\b|Bad Gateway)"),
        "Sigstore transparency / TUF 5xx",
    ),
    Signature(
        "registry-5xx",
        re.compile(r"received unexpected HTTP status: 5\d\d"),
        "GHCR / OCI registry 5xx",
    ),
)

# Raw job logs delimit step boundaries with ##[group] / ##[endgroup]. GitHub
# often prints ##[error] after the tool's own error line, so keep the whole
# failing step around the first ##[error]: back to the preceding step start
# and forward to the step end, bounded to avoid unrelated noise.
ERROR_MARKER = "##[error]"
STEP_BOUNDARY_MARKERS = ("##[endgroup]", "##[group]")
MAX_HEAD_LINES = 40
MAX_TAIL_LINES = 40


@dataclass(frozen=True)
class Verdict:
    job_id: int
    job_name: str
    signature: str | None
    line: str | None


def trim_log(log: str) -> str:
    """Return the failing step around the first ##[error], or '' if none."""
    lines = log.splitlines()
    for idx, line in enumerate(lines):
        if ERROR_MARKER in line:
            start = max(0, idx - MAX_HEAD_LINES)
            for preceding in range(idx - 1, start - 1, -1):
                if "##[group]" in lines[preceding]:
                    start = preceding
                    break
            end = min(len(lines), idx + MAX_TAIL_LINES)
            for following in range(idx + 1, end):
                if any(marker in lines[following] for marker in STEP_BOUNDARY_MARKERS):
                    end = following
                    break
            return "\n".join(lines[start:end])
    return ""


def classify(log: str) -> tuple[str | None, str | None]:
    """Match a trimmed job log against the known infrastructure signatures."""
    for sig in SIGNATURES:
        for line in log.splitlines():
            if sig.pattern.search(line):
                return sig.name, line.strip()
    return None, None


def decide(failed_jobs: list[dict], log_of) -> tuple[bool, list[Verdict]]:
    """Return (should_rerun, verdicts). Every failed job must match a signature."""
    verdicts: list[Verdict] = []
    for job in failed_jobs:
        log = trim_log(log_of(job["id"]))
        signature, line = classify(log)
        verdicts.append(Verdict(job["id"], job["name"], signature, line))
    return bool(verdicts) and all(v.signature for v in verdicts), verdicts


def gh(*args: str) -> str:
    result = subprocess.run(
        ["gh", *args],
        text=True,
        capture_output=True,
        check=False,
        env=os.environ.copy(),
    )
    if result.returncode:
        raise RuntimeError(f"gh {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


def fetch_failed_jobs(repo: str, run_id: str) -> list[dict]:
    text = gh("api", "--paginate", f"repos/{repo}/actions/runs/{run_id}/jobs?per_page=100")
    # --paginate concatenates JSON objects {"total_count": N, "jobs": [...]}.
    decoder = json.JSONDecoder()
    pos = 0
    data = text.strip()
    failed: list[dict] = []
    while pos < len(data):
        while pos < len(data) and data[pos].isspace():
            pos += 1
        if pos >= len(data):
            break
        payload, end = decoder.raw_decode(data, pos)
        jobs = payload.get("jobs", []) if isinstance(payload, dict) else payload
        failed.extend(job for job in jobs if job.get("conclusion") == "failure")
        pos = end
    return failed


def write_outputs(rerun: bool, verdicts: list[Verdict], summary: Path | None) -> None:
    if output_path := os.environ.get("GITHUB_OUTPUT"):
        with Path(output_path).open("a") as handle:
            handle.write(f"rerun={'true' if rerun else 'false'}\n")
    if summary is not None:
        lines = ["## Infrastructure failure classification", ""]
        if not verdicts:
            lines.append("No failed jobs found; no re-run.")
        else:
            for verdict in verdicts:
                if verdict.signature:
                    lines.append(
                        f"- `{verdict.job_name}` (`{verdict.job_id}`): "
                        f"`{verdict.signature}` — `{verdict.line}`"
                    )
                else:
                    lines.append(
                        f"- `{verdict.job_name}` (`{verdict.job_id}`): "
                        "product failure (no infrastructure signature)"
                    )
            lines.append("")
            lines.append("Re-run: **yes**" if rerun else "Re-run: **no**")
        with summary.open("a") as handle:
            handle.write("\n".join(lines) + "\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--summary", type=Path, default=None)
    args = parser.parse_args(argv)
    if not args.repo:
        parser.error("--repo or GITHUB_REPOSITORY is required")

    failed = fetch_failed_jobs(args.repo, args.run_id)
    rerun, verdicts = decide(
        failed,
        lambda job_id: gh(
            "api", "--allow-escape-sequences",
            f"repos/{args.repo}/actions/jobs/{job_id}/logs",
        ),
    )
    write_outputs(rerun, verdicts, args.summary)
    print(f"rerun={str(rerun).lower()} ({len(verdicts)} failed job(s))")
    return 0


if __name__ == "__main__":
    sys.exit(main())
