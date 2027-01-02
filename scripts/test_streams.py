#!/usr/bin/env python3
"""Offline tests for scripts/streams.py, with real Git repositories and no network."""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from unittest import mock

from scripts import streams
from scripts.streams import PullRequest

WORKFLOWS = streams.ROOT / ".github/workflows"
NOW = datetime(2027, 3, 1, tzinfo=timezone.utc)
SHA = "a" * 40


def pull(number: int, branch: str, **changes) -> PullRequest:
    values = dict(number=number, branch=branch, head=SHA, base="testing", fork=False, draft=True, labelled=True,
                  labelled_at=f"2027-01-{number:02}T00:00:00Z")
    return PullRequest(**{**values, **changes})


def closed(number: int, branch: str, days: int, **changes) -> PullRequest:
    when = (NOW - timedelta(days=days)).isoformat().replace("+00:00", "Z")
    return pull(number, branch, closed_at=when, **changes)


class Names(unittest.TestCase):
    def test_name_is_the_branch_without_its_prefix(self) -> None:
        self.assertEqual(streams.stream_name("feat/apparmor"), "apparmor")
        self.assertEqual(streams.stream_name("exp/gnome-52"), "gnome-52")

    def test_other_branches_have_no_stream(self) -> None:
        for branch in ("apparmor", "fix/apparmor", "feat/a/b", "feat/Apparmor", "feat/a_b", "feat/-a", "feat/",
                       "feat/" + "a" * 41, "feat/a\n"):
            with self.subTest(branch=branch):
                self.assertEqual(streams.stream_name(branch), "")

    def test_existing_tags_are_reserved(self) -> None:
        for name in ("stable", "stable-20270101", "testing", "next", "btw", "latest", "main", "pr-12", "sysext-test",
                     "sysext-bootstrap", "aarch64", "sha256-abc", "20270101", "abcdef1", SHA):
            with self.subTest(name=name):
                self.assertEqual(streams.stream_name(f"feat/{name}"), "")

    def test_names_that_only_start_like_a_reserved_one(self) -> None:
        for name in ("nextcloud", "stabler", "print", "experimental-streams"):
            self.assertEqual(streams.stream_name(f"feat/{name}"), name)


class Admit(unittest.TestCase):
    def test_limit_counts_permanent_streams_and_keeps_the_oldest(self) -> None:
        pulls = [pull(n, f"feat/s{n}") for n in (4, 2, 3, 1)]
        live, refused = streams.admit(pulls)
        self.assertEqual([p.number for p in live], [1, 2, 3])
        self.assertIn("4 streams are already live (sysext-test, s1, s2, s3)", refused[4])

    def test_label_time_decides_not_the_pr_number(self) -> None:
        pulls = [pull(n, f"feat/s{n}") for n in (2, 3, 4)] + [pull(1, "feat/s1", labelled_at="2027-02-01T00:00:00Z")]
        self.assertEqual(list(streams.admit(pulls)[1]), [1])

    def test_a_label_missing_from_the_timeline_sorts_last(self) -> None:
        pulls = [pull(n, f"feat/s{n}") for n in (2, 3, 4)] + [pull(1, "feat/s1", labelled_at="")]
        self.assertEqual(list(streams.admit(pulls)[1]), [1])

    def test_refusals(self) -> None:
        pulls = [pull(1, "feat/same"), pull(2, "exp/same"), pull(3, "feat/fork", fork=True),
                 pull(4, "feat/base", base="next"), pull(5, "fix/name"), pull(6, "feat/ready", draft=False)]
        live, refused = streams.admit(pulls)
        self.assertEqual([p.number for p in live], [1])
        for number, reason in {2: "#1 already publishes :same", 3: "fork", 4: "must target testing",
                               5: "cannot be a stream", 6: "must be a draft"}.items():
            self.assertIn(reason, refused[number])

    def test_refused_and_paused_prs_take_no_slot(self) -> None:
        pulls = [pull(1, "fix/bad"), pull(2, "feat/paused", labelled=False)] + \
            [pull(n, f"feat/s{n}") for n in (3, 4, 5)]
        self.assertEqual([p.number for p in streams.admit(pulls)[0]], [3, 4, 5])


class Retiring(unittest.TestCase):
    def numbers(self, closed_pulls, open_pulls=()) -> list[int]:
        return [p.number for p in streams.retiring(closed_pulls, list(open_pulls), NOW)]

    def test_closed_streams_even_when_paused_first(self) -> None:
        self.assertEqual(self.numbers([closed(1, "feat/a", 1), closed(2, "feat/b", 2, labelled=False)]), [1, 2])

    def test_never_labelled_reserved_forked_and_old_prs_are_left_alone(self) -> None:
        self.assertEqual(self.numbers([
            closed(1, "feat/a", 1, labelled=False, labelled_at=""), closed(2, "feat/testing", 1),
            closed(3, "feat/c", 1, fork=True), closed(4, "feat/d", 91), closed(5, "feat/e", 1, base="next")]), [])

    def test_a_name_an_open_pr_uses_is_left_alone(self) -> None:
        self.assertEqual(self.numbers([closed(1, "feat/a", 1)], [pull(2, "exp/a", labelled=False)]), [])

    def test_newest_closed_pr_decides(self) -> None:
        self.assertEqual(self.numbers([closed(1, "feat/a", 40), closed(2, "feat/a", 5)]), [2])


class RetireImage(unittest.TestCase):
    """Against a fake registry: tag -> what skopeo reports."""

    def retire(self, tags: dict, target: PullRequest, *, merged_in: bool = True, unlisted: int = 0):
        reference = "ghcr.io/projectbluefin/dakota"
        store = {f"{reference}:{tag}": {"Digest": digest, "Labels": {}} for tag, digest in tags.items()}
        deleted = []
        listings = iter([False] * unlisted)

        def copy(source, destination, digest):
            store[destination] = {"Digest": digest}

        def versions(image):
            by_digest: dict = {}
            for name, found in store.items():
                by_digest.setdefault(found["Digest"], []).append(name.rsplit(":", 1)[1])
            return [{"id": d, "digest": d, "tags": t} for d, t in by_digest.items()] if next(listings, True) else []

        with mock.patch.multiple(streams, inspect=store.get, copy=copy, package_versions=versions,
                                 delete_version=lambda image, version: deleted.append(version),
                                 contains=lambda *_: merged_in), \
                mock.patch.dict(os.environ, GITHUB_REPOSITORY="projectbluefin/dakota"), \
                mock.patch.object(streams.time, "sleep"):
            result = streams.retire_image("dakota", target, NOW)
        return result, {name.rsplit(":", 1)[1]: found["Digest"] for name, found in store.items()}, deleted

    def test_follows_testing_first(self) -> None:
        result, tags, deleted = self.retire({"testing": "t", "a": "old"}, closed(1, "feat/a", 3))
        self.assertEqual((result, tags["a"], deleted), ("follows testing", "t", []))

    def test_waits_until_testing_has_the_merge(self) -> None:
        target = closed(1, "feat/a", 0, merge_commit=SHA)
        result, tags, _ = self.retire({"testing": "t", "a": "old"}, target, merged_in=False)
        self.assertIn("waiting", result)
        self.assertEqual(tags["a"], "old")
        self.assertEqual(self.retire({"testing": "t", "a": "old"}, target)[1]["a"], "t")

    def test_removal_never_deletes_testings_image(self) -> None:
        # Both tags share one GHCR version, so deleting it would take testing down.
        result, tags, deleted = self.retire({"testing": "t", "a": "t"}, closed(1, "feat/a", 30))
        self.assertEqual((result, tags["testing"]), ("removed", "t"))
        self.assertEqual([version["tags"] for version in deleted], [["a"]])
        self.assertNotEqual(deleted[0]["digest"], "t")

    def test_removal_waits_for_ghcr_to_list_the_empty_image(self) -> None:
        result, _, deleted = self.retire({"testing": "t", "a": "t"}, closed(1, "feat/a", 30), unlisted=4)
        self.assertEqual((result, len(deleted)), ("removed", 1))

    def test_removal_fails_when_the_empty_image_is_never_listed(self) -> None:
        with self.assertRaisesRegex(streams.StepFailed, "does not list"):
            self.retire({"testing": "t", "a": "t"}, closed(1, "feat/a", 30), unlisted=5)

    def test_a_removed_or_never_published_tag_is_done(self) -> None:
        self.assertEqual(self.retire({"testing": "t"}, closed(1, "feat/a", 3))[0], "gone")


class Placeholder(unittest.TestCase):
    def test_layout_is_consistent_repeatable_and_unique_to_the_name(self) -> None:
        files = streams.placeholder("a")
        for path, data in files.items():
            if path.startswith("blobs/"):
                self.assertEqual(path.rsplit("/", 1)[1], streams.hashlib.sha256(data).hexdigest())
        self.assertEqual(files, streams.placeholder("a"))
        self.assertNotEqual(streams.placeholder_digest(files), streams.placeholder_digest(streams.placeholder("b")))


class Promote(unittest.TestCase):
    def promote(self, pulls, found):
        args = argparse.Namespace(pr=1, head_sha=SHA)
        with mock.patch.multiple(streams, pull_requests=lambda states: pulls, registry_login=mock.DEFAULT,
                                 inspect=lambda reference: found(reference), copy=mock.DEFAULT,
                                 output=mock.DEFAULT, summary=mock.DEFAULT) as mocks, \
                mock.patch.dict(os.environ, GITHUB_REPOSITORY="projectbluefin/dakota"):
            try:
                streams.promote(args)
            finally:
                self.copies = [call.args[1] for call in mocks["copy"].call_args_list]
                self.outputs = mocks["output"].call_args_list

    def built(self, reference: str, revision: str = SHA) -> dict:
        return {"Digest": "sha256:" + "1" * 64, "Labels": {streams.REVISION_LABEL: revision}}

    def test_moves_every_image(self) -> None:
        self.promote([pull(1, "feat/a")], self.built)
        self.assertEqual(self.copies, [f"ghcr.io/projectbluefin/{name}:a" for name in
                                       ("dakota", "dakota-nvidia", "dakota-gaming", "dakota-nvidia-gaming")])
        self.assertEqual(self.outputs, [mock.call("name", "a")])

    def test_one_missing_or_stale_image_moves_nothing(self) -> None:
        for bad in (None, self.built("", "b" * 40)):
            with self.subTest(bad=bad), self.assertRaises(streams.StepFailed):
                self.promote([pull(1, "feat/a")],
                             lambda ref: bad if "nvidia-gaming" in ref else self.built(ref))
            self.assertEqual(self.copies, [])

    def test_a_pr_paused_closed_or_pushed_to_during_the_build_moves_nothing(self) -> None:
        for pulls in ([], [pull(1, "feat/a", labelled=False)], [pull(1, "feat/a", head="b" * 40)]):
            with self.subTest(pulls=pulls):
                self.promote(pulls, self.built)
                self.assertEqual((self.copies, self.outputs), ([], []))


class Sync(unittest.TestCase):
    PATTERNS = ["elements/**"]

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        environment = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
        for role in ("AUTHOR", "COMMITTER"):
            environment |= {f"GIT_{role}_NAME": "Fixture", f"GIT_{role}_EMAIL": "fixture@example.invalid"}
        patcher = mock.patch.dict(os.environ, environment, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(os.chdir, os.getcwd())
        self.origin, self.dev, self.runner = root / "origin.git", root / "dev", root / "runner"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "testing", self.origin], check=True)
        subprocess.run(["git", "init", "-q", "-b", "testing", self.dev], check=True)
        self.git("remote", "add", "origin", str(self.origin))
        self.commit("elements/a.bst", "base\n")
        self.git("push", "-q", "origin", "testing")
        self.git("checkout", "-q", "-b", "feat/a")
        self.head = self.commit("elements/b.bst", "experiment\n")
        self.git("push", "-q", "origin", "feat/a")
        self.git("checkout", "-q", "testing")
        subprocess.run(["git", "clone", "-q", self.origin, self.runner], check=True)
        os.chdir(self.runner)

    def git(self, *arguments: str) -> str:
        return subprocess.run(["git", *arguments], cwd=self.dev, check=True, text=True,
                              capture_output=True).stdout.strip()

    def commit(self, path: str, text: str) -> str:
        target = self.dev / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
        self.git("add", path)
        self.git("commit", "-q", "-m", path)
        return self.git("rev-parse", "HEAD")

    def on_testing(self, path: str, text: str) -> str:
        commit = self.commit(path, text)
        self.git("push", "-q", "origin", "testing")
        return commit

    def remote_head(self) -> str:
        return self.git("ls-remote", "origin", "refs/heads/feat/a").split("\t")[0]

    def sync(self) -> tuple[str, mock.Mock]:
        with mock.patch.object(streams, "alert") as alert:
            return streams.sync_branch(pull(1, "feat/a"), self.PATTERNS), alert

    def test_rebases_onto_testing_without_a_merge_commit(self) -> None:
        testing = self.on_testing("elements/a.bst", "newer\n")
        self.assertIn("rebased", self.sync()[0])
        self.git("fetch", "-q", "origin")
        self.assertEqual(self.git("rev-list", "--parents", "-n1", "origin/feat/a").split()[1:], [testing])
        self.assertEqual(self.git("show", "origin/feat/a:elements/b.bst"), "experiment")

    def test_skips_changes_that_do_not_reach_the_image(self) -> None:
        self.on_testing("docs/x.md", "x\n")
        self.assertIn("no image change", self.sync()[0])
        self.assertEqual(self.remote_head(), self.head)
        # A later image change still counts, whatever landed in between.
        self.on_testing("elements/a.bst", "newer\n")
        self.on_testing("docs/y.md", "y\n")
        self.assertIn("rebased", self.sync()[0])

    def test_conflict_pushes_nothing_and_names_the_files(self) -> None:
        self.on_testing("elements/b.bst", "other\n")
        result, alert = self.sync()
        self.assertIn("conflict", result)
        self.assertEqual(self.remote_head(), self.head)
        self.assertIn("- `elements/b.bst`", alert.call_args.args[3])
        # The checkout is usable for the next stream.
        self.assertEqual(subprocess.run(["git", "status", "--porcelain"], capture_output=True).stdout, b"")

    def test_a_push_during_the_sync_wins(self) -> None:
        self.on_testing("elements/a.bst", "newer\n")
        real, pushed = streams.git, []

        def racing(*arguments, **options):
            if arguments[0] == "push":
                self.git("checkout", "-q", "feat/a")
                pushed.append(self.commit("elements/c.bst", "mine\n"))
                self.git("push", "-q", "origin", "feat/a")
            return real(*arguments, **options)

        with mock.patch.object(streams, "git", racing):
            self.assertIn("pushed to during the sync", self.sync()[0])
        self.assertEqual(self.remote_head(), pushed[0])

    def test_an_experiment_already_on_testing_is_not_emptied(self) -> None:
        self.on_testing("elements/a.bst", "newer\n")
        self.on_testing("elements/b.bst", "experiment\n")
        self.assertIn("close the PR", self.sync()[0])
        self.assertEqual(self.remote_head(), self.head)

    def test_one_failure_does_not_stop_the_others(self) -> None:
        seen = []

        def sync_branch(target, patterns):
            seen.append(target.number)
            if target.number == 1:
                raise streams.StepFailed("broken")
            return "ok"

        with mock.patch.multiple(streams, sync_branch=sync_branch, summary=mock.DEFAULT,
                                 pull_requests=lambda states: [pull(1, "feat/a"), pull(2, "feat/b")]), \
                self.assertRaisesRegex(streams.StepFailed, "#1: broken"):
            streams.sync(argparse.Namespace())
        self.assertEqual(seen, [1, 2])


class Alerts(unittest.TestCase):
    def action(self, comments, key: str, kind: str = "conflict") -> tuple[str, int]:
        return streams.alert_action(
            [{"id": number, "body": streams.marker(*mark) + "\ntext",
              "created": (NOW - timedelta(days=days)).isoformat()} for number, mark, days in comments], kind, key, NOW)

    def test_a_new_problem_gets_a_new_comment(self) -> None:
        self.assertEqual(self.action([], "a"), ("post", 0))
        self.assertEqual(self.action([(1, ("conflict", "a"), 1)], "b"), ("post", 0))
        # Also when the same one comes back after it was fixed.
        self.assertEqual(self.action([(1, ("conflict", streams.RESOLVED), 1)], "a"), ("post", 0))

    def test_the_same_problem_is_quiet_until_the_reminder(self) -> None:
        self.assertEqual(self.action([(1, ("conflict", "a"), 13)], "a"), ("", 0))
        self.assertEqual(self.action([(1, ("conflict", "a"), 14)], "a"), ("post", 0))
        self.assertEqual(self.action([(1, ("conflict", "a"), 20), (2, ("conflict", "a"), 6)], "a"), ("", 0))

    def test_the_end_of_a_problem_edits_its_newest_comment(self) -> None:
        self.assertEqual(self.action([(1, ("conflict", "a"), 9), (2, ("conflict", "b"), 1)], streams.RESOLVED), ("edit", 2))
        self.assertEqual(self.action([(1, ("conflict", streams.RESOLVED), 1)], streams.RESOLVED), ("", 0))
        self.assertEqual(self.action([], streams.RESOLVED), ("", 0))

    def test_kinds_do_not_affect_each_other(self) -> None:
        self.assertEqual(self.action([(1, ("build", "a"), 1)], streams.RESOLVED), ("", 0))
        self.assertEqual(self.action([(1, ("build", "a"), 1)], "a"), ("post", 0))

    def report(self, failed: str = "", published: str = "", **changes) -> list:
        with mock.patch.multiple(streams, pull_requests=lambda states: [pull(1, "feat/a", **changes)],
                                 alert=mock.DEFAULT) as mocks:
            streams.report(argparse.Namespace(pr=1, failed=failed, published=published))
        return mocks["alert"].call_args_list

    def test_report(self) -> None:
        number, kind, key, text = self.report("pr-image pr-test")[0].args
        self.assertEqual((number, kind, key), (1, "build", "pr-image pr-test"))
        self.assertIn("`pr-image`, `pr-test`", text)
        self.assertEqual(self.report(published="a")[0].args[2], streams.RESOLVED)
        # Nothing failed, but nothing was published either.
        self.assertEqual(self.report(), [])
        self.assertEqual(self.report("build", labelled=False), [])


class Parse(unittest.TestCase):
    def test_reads_the_newest_time_the_label_was_added(self) -> None:
        def event(name, when):
            return {"createdAt": when, "label": name and {"name": name}}
        parsed = streams.parse({
            "number": 1, "headRefName": "feat/a", "headRefOid": SHA, "baseRefName": "testing",
            "isCrossRepository": False, "isDraft": True, "closedAt": None, "mergeCommit": None,
            "labels": {"nodes": [{"name": "stream/next"}]},
            "timelineItems": {"nodes": [event("stream", "2027-01-02T00:00:00Z"), event("stream", "2027-01-01T00:00:00Z"),
                                        event("build", "2027-01-09T00:00:00Z"), event(None, "2027-01-09T00:00:00Z")]}})
        self.assertEqual((parsed.labelled, parsed.labelled_at), (False, "2027-01-02T00:00:00Z"))


class Workflows(unittest.TestCase):
    def test_every_build_gate_accepts_both_labels(self) -> None:
        build = (WORKFLOWS / "build.yml").read_text()
        gates = [line for line in build.splitlines() if "labels.*.name, 'build')" in line]
        self.assertEqual(len(gates), 4)
        # An unrelated label must neither build nor pass for a newer build.
        self.assertEqual(sum("github.event.action != 'labeled' ||" in line for line in gates), 2)
        title = re.search(r"format\('(No build, label )\{0\}'", build)
        self.assertIsNotNone(title)
        self.assertIn(f'startswith(\\"{title[1]}\\")', build)
        for line in gates:
            self.assertIn("labels.*.name, 'stream')", line)

    def test_a_stream_moves_only_after_every_image_and_test(self) -> None:
        job = streams.check_publish_workflow.job_body((WORKFLOWS / "build.yml").read_text(), "stream-promote")
        for needed in ("stream-check", "pr-image", "pr-test"):
            self.assertIn(f"needs.{needed}.result == 'success'", job)

    def test_stream_isos_follow_the_stream(self) -> None:
        build = (WORKFLOWS / "build.yml").read_text()
        self.assertIn("FOLLOW: ${{ needs.stream-check.outputs.name || env.PR_TAG }}", build)
        self.assertIn('--tag "$FOLLOW" --name "$ISO_NAME"', build)

    def test_sync_pushes_with_a_token_that_starts_builds(self) -> None:
        sync = (WORKFLOWS / "sync-streams.yml").read_text()
        self.assertIn("token: ${{ steps.app-token.outputs.token }}", sync)

    def test_autoupdate_does_not_merge_into_stream_branches(self) -> None:
        self.assertIn('select(any(.labels[]; .name == "stream") | not)', (WORKFLOWS / "pr-autoupdate.yml").read_text())

    def test_the_stream_picker_lists_only_live_streams(self) -> None:
        recipe = (streams.ROOT / "files/just-overrides/system.just").read_text()
        query = re.search(r"jq -r '(\.\[\]\n.+?)' 2>/dev/null", recipe, re.S)
        self.assertIsNotNone(query)

        def listed(**changes) -> str:
            entry = {"draft": True, "title": "feat: a\tb", "labels": [{"name": "stream"}], "base": {"ref": "testing"},
                     "head": {"ref": "feat/a", "repo": {"full_name": "projectbluefin/dakota"}}, **changes}
            return subprocess.run(["jq", "-r", query[1]], input=json.dumps([entry]), text=True,
                                  capture_output=True, check=True).stdout

        self.assertEqual(listed(), "a: experiment, feat: ab\n")
        fork = {"ref": "feat/a", "repo": {"full_name": "someone/dakota"}}
        for changes in ({"draft": False}, {"base": {"ref": "next"}}, {"labels": [{"name": "stream/next"}]},
                        {"head": fork}, {"head": {**fork, "repo": None}}):
            with self.subTest(changes=changes):
                self.assertEqual(listed(**changes), "")

    def test_the_stream_picker_uses_the_same_branch_pattern(self) -> None:
        recipe = (streams.ROOT / "files/just-overrides/system.just").read_text()
        pattern = re.search(r'capture\("\^\(feat\|exp\)/\(\?<name>(.+?)\)\$"\)', recipe)
        self.assertIsNotNone(pattern)
        self.assertIn(pattern[1], streams.BRANCH.pattern)


if __name__ == "__main__":
    unittest.main()
