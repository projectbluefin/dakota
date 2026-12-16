#!/usr/bin/env python3
"""Steps of pr-testsuite.yml, and its screenshot cleanup in pr-cleanup.yml.

usage: pr_testsuite.py COMMAND [options]

  plan          decide whether a finished PR build pushed :pr-N images to
                test, and which suites the PR's changed paths call for
  report        write the PR comment for this run's testsuite results
  delete-shots  remove a pull request's screenshots from R2

The testsuite itself runs in projectbluefin/testsuite's e2e.yml. Its
end-of-run fastfetch desktop screenshot, the same capture the Dakota release
notes show, arrives in each suite's e2e-results-* artifact. report uploads one
per image to the bucket the PR ISOs use, so the comment can show it.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pr_test  # noqa: E402
from pr_test import StepFailed, install, missing, output, rclone_environment, run  # noqa: E402

MARKER = "<!-- dakota-pr-testsuite -->"
REGISTRY = "ghcr.io/projectbluefin"
# The images pr-test boots; the gaming images are not tested on PRs.
IMAGES = ("dakota", "dakota-nvidia")
# Every tested PR runs these. A PR's changed paths can add more (SUITE_RULES).
BASELINE = ("smoke", "common")
# Ordered (glob, suites) rules over the PR's changed paths, the same shape as
# projectbluefin/testsuite scripts/vm_validation_plan.py RULES, but over
# Dakota's paths. Every matching rule adds its suites; a path no rule names
# adds nothing beyond the baseline. Suites must be ones e2e.yml boots on
# hosted runners and that work on a digest install (not chairlift, which
# needs a tag to follow).
SUITE_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("*bazaar*", ("software",)),
    ("*flatpak*", ("software",)),
    ("elements/bluefin/brew*.bst", ("developer",)),
    ("elements/bluefin/sudo-linuxbrew-path.bst", ("developer",)),
    ("*podman*", ("developer",)),
    ("*ptyxis*", ("developer",)),
)
# Which suite's screenshot to show, best first. The smoke shards take a
# fastfetch screenshot in after_all; common takes none.
SHOT_ORDER = ("smoke-a", "smoke-b", "smoke-firefox")
SHOT_LIMIT = 10 << 20
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
# A behave scenario passed, or did not run. Any other status (failed,
# error, hook_error, undefined, executing, a missing one) did not pass.
NOT_FAILED_STATUSES = {"passed", "skipped", "untested"}
FAILED_JOBS = {"failure", "timed_out", "cancelled", "startup_failure"}
# Limits that keep the comment readable and under GitHub's 65,536 characters.
NAME_LIMIT = 200
NAMES_PER_IMAGE = 20
BODY_LIMIT = 60000
BUILD_LABEL = "build"
# Characters a scenario or job name could use as Markdown or HTML in the
# comment, written as entities.
ESCAPES = str.maketrans({char: f"&#{ord(char)};" for char in "&|<>`@[]*_#\\"})
# The NVIDIA images force-load the NVIDIA modules, which fail in a VM with
# no NVIDIA GPU, so this scenario fails there on every run until the
# testsuite excuses that case. Drop this once projectbluefin/testsuite
# carries the fix (the smoke "No failed systemd units" VM exemption).
KNOWN_VM_FAILURES = {"dakota-nvidia": {"No failed systemd units at boot"}}


# ── Decisions, kept free of side effects so they can be tested ─────────────

def pr_image_ran(jobs: list[dict]) -> bool:
    """Whether the build run got as far as pushing :pr-N images.

    pr-image is skipped when the build was skipped as stale, failed, or the
    PR carries no build label. It fails as a whole when only the gaming
    images failed, so a failed pr-image may still have pushed the two tested
    here; the revision check in plan settles that per image.
    """
    return any(job.get("name", "").startswith("pr-image") and job.get("conclusion") in ("success", "failure")
               for job in jobs)


def test_ref(image: str, tag: str, digest: str) -> str:
    """ghcr.io/projectbluefin/dakota:pr-12@sha256:...

    The digest pins exactly what this run built; podman pulls by it. The
    tag is kept for the testsuite's names: its screenshot and artifact
    names follow the tag (dakota-pr-12), so they never land on the
    dakota-testing names the release notes read. The testsuite's own v1
    gate boots dakota:testing@sha256:... the same way.
    """
    return f"{REGISTRY}/{image}:{tag}@{digest}"


def suites_for(paths: list[str]) -> list[str]:
    """The suites to run for a PR that changes these paths: the baseline,
    then whatever SUITE_RULES adds, in a stable order."""
    suites = list(BASELINE)
    for path in paths:
        for pattern, extra in SUITE_RULES:
            if fnmatch.fnmatchcase(path, pattern):
                suites += [suite for suite in extra if suite not in suites]
    return suites


def scenario_results(text: str) -> tuple[dict[str, int], list[str], bool]:
    """Scenario counts and the failing scenarios in a behave results.json.

    Returns ({passed, failed, skipped}, failing names, complete). A
    results.json behave did not finish writing is not a list; it is
    reported as incomplete rather than as a pass.
    """
    counts = {"passed": 0, "failed": 0, "skipped": 0}
    try:
        report = json.loads(text)
    except json.JSONDecodeError:
        return counts, [], False
    if not isinstance(report, list):
        return counts, [], False
    names = []
    for feature in report:
        elements = feature.get("elements") if isinstance(feature, dict) else None
        for element in elements if isinstance(elements, list) else []:
            if not isinstance(element, dict) or element.get("type") != "scenario":
                continue
            status = element.get("status")
            if status not in NOT_FAILED_STATUSES:
                counts["failed"] += 1
                names.append(str(element.get("name") or "(unnamed scenario)"))
            elif status == "passed":
                counts["passed"] += 1
            else:
                counts["skipped"] += 1
    return counts, names, True


def is_png(data: bytes) -> bool:
    """Only a PNG of a sane size is published to the public bucket."""
    return data.startswith(PNG_MAGIC) and len(data) <= SHOT_LIMIT


def pick_screenshot(shots: dict[str, Path]) -> Path | None:
    """The screenshot to show for one image, from {suite: path}."""
    for suite in SHOT_ORDER:
        if suite in shots:
            return shots[suite]
    return next((shots[suite] for suite in sorted(shots)), None)


def shot_name(image: str, tag: str) -> str:
    """dakota-pr-12-fastfetch.png"""
    return f"{image}-{tag}-fastfetch.png"


def shot_objects(images: list[str], tag: str) -> list[str]:
    """Every object a pull request's screenshots occupy in the bucket."""
    return [shot_name(image, tag) for image in images]


def image_of_ref(reference: str) -> str:
    """dakota-nvidia for ghcr.io/projectbluefin/dakota-nvidia:pr-12@sha256:..."""
    return reference.split("@", 1)[0].rsplit("/", 1)[-1].split(":", 1)[0]


def job_failures(jobs: list[dict], image: str) -> tuple[list[dict], int]:
    """This run's failed jobs for one image, and how many of its jobs ran.

    The testsuite jobs are nested under the matrix job named after the
    image: "dakota-nvidia / smoke,common / GNOME — smoke-a".
    """
    mine = [job for job in jobs if job.get("name", "").startswith(f"{image} / ")]
    ran = [job for job in mine if job.get("conclusion") not in (None, "skipped")]
    return [job for job in ran if job.get("conclusion") in FAILED_JOBS], len(ran)


def known_failure(image: str, scenario: str) -> bool:
    return scenario in KNOWN_VM_FAILURES.get(image, set())


def suite_of_job(name: str) -> str:
    """smoke-a for "dakota / smoke,common / GNOME — smoke-a"; "" for a job
    that runs no suite (the matrix and compose jobs)."""
    last = name.split(" / ")[-1]
    return last.rsplit(" — ", 1)[1].strip() if " — " in last else ""


def job_problem(job: dict, suites: dict[str, dict]) -> str:
    """Why a failed job's own results do not account for its failure, or ''."""
    suite = suite_of_job(job.get("name", ""))
    if not suite:
        return "failed outside any suite"
    if suite not in suites:
        return "failed without results"
    if not suites[suite]["complete"]:
        return "failed with incomplete results"
    if not suites[suite]["failed"]:
        return "failed though its results show no failing scenario"
    return ""


def unexplained_jobs(result: dict) -> list[tuple[dict, str]]:
    """Failed jobs whose failure no failing scenario in a complete
    results.json accounts for, each with the reason."""
    return [(job, problem) for job in result["failed_jobs"]
            if (problem := job_problem(job, result["suites"]))]


def known_only(result: dict) -> bool:
    """True only when every failure is a known VM failure: every failed job is
    a suite job whose complete results fail only known scenarios, and no
    suite's results fail anything else or are incomplete."""
    image, suites = result["image"], result["suites"]
    if any(not data["complete"] for data in suites.values()):
        return False
    if unexplained_jobs(result):
        return False
    names = [name for data in suites.values() for name in data["failed"]]
    return bool(names) and all(known_failure(image, name) for name in names)


def escape(text: str, limit: int = NAME_LIMIT) -> str:
    """Text from a test run, safe inside a Markdown table cell: one line,
    capped, and with no markup, code spans or @mentions."""
    text = " ".join(str(text).split())
    if len(text) > limit:
        text = text[:limit - 1] + "…"
    # One pass, so an escape's own "&" and "#" are never escaped again.
    text = text.translate(ESCAPES)
    return text


def pull_problem(pull: dict, head_sha: str, repository: str) -> str:
    """Why the PR is not the one the build tested, or ''."""
    head = pull.get("head") or {}
    if head.get("sha") != head_sha:
        return f"its head moved to {head.get('sha')}"
    if (head.get("repo") or {}).get("full_name") != repository:
        return "its branch is not in this repository"
    if BUILD_LABEL not in {label.get("name") for label in pull.get("labels") or []}:
        return f"it no longer carries the {BUILD_LABEL} label"
    return ""


def render(*, head_sha: str, tag: str, run_url: str, suites: str, results: list[dict],
           names_per_image: int = NAMES_PER_IMAGE) -> str:
    """The PR comment.

    results holds one entry per tested image: image, ref, failed_jobs
    ([{name, url}]), jobs_ran, counts ({passed, failed, skipped}), suites
    ({suite: {complete, failed: [names]}}) and shot (a URL or "").
    """
    def verdict(result: dict) -> str:
        if not result["jobs_ran"]:
            return "not run"
        failed_names = [name for data in result["suites"].values() for name in data["failed"]]
        incomplete = any(not data["complete"] for data in result["suites"].values())
        if not (result["failed_jobs"] or failed_names or incomplete):
            return "passed"
        return "known VM failure only" if known_only(result) else "failed"

    verdicts = {result["image"]: verdict(result) for result in results}
    passed = all(v in ("passed", "known VM failure only") for v in verdicts.values())
    footnote = False
    rows = []
    for result in results:
        details = []
        names = [name for _suite, data in sorted(result["suites"].items()) for name in data["failed"]]
        for name in names[:names_per_image]:
            mark = ""
            if known_failure(result["image"], name):
                mark, footnote = " (1)", True
            details.append(f"{escape(name)}{mark}")
        if len(names) > names_per_image:
            details.append(f"and {len(names) - names_per_image} more (see the run)")
        # A failed job its results do not explain is always named: its
        # failure is not in the list above.
        for job, problem in unexplained_jobs(result)[:names_per_image]:
            details.append(f"[{escape(job['name'].split(' / ')[-1])}]({job.get('url', run_url)}) {problem}")
        for suite, data in sorted(result["suites"].items()):
            if not data["complete"]:
                details.append(f"{escape(suite)}: results incomplete")
        digest = result["ref"].rsplit("@", 1)[-1]
        counts = result["counts"]
        rows.append(f"| `{result['image']}:{tag}` `{digest[:19]}` | {verdicts[result['image']]} | "
                    f"{counts['passed']} | {counts['failed']} | {counts['skipped']} | "
                    f"{'<br>'.join(details) or ' '} |")

    total = {key: sum(result["counts"][key] for result in results) for key in ("passed", "failed", "skipped")}
    # Pick one: each line switches this machine to that image.
    switch = "\n\n".join(f"# {result['image']}\nsudo bootc switch {REGISTRY}/{result['image']}:{tag}"
                          for result in results)
    lines = [MARKER,
             f"### Testsuite {'passed' if passed else 'failed'} on `{head_sha[:7]}`: "
             f"{total['passed']} passed, {total['failed']} failed, {total['skipped']} skipped",
             "",
             f"`{suites}` from [projectbluefin/testsuite](https://github.com/projectbluefin/testsuite) on this PR's "
             f"`:{tag}` images, installed by digest. Report only: not a required check, and it does not block merge. "
             f"[Logs and artifacts]({run_url}).",
             "",
             "| Image | Result | Passed | Failed | Skipped | Failing scenarios |",
             "|---|---|---|---|---|---|",
             *rows,
             "",
             "Test it on your machine: switch to one image, then reboot. "
             "`sudo bootc switch --enforce-container-sigpolicy ghcr.io/projectbluefin/dakota:testing` goes back.",
             "",
             "```bash",
             switch,
             "```"]
    if footnote:
        lines += ["",
                  "(1) Expected in CI: the NVIDIA images force-load the NVIDIA modules, which fail in a VM with "
                  "no NVIDIA GPU. The testsuite does not excuse that case yet."]
    shots = [result for result in results if result["shot"]]
    if shots:
        hero, rest = shots[0], shots[1:]
        lines += ["", f"#### `{hero['image']}:{tag}` desktop", "",
                  f'<img src="{hero["shot"]}" alt="{hero["image"]}:{tag} desktop with fastfetch" width="100%">']
        for result in rest:
            lines += ["", f"<details><summary><code>{result['image']}:{tag}</code> desktop</summary>", "",
                      f'<img src="{result["shot"]}" alt="{result["image"]}:{tag} desktop with fastfetch" width="100%">',
                      "", "</details>"]
    body = "\n".join(lines) + "\n"
    if len(body) > BODY_LIMIT and names_per_image > 0:
        # Too long for one comment: list fewer names, then none.
        return render(head_sha=head_sha, tag=tag, run_url=run_url, suites=suites, results=results,
                      names_per_image=names_per_image // 4 if names_per_image > 1 else 0)
    return body[:BODY_LIMIT]


# ── Talking to GitHub, the registry and the bucket ─────────────────────────

def gh_jobs(repository: str, run_id: str, attempt: str = "") -> list[dict]:
    path = f"repos/{repository}/actions/runs/{run_id}"
    path += f"/attempts/{attempt}/jobs" if attempt else "/jobs"
    lines = run(["gh", "api", "--paginate", path, "--jq", ".jobs[] | {name, conclusion, url: .html_url}"],
                capture_output=True, text=True).stdout.splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def results_by_image(root: Path) -> dict[str, list[tuple[str, Path]]]:
    """{image: [(suite, results directory)]} from downloaded e2e-results-* artifacts."""
    found: dict[str, list[tuple[str, Path]]] = {}
    for metadata in sorted(root.glob("*/artifact-metadata.json")):
        try:
            data = json.loads(metadata.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        image, suite = data.get("image", ""), data.get("suite", "")
        if image and suite:
            found.setdefault(image_of_ref(image), []).append((suite, metadata.parent))
    return found


def upload_shot(path: Path, name: str, environment: dict[str, str]) -> str:
    run(["rclone", "copyto", "--log-level", "INFO", "--s3-no-check-bucket", str(path), f"{pr_test.R2_BUCKET}/{name}"],
        env=environment)
    return f"{pr_test.PUBLIC_URL}/{name}"


# ── Commands ──────────────────────────────────────────────────────────────

def plan(args: argparse.Namespace) -> None:
    if not args.pr:
        print("The build run is not for a pull request of this repository; nothing to test.")
        output("images", "[]")
        return
    if not pr_image_ran(gh_jobs(args.repository, args.run_id, args.attempt)):
        print("The build pushed no :pr-N images (no build label, a stale or failed build); nothing to test.")
        output("images", "[]")
        return
    pull = json.loads(run(["gh", "api", f"repos/{args.repository}/pulls/{args.pr}"],
                          capture_output=True, text=True).stdout)
    problem = pull_problem(pull, args.head_sha, args.repository)
    if problem:
        print(f"Not testing PR #{args.pr}: {problem}.")
        output("images", "[]")
        return
    install(missing({"skopeo": pr_test.TOOLS["skopeo"]}))
    tag = f"pr-{args.pr}"
    images = []
    for image in IMAGES:
        reference = f"{REGISTRY}/{image}:{tag}"
        result = subprocess.run(["skopeo", "inspect", "--no-tags", f"docker://{reference}"],
                                capture_output=True, text=True)
        if result.returncode != 0:
            print(f"::warning::{reference} not found; not testing it")
            continue
        inspect = json.loads(result.stdout)
        problem = pr_test.image_problem(inspect, args.head_sha)
        if problem:
            print(f"::warning::{reference} not tested: {problem}")
            continue
        images.append({"image": image, "ref": test_ref(image, tag, inspect["Digest"])})
        print(f"Testing {images[-1]['ref']}")
    paths = run(["gh", "api", "--paginate", f"repos/{args.repository}/pulls/{args.pr}/files", "--jq", ".[].filename"],
                capture_output=True, text=True).stdout.splitlines()
    suites = ",".join(suites_for(paths))
    print(f"Suites: {suites}")
    output("images", json.dumps(images))
    output("tag", tag)
    output("suites", suites)


def report(args: argparse.Namespace) -> None:
    state = run(["gh", "api", f"repos/{args.repository}/pulls/{args.pr}", "--jq", ".state"],
                capture_output=True, text=True).stdout.strip()
    if state != "open":
        # pr-cleanup has already run or is about to: upload nothing it would miss.
        print(f"PR #{args.pr} is {state or 'unknown'}; no screenshots and no comment.")
        return
    tested = json.loads(args.images)
    jobs = gh_jobs(args.repository, args.run_id, args.attempt)
    artifacts = results_by_image(args.results)
    environment = rclone_environment(dict(os.environ))
    if environment is not None:
        install(missing({"rclone": pr_test.TOOLS["rclone"]}))
    else:
        print("::warning::R2 credentials are not configured; the comment will have no screenshots")
    results = []
    for entry in tested:
        image = entry["image"]
        failed_jobs, ran = job_failures(jobs, image)
        suite_results: dict[str, dict] = {}
        counts = {"passed": 0, "failed": 0, "skipped": 0}
        shots: dict[str, Path] = {}
        for suite, directory in sorted(artifacts.get(image, [])):
            results_file = directory / "results.json"
            if results_file.is_file():
                found, names, complete = scenario_results(results_file.read_text(encoding="utf-8", errors="replace"))
                counts = {key: counts[key] + found[key] for key in counts}
                suite_results[suite] = {"complete": complete, "failed": names}
            candidates = sorted(directory.glob("screenshot_*fastfetch*.png")) or sorted(directory.glob("desktop_screenshot.png"))
            if candidates:
                shots[suite] = candidates[0]
        shot_url = ""
        chosen = pick_screenshot(shots)
        if chosen is not None and environment is not None:
            if is_png(chosen.read_bytes()):
                # The query changes per commit so GitHub's image proxy does not
                # show an earlier run's capture under the same object name.
                shot_url = upload_shot(chosen, shot_name(image, args.tag), environment) + f"?sha={args.head_sha[:12]}"
            else:
                print(f"::warning::{chosen} is not a PNG under {SHOT_LIMIT} bytes; not publishing it")
        results.append({"image": image, "ref": entry["ref"], "failed_jobs": failed_jobs, "jobs_ran": ran,
                        "counts": counts, "suites": suite_results, "shot": shot_url})
    body = render(head_sha=args.head_sha, tag=args.tag, run_url=args.run_url, suites=args.suites, results=results)
    args.out.write_text(body, encoding="utf-8")
    pr_test.append("GITHUB_STEP_SUMMARY", body.replace(MARKER, "").strip())


def delete_shots(args: argparse.Namespace) -> None:
    environment = rclone_environment(dict(os.environ))
    if environment is None:
        print("R2 credentials are not configured; nothing to delete")
        return
    install(missing({"rclone": pr_test.TOOLS["rclone"]}))
    present = set(run(["rclone", "lsf", pr_test.R2_BUCKET, "--files-only"], env=environment,
                      capture_output=True, text=True).stdout.split("\n"))
    # Exact names only: this bucket also holds the release ISOs.
    for name in shot_objects(args.images, args.tag):
        if name in present:
            run(["rclone", "deletefile", "--log-level", "INFO", "--s3-no-check-bucket", f"{pr_test.R2_BUCKET}/{name}"],
                env=environment)


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = top.add_subparsers(dest="command", required=True)
    repository = os.environ.get("GITHUB_REPOSITORY", "projectbluefin/dakota")

    sub = commands.add_parser("plan")
    sub.set_defaults(function=plan)
    sub.add_argument("--repository", default=repository)
    sub.add_argument("--run-id", required=True)
    sub.add_argument("--attempt", default="")
    sub.add_argument("--pr", default="")
    sub.add_argument("--head-sha", required=True)

    sub = commands.add_parser("report")
    sub.set_defaults(function=report)
    sub.add_argument("--repository", default=repository)
    sub.add_argument("--pr", required=True)
    sub.add_argument("--run-id", required=True)
    sub.add_argument("--attempt", default="")
    sub.add_argument("--run-url", required=True)
    sub.add_argument("--images", required=True, help="plan's images output")
    sub.add_argument("--tag", required=True)
    sub.add_argument("--suites", required=True, help="plan's suites output")
    sub.add_argument("--head-sha", required=True)
    sub.add_argument("--results", type=Path, required=True, help="the downloaded e2e-results-* artifacts")
    sub.add_argument("--out", type=Path, required=True)

    sub = commands.add_parser("delete-shots")
    sub.set_defaults(function=delete_shots)
    sub.add_argument("--tag", required=True)
    sub.add_argument("--images", nargs="+", required=True)
    return top


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        args.function(args)
    except StepFailed as failure:
        print(f"::error::{failure}")
        return 1
    except subprocess.CalledProcessError as error:
        print(f"::error::{error.cmd[0]} exited with {error.returncode} during {args.command}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
