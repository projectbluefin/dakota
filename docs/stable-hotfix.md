# Cut a stable hotfix

Use this when stable needs a fix without the rest of `testing`. For a normal
release, follow [Stable release](ci.md#stable-release). The release branch
holds the source; the [workflow ref](https://cli.github.com/manual/gh_workflow_run)
selects the workflow code. They are not always the same.

| Step | Run from | What selects the contents |
|---|---|---|
| Build | `release/YYYYMMDD` | Release branch HEAD |
| Publish | `testing` | `source_sha` = full hotfix SHA |
| Preflight and promote | `testing` via `just release` | `sha=` = that same SHA, both times |
| Stable live ISO | Automatic after verified promotion | Hotfix SHA for installer and tools, verified `dakota-nvidia:stable` digest for the OS |

Run each step separately. Wait for the run to finish and inspect its results
before continuing. Record the run URLs, source SHAs and digests. Get explicit
approval before pushing, dispatching workflows or editing a published release.

## 1. Backport only the fix

Find `BUILD_SHA` in the last successful **promotion** run's `freshness-check`
log, not a dry run. Check that all four current `:stable` images have that
`org.opencontainers.image.revision` and record their digests for rollback.
Stop if they disagree. The workflow run's head SHA and older GitHub release
tags can point at `testing` even when a different commit shipped.

Reuse the `release/YYYYMMDD` branch for the stable base, not a new branch
for each hotfix. Its tip must match the promoted commit. If no branch exists,
create it from the verified SHA, not `main` or today's `testing`. Don't reset
a divergent branch.

Cherry-pick the fix directly onto the release branch. For a bundled update,
take only the relevant changes and dependencies. For example, keep the
standard kernel and Hyper-V source pins together and
match `ogc-localversion` to the gaming kernel tag.

Run `just validate`, check the affected variants (including both gaming graphs
for a kernel fix), and review the entire diff against the previous promoted
SHA. After the reviewed commit is pushed, run these commands from its clean
release checkout. Keep the same Bash session and don't advance the branch
mid-release. Stop if `check_release_ref` fails.

```bash
repo=projectbluefin/dakota
branch=$(git branch --show-current)
sha=$(git rev-parse HEAD)
check_release_ref() {
  [[ $branch =~ ^release/[0-9]{8}$ && $sha =~ ^[0-9a-f]{40}$ ]] &&
    [[ $(gh api "repos/$repo/git/ref/heads/$branch" --jq .object.sha) == "$sha" ]]
}
check_release_ref
```

## 2. Build, then publish

Confirm the remote branch tip is `$sha`. Dispatch [Build](../.github/workflows/build.yml):

```bash
check_release_ref && gh workflow run build.yml -R "$repo" --ref "$branch"
```

Check the run's head SHA and both BuildStream logs. Each of `standard` and
`gaming` must have built or retrieved **both** the default and NVIDIA targets.
Optional failures can leave a green run. A release branch build does not
trigger automatic publication.

Dispatch [Publish](../.github/workflows/publish.yml) from `testing` so the
signing identity matches the promotion policy. `source_sha` selects the built
commit. Manual publication skips stream promotion: it must not move `:testing`.

```bash
check_release_ref && gh workflow run publish.yml -R "$repo" --ref testing -f "source_sha=$sha"
```

Check the `Push :<SHA> to GHCR` steps, not the publish run's head SHA.
[Download the artifacts](https://cli.github.com/manual/gh_run_download)
from that exact publish run and inspect all four `digest-<variant>/digest.json`
receipts: `default`, `nvidia`, `gaming` and `nvidia-gaming`. For each:

- Check `sha`, `variant` and `image` against the intended commit and repository
  (`dakota`, `dakota-nvidia`, `dakota-gaming`, `dakota-nvidia-gaming`).
- Use [skopeo inspect](https://github.com/containers/skopeo/blob/main/docs/skopeo-inspect.1.md)
  on `docker://<image>:<SHA>`. Require `Digest` to match the receipt and
  `Labels["org.opencontainers.image.revision"]` to equal the full hotfix SHA.
- [Verify the signature](https://docs.sigstore.dev/cosign/verifying/verify/) on
  `<image>@<digest>` with issuer `https://token.actions.githubusercontent.com`
  and identity `https://github.com/projectbluefin/dakota/.github/workflows/publish.yml@refs/heads/testing`.
  For legacy signatures use the same format fallback as [the ISO workflow](../.github/workflows/build-iso.yml),
  keeping both identity and issuer checks. Stop on any missing or mismatched result.

## 3. Preflight, then obtain promotion approval

```bash
check_release_ref && just release "sha=$sha"
```

This is a remote dry run. The explicit SHA bypasses the successful-publish-run
lookup, so `digest-default` may be missing **in the preflight run**. The
[resolver](../.github/actions/resolve-image-digest/action.yml) can inspect the
SHA tag instead. Require the resolved digest to match the default publish
receipt. Preflight does not verify signatures or all four variants.

**Stop for human approval.** Recheck the four candidate digests and confirm
stable has not changed. Never omit `sha=`: that would select `testing` HEAD.

```bash
check_release_ref && just release --apply "sha=$sha"
```

Wait for [Execute Release](../.github/workflows/execute-release.yml) to finish.
Verify every `:stable` digest against the recorded publish receipts and the
GitHub release tag against `$sha`. Stop on mismatch. If a follow-up job failed,
check what already shipped before retrying. See [tag recovery](ci.md#stable-release).
Do not move `main` or retag images manually.

## 4. Check the stable live ISO

Check **Stable live ISO** in the promotion run. It builds the README's
`bluefin-stable-x86_64.iso` automatically after digest verification. The
[post-release dispatch](../.github/workflows/post-release.yml) to
`projectbluefin/dakota-iso` produces a different installer. Do not dispatch
a second ISO after a successful build.

**Manual recovery only:** if the automatic job failed or was unavailable,
confirm the release branch still points at `$sha` and `dakota-nvidia:stable`
still matches its receipt. With approval, run:

```bash
check_release_ref && gh workflow run build-iso.yml -R "$repo" --ref "$branch" \
  -f channel=stable -f skip_upload=false
```

For manual dispatch, `channel=stable` alone is not enough. The selected branch
supplies the installer and ISO scripts. If the release branch lacks the required
workflow inputs, stop rather than substituting `testing`. Verify the installer
checkout SHA, resolved NVIDIA digest, USB boot, installation,
installed-disk boot and [signed checksum and ISO upload](live-iso.md#weekly-publication).

## 5. Describe what shipped

Compare the two actual promoted SHAs with `git log` and `git diff`. On the
GitHub release page, prepend `## Hotfix release` with the previous stable tag,
base commit, release branch, hotfix commit and user impact. Replace the generated
“Merged since last release” list with “Changes in this hotfix”. Remove unrelated
`testing` changes and check contributor credits. Preserve the release title,
tag, variant digests, package tables, SBOM and verification instructions.

Draft the announcement separately. Use a short paragraph per fix, include any
CVE or issue number and distinguish gaming versions when they differ. State
what stayed the same only after checking the diff. [Upgrading](https://bootc-dev.github.io/bootc/man/bootc-upgrade.8.html)
stages the update; users need to reboot. Don't post the draft without approval.

```text
Bluefin Dakota stable hotfix: YYYYMMDD

A hotfix is out on stable for <problem and affected variants>.

<What's fixed. Who was affected and what changes for them.>

<Version changes, if relevant. What stayed the same as the previous image.>

Updates arrive automatically. To get it now, run sudo bootc upgrade and reboot.

Release notes: https://github.com/projectbluefin/dakota/releases/tag/stable-YYYYMMDD
```
