#!/usr/bin/env python3
"""Experimental image streams, switched on by the `stream` label on a PR.

usage: streams.py COMMAND [options]

  check --pr N                  refuse a PR that may not publish a stream
  promote --pr N --head-sha SHA point :<name> at the PR's tested :pr-N images
  report --pr N [--failed JOBS] [--published NAME]
                                tell the PR that its stream build failed, or recovered
  sync                          rebase every live stream's branch onto testing
  retire                        move closed streams' tags to testing, then remove them

`check`, `promote` and `report` are steps of build.yml; `sync` and `retire` run nightly
from sync-streams.yml. docs/ci.md describes the whole life of a stream.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import fnmatch
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_publish_workflow  # noqa: E402
import image_variants  # noqa: E402
from pr_test import REVISION_LABEL, StepFailed, image_problem, output, run, runner_temp, summary  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
LABEL = "stream"
BASE = "testing"
# Every live stream is rebuilt on the one build server, mostly overnight.
LIMIT = 4
# Streams with their own workflow. They use the same server, so they count.
PERMANENT = ("sysext-test",)
BRANCH = re.compile(r"(?:feat|exp)/([a-z0-9][a-z0-9-]{0,39})")
# Tags that already mean something in the image repositories: the fixed streams,
# PR images, commit SHAs, dates, signatures and the ARM and sysext builds.
RESERVED = re.compile(
    r"(stable|testing|next|btw|latest|main|aarch64|arm64|x86|sysext|pr|sha256)(-.*)?|[0-9a-f]{7,40}|[0-9]+(-.*)?")
# A closed stream follows testing this long before its tag is removed.
RETIRE_AFTER = timedelta(days=30)
# How far back `retire` looks, so a failed removal is retried for weeks.
RETIRE_WINDOW = timedelta(days=90)
# An unresolved problem is raised again this often, so no stream is forgotten.
REMIND_AFTER = timedelta(days=14)
RESOLVED = "resolved"
QUERY = """
query($owner: String!, $name: String!, $states: [PullRequestState!], $after: String) {
  repository(owner: $owner, name: $name) {
    pullRequests(states: $states, first: 100, after: $after, orderBy: {field: UPDATED_AT, direction: DESC}) {
      pageInfo { hasNextPage endCursor }
      nodes {
        number headRefName headRefOid baseRefName isCrossRepository isDraft updatedAt closedAt
        mergeCommit { oid }
        labels(first: 50) { nodes { name } }
        timelineItems(itemTypes: [LABELED_EVENT], last: 100) {
          nodes { ... on LabeledEvent { createdAt label { name } } }
        }
      }
    }
  }
}
"""


@dataclass(frozen=True)
class PullRequest:
    number: int
    branch: str
    head: str
    base: str
    fork: bool
    draft: bool
    labelled: bool  # has the label now
    labelled_at: str  # when it was last added, '' if it never was
    closed_at: str = ""
    merge_commit: str = ""


# ── Decisions, kept free of side effects so they can be tested ─────────────

def parse(node: dict) -> PullRequest:
    times = [event["createdAt"] for event in node["timelineItems"]["nodes"]
             if (event.get("label") or {}).get("name") == LABEL]
    return PullRequest(
        number=node["number"], branch=node["headRefName"], head=node["headRefOid"],
        base=node["baseRefName"], fork=node["isCrossRepository"], draft=node["isDraft"],
        labelled=any(label["name"] == LABEL for label in node["labels"]["nodes"]),
        labelled_at=max(times, default=""), closed_at=node["closedAt"] or "",
        merge_commit=(node["mergeCommit"] or {}).get("oid", ""))


def stream_name(branch: str) -> str:
    """The stream a branch may publish, or '' when it may not publish one."""
    match = BRANCH.fullmatch(branch)
    return match[1] if match and not RESERVED.fullmatch(match[1]) else ""


def admit(pulls: list[PullRequest]) -> tuple[list[PullRequest], dict[int, str]]:
    """Split the labelled open PRs into live streams and refusals.

    The oldest label wins, so a new stream never pushes out a running one.
    """
    live: list[PullRequest] = []
    refused: dict[int, str] = {}
    names: dict[str, int] = {}
    # A label too new to be in the timeline yet sorts last.
    for pull in sorted((p for p in pulls if p.labelled), key=lambda p: (p.labelled_at or "~", p.number)):
        name = stream_name(pull.branch)
        if pull.fork:
            refused[pull.number] = "a stream needs a branch in this repository, not a fork"
        elif pull.base != BASE:
            refused[pull.number] = f"a stream PR must target {BASE}, not {pull.base}"
        elif not pull.draft:
            # Prow merges a PR as soon as it has lgtm and approved. GitHub never merges a draft.
            refused[pull.number] = "a stream PR must be a draft, so that it cannot merge by accident"
        elif not name:
            refused[pull.number] = (
                f"{pull.branch} cannot be a stream: name the branch feat/<name> or exp/<name>, in lower-case "
                "letters, digits and dashes (40 at most), and not after an existing kind of image tag")
        elif name in names:
            refused[pull.number] = f"#{names[name]} already publishes :{name}"
        elif len(live) + len(PERMANENT) >= LIMIT:
            running = ", ".join([*PERMANENT, *names])
            refused[pull.number] = f"{LIMIT} streams are already live ({running}); pause or close one first"
        else:
            names[name] = pull.number
            live.append(pull)
    return live, refused


def retiring(closed: list[PullRequest], open_pulls: list[PullRequest], now: datetime) -> list[PullRequest]:
    """The newest closed PR of each stream name that no open PR still uses.

    A PR counts when it ever had the label: one that was paused and then
    closed still has a tag to clean up.
    """
    taken = {stream_name(pull.branch) for pull in open_pulls if not pull.fork}
    result: dict[str, PullRequest] = {}
    for pull in sorted(closed, key=lambda p: p.closed_at, reverse=True):
        name = stream_name(pull.branch)
        if (name and name not in taken and pull.labelled_at and not pull.fork and pull.base == BASE
                and now - timestamp(pull.closed_at) < RETIRE_WINDOW):
            result.setdefault(name, pull)
    return list(result.values())


def timestamp(text: str) -> datetime:
    return datetime.fromisoformat(text)


def affects_image(paths: list[str], patterns: list[str]) -> bool:
    return any(fnmatch.fnmatchcase(path, pattern) for path in paths for pattern in patterns)


def conflict_text(name: str, testing: str, since: str, files: list[str]) -> str:
    listed = "\n".join(f"- `{path}`" for path in files)
    return (f"### `:{name}` is not syncing\n\n"
            f"This branch conflicts with `{BASE}` at `{testing[:7]}`:\n\n{listed}\n\n"
            f"Nothing was pushed. `:{name}` stays on its last good image and misses every `{BASE}` update, "
            f"security fixes included, since {since}. Rebase the branch onto `{BASE}` and push it to start "
            "syncing again, or close the PR to retire the stream.")


def failure_text(name: str, failed: list[str], url: str) -> str:
    return (f"### `:{name}` was not updated\n\n"
            f"These jobs failed: {', '.join(f'`{job}`' for job in failed)} ([run]({url})).\n\n"
            f"`:{name}` stays on its last good image until a build passes.")


def marker(kind: str, key: str) -> str:
    return f"<!-- dakota-stream-{kind} {hashlib.sha256(key.encode()).hexdigest()[:12] if key != RESOLVED else key} -->"


def alert_action(comments: list[dict], kind: str, key: str, now: datetime) -> tuple[str, int]:
    """What to do about a problem, or about its end: ('post' | 'edit' | '', comment id).

    GitHub notifies people of new comments, not of edits. A new problem gets a
    new comment, the same problem again stays quiet until the reminder is due,
    and its end is only an edit.
    """
    mine = [item for item in comments if item["body"].startswith(f"<!-- dakota-stream-{kind} ")]
    newest = max(mine, key=lambda item: item["id"], default=None)
    same = newest is not None and newest["body"].startswith(marker(kind, key))
    if key == RESOLVED:
        return ("edit", newest["id"]) if newest and not same else ("", 0)
    if same and now - timestamp(newest["created"]) < REMIND_AFTER:
        return "", 0
    return "post", 0


def placeholder(name: str) -> dict[str, bytes]:
    """The files of an OCI layout holding one empty image, unique to a stream."""
    def blob(data: bytes) -> tuple[str, int]:
        digest = hashlib.sha256(data).hexdigest()
        files[f"blobs/sha256/{digest}"] = data
        return f"sha256:{digest}", len(data)

    def encode(value: dict) -> bytes:
        return json.dumps(value, sort_keys=True).encode()

    files: dict[str, bytes] = {"oci-layout": encode({"imageLayoutVersion": "1.0.0"})}
    kind = "application/vnd.oci.image"
    layer, layer_size = blob(bytes(1024))  # an empty tar archive
    config, config_size = blob(encode({
        "architecture": "amd64", "os": "linux", "rootfs": {"type": "layers", "diff_ids": [layer]},
        "config": {"Labels": {"org.opencontainers.image.title": f"retired stream {name}"}}}))
    manifest, manifest_size = blob(encode({
        "schemaVersion": 2, "mediaType": f"{kind}.manifest.v1+json",
        "config": {"mediaType": f"{kind}.config.v1+json", "digest": config, "size": config_size},
        "layers": [{"mediaType": f"{kind}.layer.v1.tar", "digest": layer, "size": layer_size}]}))
    files["index.json"] = encode({
        "schemaVersion": 2, "manifests": [
            {"mediaType": f"{kind}.manifest.v1+json", "digest": manifest, "size": manifest_size}]})
    return files


def placeholder_digest(files: dict[str, bytes]) -> str:
    return json.loads(files["index.json"])["manifests"][0]["digest"]


# ── GitHub ────────────────────────────────────────────────────────────────

def repository() -> str:
    return os.environ.get("GITHUB_REPOSITORY", "projectbluefin/dakota")


def gh(*arguments: str) -> str:
    return subprocess.run(["gh", "api", *arguments], check=True, stdout=subprocess.PIPE, text=True).stdout


def pull_requests(states: list[str], since: datetime | None = None) -> list[PullRequest]:
    """Every PR in these states, or those updated after `since`."""
    owner, name = repository().split("/")
    found: list[PullRequest] = []
    after: list[str] = []
    while True:
        arguments = ["-f", f"query={QUERY}", "-f", f"owner={owner}", "-f", f"name={name}", *after]
        for state in states:
            arguments += ["-f", f"states[]={state}"]
        page = json.loads(gh("graphql", *arguments))["data"]["repository"]["pullRequests"]
        for node in page["nodes"]:
            if since and timestamp(node["updatedAt"]) < since:
                return found
            found.append(parse(node))
        if not page["pageInfo"]["hasNextPage"]:
            return found
        after = ["-f", f"after={page['pageInfo']['endCursor']}"]


def alert(number: int, kind: str, key: str, text: str) -> None:
    """Report a problem on the PR, or with the key RESOLVED that it is over."""
    base = f"repos/{repository()}/issues"
    existing = [json.loads(line) for line in gh(
        "--paginate", f"{base}/{number}/comments", "--jq",
        '.[] | select(.user.login == "github-actions[bot]") | {id, body, created: .created_at}').splitlines()]
    action, comment = alert_action(existing, kind, key, datetime.now(timezone.utc))
    body = f"{marker(kind, key)}\n{text}"
    if action == "edit":
        gh("--method", "PATCH", f"{base}/comments/{comment}", "-f", f"body={body}")
    elif action == "post":
        gh("--method", "POST", f"{base}/{number}/comments", "-f", f"body={body}")


# ── Registry ──────────────────────────────────────────────────────────────

def images() -> list[str]:
    declaration = image_variants.load(ROOT / image_variants.DECLARATION)
    return [entry["image"] for entry in image_variants.matrix_for(declaration, "stream")]


def image_reference(image: str) -> str:
    return f"ghcr.io/{repository().split('/')[0]}/{image}"


def registry_login() -> None:
    token, actor = os.environ.get("GH_TOKEN", ""), os.environ.get("GH_ACTOR", "")
    if not (token and actor):
        raise StepFailed("GH_TOKEN and GH_ACTOR are needed to reach the image registry")
    credentials = str(runner_temp() / "streams-registry-auth.json")
    run(["skopeo", "login", "ghcr.io", "--username", actor, "--password-stdin", "--authfile", credentials],
        input=token, text=True)
    os.environ["REGISTRY_AUTH_FILE"] = credentials


def inspect(reference: str) -> dict | None:
    """What the registry holds at a tag, or None when the tag does not exist."""
    result = subprocess.run(["skopeo", "inspect", "--retry-times", "3", "--no-tags", f"docker://{reference}"],
                            capture_output=True, text=True)
    if result.returncode == 0:
        return json.loads(result.stdout)
    if "manifest unknown" in result.stderr:
        return None
    raise StepFailed(f"cannot read {reference}: {result.stderr.strip()}")


def revision(found: dict) -> str:
    return (found.get("Labels") or {}).get(REVISION_LABEL, "")


def copy(source: str, destination: str, digest: str) -> None:
    """Point a tag at a digest, and read it back."""
    run(["skopeo", "copy", "--retry-times", "3", "--preserve-digests", source, f"docker://{destination}"])
    found = inspect(destination)
    if not found or found["Digest"] != digest:
        raise StepFailed(f"{destination} points at {found and found['Digest']}, expected {digest}")


def package_versions(image: str) -> list[dict]:
    path = f"/orgs/{repository().split('/')[0]}/packages/container/{image}/versions"
    return [json.loads(line) for line in gh(
        "--paginate", path, "--jq", ".[] | {id, digest: .name, tags: .metadata.container.tags}").splitlines()]


def delete_version(image: str, version: dict) -> None:
    gh("--method", "DELETE", f"/orgs/{repository().split('/')[0]}/packages/container/{image}/versions/{version['id']}")


# ── Commands ──────────────────────────────────────────────────────────────

def check(args: argparse.Namespace) -> None:
    for attempt in range(3):
        live, refused = admit(pull_requests(["OPEN"]))
        if args.pr in refused:
            raise StepFailed(f"#{args.pr} cannot publish a stream: {refused[args.pr]}")
        mine = next((pull for pull in live if pull.number == args.pr), None)
        if mine:
            output("name", stream_name(mine.branch))
            output("images", json.dumps(images()))
            return
        # A label added a moment ago may not be visible yet.
        if attempt < 2:
            time.sleep(5)
    raise StepFailed(f"#{args.pr} is closed or no longer has the {LABEL} label")


def promote(args: argparse.Namespace) -> None:
    live, _ = admit(pull_requests(["OPEN"]))
    mine = next((pull for pull in live if pull.number == args.pr), None)
    # Builds take most of an hour. Pausing, closing or pushing meanwhile wins.
    if not mine or mine.head != args.head_sha:
        print(f"::notice::#{args.pr} was paused, closed or pushed to during this build; no stream tag moved")
        return
    name = stream_name(mine.branch)
    registry_login()
    sources = {}
    for image in images():
        reference = image_reference(image)
        found = inspect(f"{reference}:pr-{args.pr}")
        problem = image_problem(found, args.head_sha) if found else "it does not exist"
        if problem:
            raise StepFailed(f"{reference}:pr-{args.pr} cannot be published: {problem}. No stream tag moved")
        sources[reference] = found["Digest"]
    for reference, digest in sources.items():
        copy(f"docker://{reference}@{digest}", f"{reference}:{name}", digest)
        summary(f"- `{reference}:{name}` `{digest}`")
    output("name", name)


def report(args: argparse.Namespace) -> None:
    mine = next((pull for pull in pull_requests(["OPEN"]) if pull.number == args.pr), None)
    if not mine or not mine.labelled:
        return
    name = stream_name(mine.branch) or mine.branch
    failed = args.failed.split()
    if failed:
        url = f"https://github.com/{repository()}/actions/runs/{os.environ.get('GITHUB_RUN_ID', '')}"
        alert(args.pr, "build", " ".join(failed), failure_text(name, failed, url))
    elif args.published:
        # No failed job is not enough: a build can also be skipped or overtaken.
        alert(args.pr, "build", RESOLVED, f"### `:{name}` is updating again\n\nA later build passed.")


def git(*arguments: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *arguments], check=check, text=True, stdout=subprocess.PIPE)


def sync_branch(pull: PullRequest, patterns: list[str]) -> str:
    """Rebase one stream's branch onto testing and push it. Returns the outcome."""
    name = stream_name(pull.branch)
    remote = f"refs/heads/{pull.branch}"
    git("fetch", "--quiet", "--no-tags", "origin", f"refs/heads/{BASE}")
    testing = git("rev-parse", "FETCH_HEAD").stdout.strip()
    git("fetch", "--quiet", "--no-tags", "origin", remote)
    head = git("rev-parse", "FETCH_HEAD").stdout.strip()
    base = git("merge-base", head, testing).stdout.strip()
    # Measured from the last sync, so skipped nights add up.
    if not affects_image(git("diff", "--name-only", base, testing).stdout.splitlines(), patterns):
        return f"no image change on {BASE}"
    git("checkout", "--quiet", "--detach", head)
    if git("rebase", "--quiet", testing, check=False).returncode:
        files = git("diff", "--name-only", "--diff-filter=U").stdout.splitlines()
        git("rebase", "--abort", check=False)
        if not files:
            raise StepFailed(f"git could not rebase {pull.branch}")
        since = git("show", "--no-patch", "--format=%cs", base).stdout.strip()
        alert(pull.number, "conflict", " ".join(files), conflict_text(name, testing, since, files))
        return f"**conflict** in {', '.join(f'`{path}`' for path in files)}"
    if git("diff", "--quiet", testing, "HEAD", check=False).returncode == 0:
        return f"nothing left that is not on {BASE}; close the PR"
    # Exact lease: a push made during the sync wins over the rebase.
    if git("push", f"--force-with-lease={remote}:{head}", "origin", f"HEAD:{remote}", check=False).returncode:
        if git("ls-remote", "origin", remote).stdout.split("\t")[0] != head:
            return "pushed to during the sync; left for the next one"
        raise StepFailed(f"could not push {pull.branch}")
    alert(pull.number, "conflict", RESOLVED,
          f"### `:{name}` is syncing again\n\nRebased onto `{BASE}` at `{testing[:7]}`.")
    return f"rebased onto `{testing[:7]}`"


def sync(args: argparse.Namespace) -> None:
    patterns = check_publish_workflow.push_paths((ROOT / ".github/workflows/build.yml").read_text())
    if not patterns:
        raise StepFailed("build.yml has no push paths to compare with")
    # The rebased commits keep their authors; only the committer changes.
    os.environ.update(GIT_COMMITTER_NAME="github-actions[bot]",
                      GIT_COMMITTER_EMAIL="41898282+github-actions[bot]@users.noreply.github.com")
    live, refused = admit(pull_requests(["OPEN"]))
    summary("### Stream sync")
    for number, reason in refused.items():
        summary(f"- #{number}: refused, {reason}")
    failures = []
    for pull in live:
        try:
            result = sync_branch(pull, patterns)
        except (StepFailed, subprocess.CalledProcessError) as error:
            # One broken branch must not stop the others.
            failures.append(f"#{pull.number}: {error}")
            result = "**failed**"
        summary(f"- #{pull.number} `:{stream_name(pull.branch)}`: {result}")
    if failures:
        raise StepFailed("; ".join(failures))


def contains(commit: str, ancestor: str) -> bool:
    return git("merge-base", "--is-ancestor", ancestor, commit, check=False).returncode == 0


def retire_image(image: str, pull: PullRequest, now: datetime) -> str:
    """Move one image's stream tag on by one step. Returns the outcome."""
    name = stream_name(pull.branch)
    reference = image_reference(image)
    current = inspect(f"{reference}:{name}")
    if not current:
        return "gone"
    if now - timestamp(pull.closed_at) >= RETIRE_AFTER:
        # GHCR deletes a tag only with the image under it, and that image is
        # testing's. Move the tag to an empty image first, and delete that.
        files = placeholder(name)
        digest = placeholder_digest(files)
        with tempfile.TemporaryDirectory() as directory:
            for path, data in files.items():
                target = Path(directory, path)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
            copy(f"oci:{directory}", f"{reference}:{name}", digest)
        # Until this succeeds the tag holds an empty image, so give GHCR time to
        # list it instead of leaving that for the next night.
        for attempt in range(5):
            if attempt:
                time.sleep(10)
            for version in package_versions(image):
                if version["digest"] == digest and version["tags"] == [name]:
                    delete_version(image, version)
                    return "removed"
        raise StepFailed(f"{reference}:{name} is an empty image, but GHCR does not list it for removal yet")
    target = inspect(f"{reference}:{BASE}")
    if not target:
        raise StepFailed(f"{reference}:{BASE} does not exist")
    if pull.merge_commit and not contains(revision(target), pull.merge_commit):
        return f"waiting for a {BASE} image with the merge"
    if target["Digest"] != current["Digest"]:
        copy(f"docker://{reference}@{target['Digest']}", f"{reference}:{name}", target["Digest"])
    return f"follows {BASE}"


def retire(args: argparse.Namespace) -> None:
    now = datetime.now(timezone.utc)
    pulls = retiring(pull_requests(["CLOSED", "MERGED"], since=now - RETIRE_WINDOW), pull_requests(["OPEN"]), now)
    summary("### Retired streams")
    if not pulls:
        summary("None.")
        return
    registry_login()
    failures = []
    for image in images():
        for pull in pulls:
            try:
                result = retire_image(image, pull, now)
            except (StepFailed, subprocess.CalledProcessError) as error:
                failures.append(f"{image}:{stream_name(pull.branch)}: {error}")
                result = "**failed**"
            summary(f"- #{pull.number} `{image}:{stream_name(pull.branch)}`: {result}")
        # pr-cleanup.yml leaves :pr-N alone while the stream tag shares its image.
        leftovers = {f"pr-{pull.number}" for pull in pulls}
        for version in package_versions(image):
            if len(version["tags"]) == 1 and version["tags"][0] in leftovers:
                delete_version(image, version)
    if failures:
        raise StepFailed("; ".join(failures))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in (check, promote, report, sync, retire):
        sub = commands.add_parser(command.__name__)
        sub.set_defaults(command=command)
        if command in (check, promote, report):
            sub.add_argument("--pr", type=int, required=True)
        if command is promote:
            sub.add_argument("--head-sha", required=True)
        if command is report:
            sub.add_argument("--failed", default="", help="space-separated jobs that failed")
            sub.add_argument("--published", default="", help="the stream this build published, if it did")
    args = parser.parse_args(argv)
    try:
        args.command(args)
    except StepFailed as error:
        print(f"::error::{error}")
        return 1
    except subprocess.CalledProcessError as error:
        print(f"::error::{' '.join(error.cmd[:3])} exited with {error.returncode}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
