# CI reference

This is a map, not a historical runbook. Workflow YAML is authoritative when it
disagrees with this page.

## Pipeline

| Workflow | Trigger | Purpose |
|---|---|---|
| `validate.yml` | PR and merge queue targeting `testing`, `next`, or `main` | Workflow checks, patch drift, and default/NVIDIA BST graphs |
| `build.yml` | Relevant pushes to `testing`, labelled same-repo PRs, manual | Build the four x86 variants through remote execution, in a standard and a gaming job |
| `publish.yml` | Successful build workflow on `testing`/`next`, manual recovery | Export CAS artifacts, publish immutable and stream tags, sign, attest, and attach SBOMs |
| `sync-streams.yml` | Nightly, manual | Rebase [experiment streams](#experiment-streams) onto `testing`, and retire closed ones |
| `e2e.yml` | Manual only | Run testsuite suites against an explicitly published image |
| `build-aarch64.yml` | Manual only; automatic ARM CI paused | Build the decoupled aarch64 image on explicit request |
| `boot-test-aarch64.yml` | Manual only; automatic ARM CI paused | Experimental ARM boot validation; requires KVM |
| `execute-release.yml` | Manual dispatch (maintainer-initiated) | Verify and promote the tested x86 variants to `stable` |

The `build` job runs on the `DAKOTA_BUILD_RUNNER` repository variable and the
signing jobs (`pr-image` and `publish-image`) on `DAKOTA_SIGN_RUNNER`. Both
default to GitHub-hosted `ubuntu-26.04` when unset. The two pools must stay
separate: build-pool runners may share the cache server's casd socket, and a
signing job there would store the Secure Boot key in the production CAS.
`just validate` rejects a signing job on any other runner, the
signing pool outside signing jobs, and a key removal step without
`if: always()`.


On build-pool runners that sit on the cache server, `generate-bst-ci-config`
uses casd's unix socket (`casd-socket`, default `/run/casd/casd.sock`) instead
of the mTLS endpoint, and mounts its directory into the bst container through
`BST_PODMAN_EXTRA_ARGS`. buildbox-casd accepts `unix:` remotes as plaintext
gRPC channels (`buildboxcommon_connectionoptions.cpp` in
[buildbox](https://gitlab.com/BuildGrid/buildbox/buildbox)); BuildStream passes
the `url` through unchanged, though its
[configuration docs](https://docs.buildstream.build/master/using_config.html)
only list `http` and `https`. The socket has no TLS or client identity and
grants write access to the production CAS, so the action only uses it when the
socket exists and the job has both remote execution and pushes on. Every
signing job has pushes off and never reaches it; the checker renders the config
with a live socket to prove both cases.

PRs do not publish their image, so `e2e.yml` does not run on pull requests: it
would test a stale public tag rather than the PR. Run it manually only after the
intended image is available.

ARM build and boot-test workflows no longer follow publish/build completion.
There is no usable ARM boot-test environment: the configured hosted runner lacks
KVM, which the boot test requires. Keep both workflows manual-only until ARM
boot validation is available. Manual builds still publish/sign ARM images, but
must be followed by a separate explicit boot-test dispatch; a skipped KVM test
is not boot-verification evidence. ARM elements and x86 CI are unchanged.

GitHub's [manual workflow documentation](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/manually-run-a-workflow)
describes `workflow_dispatch`; the workflow must exist on the default branch,
which is `testing` in Dakota. Scheduled workflows also use that default branch,
not `main`.

## Build and publish contract

`build.yml` places BuildStream artifacts in the remote CAS. `publish.yml` can
export only artifacts already built for its resolved SHA. Normal flow:

```text
testing/next change → build.yml → remote CAS → publish.yml
                                      └──────→ immutable :SHA
                                               + :testing or :next
```

The build matrix contains default, NVIDIA, gaming, and NVIDIA-gaming variants.
The standard and gaming jobs run one at a time (`max-parallel: 1`). Nearly
every element has the same cache key in both jobs and the execution host does
not deduplicate identical builds, so concurrent jobs compile the shared
elements, WebKit included, twice. The second job pulls them from the CAS.
A job gets two `scheduler.builders` and sixteen `build.max-jobs`. These are
build-system budgets, not CPU quotas: `max-jobs` is the compiler parallelism
inside one element, so two elements can fill the 32-thread host. Do not make
the jobs concurrent again without halving that budget.

Remote execution is per element, not per source file. The GNOME junction sets
`recc: passthrough` in `elements/gnome-build-meta.bst`, so compilers run inside
the element's own sandbox. GBM's default, `recc: remote-execution`, sends every
compile to `buildbox-casd` as a separate action. casd starts each action's
stager and runner with `fork()`, whose cost grows with casd's own memory, and
all of it is serialized inside the one casd process. On a single execution
host that caps the whole machine at roughly one compile a second, leaves the
CPUs idle, and turns a full rebuild into days. Compiler-level remote execution
only pays off with a pool of execution hosts; Dakota has one.

Do not switch to `recc: upload-local-build` to regain the per-file compile
cache. It lets every build sandbox write compile results into the shared
action cache, so code running in one element's build could replace another
element's compiled output, including `systemd-boot`, which publish signs.
`passthrough` and `cache-only` leave that write access off, and neither changes
any cache key relative to `remote-execution`.

Like GBM, remote execution inherits the top-level `cache.storage-service`;
it does not configure a separate execution storage service. This follows
[BuildStream's shared-CAS configuration](https://docs.buildstream.build/master/using_config.html#cache-control)
and keeps payloads remote until needed. Signing/export jobs still omit remote
storage and execution and keep the shared caches read-only. Dakota's socket
keepalive interval and mTLS fallback are retained for its server configuration;
GBM's endpoint and authentication settings must not be copied verbatim.

`publish-image` and `pr-image` use the same shape: a standard and a gaming job,
each signing its default and NVIDIA image in one BuildStream session, so the
shared boot set is built once. `-o gaming` is project-wide, so each value needs
its own job. Exports run one at a time (they share `.build-out`), then BuildStream's
local cache is deleted and chunkify and push run both images in parallel.
Each chunkify holds an overlay copy-up, output and import of an 11 GB image,
so a signing runner needs about 95 GB free at the peak; the cache-box
signing VMs have 200 GB disks. Secure Boot signing is never optional: each
job first builds its kernel's whole signing chain (`bluefin/secure-boot.bst`,
`bluefin/signed-modules.bst` and `bluefin-nvidia/nvidia-signed-modules.bst`)
in a step with no fallback, and neither job is continue-on-error, so a signing
failure in either one fails the run and blocks promotion of every image. The
PR image job runs the same gate. Past that gate only the default image is
required: an optional image that fails to compose, export, chunkify or push
drops out with a warning and is listed as not published in the job summary.
`.github/image-variants.json` declares the `publish` role with one slot per OCI
element, and `just validate` fails if the inline matrix drifts

from it, the job stops reading each image's continue flag, or the signing gate
becomes optional.

Publish records the pushed digest and passes that receipt between jobs. Signing,
attestation, stream-tag promotion, and verification operate on the resolved SHA
or digest rather than rediscovering mutable tag state.

## PR builds

Adding the `build` label to a same-repo PR queues a full four-variant build in
the shared BuildStream queue, behind any running stream build. Other labels
build nothing, and `build-gate` then repeats the commit's last result. Each new push to
a labelled PR queues again; the stale check skips runs a newer push has
superseded. Fork PRs cannot build: they have no cache credentials and a
runner-local build does not finish.

A successful PR build exports each variant, in a standard and a gaming job,
and pushes
`ghcr.io/projectbluefin/dakota<suffix>:pr-N`. PR images are Secure Boot signed
with the release key, so the label is maintainer-only, and they are never
promoted to a release; `bootc switch` to one to try it. Once `pr-test` passes,
`pr-comment` posts or updates a PR comment with `bootc switch` instructions for
each variant built from the PR head commit. When the PR changes what an update
depends on (bootc, the kernel and boot chain, the base junctions, or the image
assembly), `pr-test` also installs `:stable`, updates it to the PR's standard
image and rolls back. `UPDATE_PATHS` in `scripts/pr_test.py` holds the list.
When the PR changes the live ISO,
`pr-test` also builds, tests and uploads an ISO per image, and the same comment
then gets a "Live ISO ready" section with each ISO's download link, size and
SHA-256. Each `pr-test` leg hands those details to `pr-comment` as a small
`pr-iso-<image>` artifact, so a run that built no ISO adds no section.
`pr-cleanup.yml` deletes the tags and the ISOs when the PR closes.

There is no automated x86 boot gate. Before merging a change to a signing
input (the kernel, modules, shim, systemd-boot, fwupd, or a junction bump), a
maintainer boots the `:pr-N` image on real hardware with Secure Boot on and
checks `dakota-secure-boot status` and `ujust verify`.

## Experiment streams

A stream is an image people can switch to and stay on: the latest `testing`
plus one experiment. It keeps long-running work off `testing`, where the next
stable release would pick it up.

| Maintainer action | Result |
|---|---|
| Add the `stream` label to a same-repo draft PR from `feat/<name>` or `exp/<name>` | The PR builds as it does with `build`, then `:<name>` is published |
| Push to the PR | Rebuilt, tested, and `:<name>` moves |
| Remove the label | Paused: no syncing or new images, and `:<name>` stays where it is |
| Merge or close the PR | `:<name>` follows `testing` for 30 days, then is removed |

`stream` includes everything `build` does, so a PR needs only one of them. No
automation adds the label. `scripts/streams.py` holds all of the logic.

**Publishing.** `stream-check` refuses a bad or reserved name, a name another
PR publishes, a fork, a PR that is not a draft, and a stream over the limit of
four before any build time is spent. After fixing the reason, add the label
again. The PR has to stay a draft because Prow merges a PR as soon as it has
`lgtm` and `approved`; marking it ready for review pauses the stream. `sysext-test` counts towards the limit, and the oldest label
wins, so a new stream never pushes out a running one. `stream-promote` runs
once `pr-image` and `pr-test` pass. It copies the tested `:pr-N` digests to
`:<name>`, and moves no tag unless every image with the `stream` role in
`.github/image-variants.json` was built from that commit. Like PR images,
stream images are Secure Boot signed but have no Cosign signature or SBOM.
`pr-test` boots all of a stream's images, and a stream's live ISO installs a
system that follows `:<name>`, not `:pr-N`.

**Syncing.** `sync-streams.yml` rebases each live branch onto `testing` every
night and **force pushes it**, which starts the build. Run `git pull --rebase`
before working on the branch again. It skips a branch when nothing under
`build.yml`'s push paths changed on `testing` since its last sync. A conflict
pushes nothing; rebase the branch by hand to resume. A push made during the sync wins over the rebase. The push uses the
Mergeraptor token because [pushes made with `GITHUB_TOKEN` do not start
workflows](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/trigger-a-workflow#triggering-a-workflow-from-a-workflow).
`pr-autoupdate.yml` skips these PRs so that it does not add merge commits.

**Alerts.** A conflict or a failed stream build posts a PR comment, and
`:<name>` stays on its last good image. The same problem is not repeated every
night, but it is raised again every 14 days until it is fixed, because users of
a stuck stream get no security fixes. Nothing is retired automatically.

**Retiring.** After a merge, the tag moves to `testing` only once the
`testing` image contains the merge, so nobody loses the feature in between.
GHCR can only delete a tag together with the image under it, which by then is
`testing`'s image. The job therefore moves the tag to an empty placeholder
image first and deletes that. Never delete a retired stream's package version
by hand.

bootc refuses to switch between two tags that hold the same image
([bootc#2756](https://github.com/bootc-dev/bootc/issues/2756)). Someone on a
retired stream that already matches `testing` can switch after the next
`testing` image is published, before updating.

## Next synchronization

The `next` stream is paused until the next GNOME beta: `sync-next.yml` is
disabled and has no push trigger, and `build.yml` no longer builds `next`.
The machinery below is kept for its return.

`sync-next.yml` synthesizes `next` from `testing`, restores `NEXT_OWNED` paths,
and three-way merges `NEXT_MERGED` files. Divergence outside those lists or a
merge conflict stops the sync before its lease-protected push.

Kernel recipes, patches, OGC fragments and vendored FDSDK configuration helpers
remain next-owned. `files/linux/dakota-config.sh` is shared: capability fixes
flow from testing without replacing next's kernel versions. Do not mark all of
`files/linux` next-owned, which would silently retain stale capability settings.

Keep unrelated dependency additions away from next-only replacement blocks in
`NEXT_MERGED` files (for example, the BPF dependencies in `bluefin/deps.bst`).
Even an insertion adjacent to a replacement can conflict. Moving that insertion
on `testing` without changing the dependency set can unblock the merge without
changing next's SDK overlay. Check all merged files against the current branch
tips; do not resolve these conflicts by blindly choosing either entire file or
by expanding `NEXT_OWNED`, which would prevent testing updates flowing through.

## Stable release

Stable normally promotes a published `testing` commit by digest. To ship a
fix without the rest of `testing`, follow the [stable hotfix runbook](stable-hotfix.md).
Neither path builds from `main`, merges into `main` first, or promotes `next`/`btw`.

`execute-release.yml` has no schedule. Both the workflow input and the local
recipe default to **preflight only**. The Python helper in `scripts/release.py`
prints the mode, repository, workflow ref, and candidate before dispatching:

```bash
just release          # dispatch remote preflight; no promotion
just release --apply  # explicitly enable stable promotion
```

These commands dispatch `projectbluefin/dakota` at remote `testing`, not the
local worktree or a fork inferred from Git remotes. Preflight resolves testing
HEAD, requires a successful `publish.yml` run for that exact SHA, resolves the
default-image digest, and compares it to `:stable`. Missing publication fails
with a clear error; an already-current stable digest is a successful no-op.
Wait for the selected SHA's build and publish to finish before cutting stable.

After post-release verification passes, `execute-release.yml` invokes the reusable
`post-release.yml` workflow, which resolves the promoted `dakota-nvidia:stable`
digest, mints a scoped Mergeraptor GitHub App token (`contents: write`), and dispatches
downstream via `repository_dispatch` (`event_type: dakota-release`):
1. `projectbluefin/dakota-iso`: builds live ISO carrying `image_ref`
2. `projectbluefin/documentation`: refreshes site data and deploys to Pages
3. `projectbluefin/website`: refreshes image SBOMs and versions and deploys to Pages

In parallel, the **Stable live ISO** job calls `build-iso.yml` for the
[stable ISO linked in the README](live-iso.md#weekly-publication). This is a
different download from `dakota-iso`. It uses the promoted source SHA and
verified NVIDIA digest. Neither preflight nor an already-current release
starts a build. An ISO failure does not roll back the images.

The GitHub release tag and generated notes target the promoted SHA, not the
workflow's `testing` commit. Variant metadata is added to the returned tag.
A conflicting same-day tag fails rather than moving it. [GitHub can also reject
tag creation](https://docs.github.com/en/rest/releases/releases#create-a-release)
when the hotfix differs from the default branch under `.github/workflows/`.
If that happens, confirm the promotion and intended tag are correct, obtain
approval for a maintainer to create the missing tag at that exact SHA, then
retry the failed release job. Never substitute `testing` or repeat promotion.

Preflight **does not run the reusable promotion workflow**, including its
signature checks and full variant resolution. A green preflight is not proof
that every promotion check passed. On apply, the existing anchored cosign
policy and digest-based promotion remain in place, followed by GitHub release
creation. The testsuite release gate remains disabled in workflow configuration.

For recovery, append `sha=<full-40-character-SHA>` to either command to select
an already-published commit instead of testing HEAD. Empty, abbreviated,
malformed, or repeated SHA arguments are rejected before dispatch. This explicit
recovery override bypasses only the successful-publish-run lookup; digest
resolution and apply-time signature checks still run. Without an explicit SHA,
preflight and apply resolve HEAD independently and may select different commits
if testing advances between runs.

Stable promotion neither updates `main` nor requires it to match the promoted
SHA. Post-release verification compares all four `:stable` image digests with
their SHA-tagged candidates and retains the existing stale-branch scan and
untagged GHCR cleanup. These checks depend on image promotion, not a Git branch
update; no branch-protection bypass is needed.

`python3 -m unittest scripts.test_release` runs offline Python tests with a mocked `gh`,
including the real argument path. It is registered in `validate` so CI
runs it too. Unlike `just release`, it creates no remote workflow run.


```text
merge into testing → build → publish SHA-tagged images
                   └→ sync-next.yml → next (separate rolling stream)

just release → preflight → inspect the run's candidate and result
just release --apply → verify signatures → promote digests to :stable
                                        └→ create GitHub release

Verified promotion → build-iso.yml (channel=stable) → bluefin-stable-x86_64.iso
```

## Operating rules

- Read the workflow at the commit that produced a failure.
- A workflow with no jobs/logs usually failed parsing or validation before job
  creation; inspect syntax and permissions.
- Third-party actions are pinned to full SHAs. Managed
  `projectbluefin/actions@v1` references are intentional exceptions.
- Remote cache access and remote execution are separate; diagnose them
  independently.
- Never report CI as green while required runs are pending or failing.
- Use `just validate` for local graph/configuration validation. Full image build
  and publication evidence come from CI.

Task-specific guidance is loaded on demand from `dakota-ci` or
`dakota-release` under `.agents/skills/`.
