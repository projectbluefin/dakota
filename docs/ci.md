# CI reference

This is a map, not a historical runbook. Workflow YAML is authoritative when it
disagrees with this page.

## Pipeline

| Workflow | Trigger | Purpose |
|---|---|---|
| `validate.yml` | PR and merge queue targeting `testing`, `next`, or `main` | Workflow checks, patch drift, and default/NVIDIA BST graphs |
| `build.yml` | Relevant pushes to `testing`, labelled same-repo PRs, manual | Build the four x86 variants through remote execution, in a standard and a gaming job |
| `publish.yml` | Successful build workflow on `testing`/`next`, manual recovery | Export CAS artifacts, publish immutable and stream tags, sign, attest, and attach SBOMs |
| `e2e.yml` | Manual only | Run testsuite suites against an explicitly published image |
| `pr-testsuite.yml` | A finished `build`-labelled same-repo PR build | Run testsuite `smoke,common` (plus suites the changed paths add) on the `:pr-N` images; report only, never a required check |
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
the shared BuildStream queue, behind any running stream build. Each new push to
a labelled PR queues again; the stale check skips runs a newer push has
superseded. Fork PRs cannot build: they have no cache credentials and a
runner-local build does not finish.

A successful PR build exports each variant, in a standard and a gaming job,
and pushes
`ghcr.io/projectbluefin/dakota<suffix>:pr-N`. PR images are Secure Boot signed
with the release key, so the label is maintainer-only, and they are never
promoted; `bootc switch` to one to try it. Once `pr-test` passes,
`pr-comment` posts or updates a PR comment with `bootc switch` instructions for
each variant built from the PR head commit. When the PR changes the live ISO,
`pr-test` also builds, tests and uploads an ISO per image, and the same comment
then gets a "Live ISO ready" section with each ISO's download link, size and
SHA-256. Each `pr-test` leg hands those details to `pr-comment` as a small
`pr-iso-<image>` artifact, so a run that built no ISO adds no section.
`pr-cleanup.yml` deletes the tags and the ISOs when the PR closes.

When that build finishes, `pr-testsuite.yml` (a `workflow_run`, so it never
holds the build queue and is not a PR check) runs testsuite `smoke,common` on
the `dakota` and `dakota-nvidia` `:pr-N` images, pinned by digest. A PR whose
changed paths match `SUITE_RULES` in `scripts/pr_testsuite.py` also runs the
suites they name. One PR comment, updated in place, gives the passed, failed
and skipped counts, the failing scenarios, the `bootc switch` lines and the
testsuite's fastfetch desktop screenshot (uploaded to the ISO bucket,
deleted with the PR). A new build of the PR cancels a run still testing the
previous images. It does not run when the PR has moved past the built commit,
lost the `build` label or closed.

The `build` label is the trust gate: a labelled PR's image is Secure Boot
signed and booted in CI, so do not label a third-party or bot bump PR without
reading what it changes.

Known testsuite behaviour: e2e.yml also pushes each screenshot to the shared
`ghcr.io/projectbluefin/testsuite/desktop-screenshot` tags `<suite>-latest`
and `<caller short SHA>` (last writer wins), so a PR run can overwrite those.
Its per-image tags (`dakota-pr-N-<suite>-latest`) never touch the
`dakota-testing-*` tags the release notes use. `pr-cleanup.yml` deletes the
PR's per-image tags only where this repository's token may; otherwise they
stay until removed by hand.

There is no automated x86 boot gate. Before merging a change to a signing
input (the kernel, modules, shim, systemd-boot, fwupd, or a junction bump), a
maintainer boots the `:pr-N` image on real hardware with Secure Boot on and
checks `dakota-secure-boot status` and `ujust verify`.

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

`testing` is the default branch and integration trunk. `sync-next.yml` derives
`next` from it with the next-stream overlay. Stable promotion selects a published
`testing` commit SHA and promotes its images by digest; it does not build from
`main`, merge into `main` first, or promote the `next`/`btw` streams.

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
Preflight **does not run the reusable promotion workflow**, including its
signature checks and full variant resolution. A green preflight is not proof
that every promotion check passed. On apply, the existing anchored cosign
policy and digest-based promotion remain in place, followed by GitHub release
creation. The testsuite release gate remains disabled in workflow configuration.

For recovery, append `sha=<full-40-character-SHA>` to either command to select
an already-published testing commit instead of testing HEAD. Empty, abbreviated,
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

ISO: separate dakota-iso workflow consumes :stable (not main)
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
