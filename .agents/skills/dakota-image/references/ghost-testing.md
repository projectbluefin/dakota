---
name: ghost-testing
description: Verify Dakota pull requests and runtime behavior on the Ghost Argo cluster using Dakota images and managed BuildStream pipelines.
---

# Ghost Cluster Verification

Verify Dakota runtime, image, and build behavior on the Ghost cluster using Dakota itself—never foreign base containers (`ubuntu:*`, `debian:*`, `fedora:*`) and never post-boot file injection onto a stale image.

## When to Use

- Verifying a Dakota pull request on the Ghost Argo cluster (`exo-0`)
- Building an exact PR commit SHA through `dakota-build-pipeline`
- Booting a built `:pr-<N>` image or exercising `bootc` lifecycle transitions in QEMU/KVM
- Running `just` recipes (`just sbom`, `just generate-bootable-image`, etc.) against Dakota's actual runtime toolchain

## When NOT to Use

- Hosted GitHub Actions runner checks (e.g., verifying `apt-get` steps in `.github/workflows/*.yml` for `ubuntu-26.04` runners) → treat those as runner-compatibility checks, not Dakota verification
- Modifying ArgoCD-owned `WorkflowTemplate`s → update the owning GitOps repository instead

## Core Process

1. **Choose the right execution path**:
   - **Element, file, or OS-level PRs** (`elements/`, `files/`): submit `dakota-build-pipeline` targeting the exact PR `repo`, `ref`, and `commit-sha` (`image-tag: pr-<N>`, `registry: 192.168.1.102:30500`), then boot the resulting `192.168.1.102:30500/dakota:pr-<N>` image.
   - **Ad-hoc verification pods**: run directly on `192.168.1.102:30500/dakota:testing` (or `192.168.1.102:30500/dakota:pr-<N>`). Dakota already ships `qemu-system-x86_64`, `ovmf`, `podman`, `skopeo`, `just`, `bootc`, `crun`, `udevadm`, `nft`, `python3`, `jq`, `git`, and `sudo`.
   - **Managed templates** (inspect live parameters before submitting):
     - `dakota-build-pipeline`: builds exact commit SHAs via BuildGrid remote execution and pushes to local Zot (`192.168.1.102:30500`).
     - `dakota-vm-boot-test`: boots a published or PR image in QEMU/KVM and runs in-VM commands.
     - `dakota-qa-pipeline`: runs container QA lanes.
     - `bootc-migrate-e2e`: runs two-phase outer-KVM + L1-KVM migration tests.

2. **Configure Argo pods cleanly**:
   - Use `metadata.generateName`, `activeDeadlineSeconds`, `ttlStrategy`, and `podGC: { strategy: OnWorkflowCompletion, deleteDelayDuration: 1h }` so logs survive completion long enough to capture verbatim probe output.
   - Pin KVM jobs to `nodeSelector: { kubernetes.io/hostname: exo-0 }`.
   - Declare requests **and** limits for `cpu`, `memory`, and `ephemeral-storage` (required by `argo-quota`).
   - For loopback `bootc install to-disk --via-loopback`, mount `/dev` and read-only `/run/udev` with `emptyDir` volumes for `/work` and `/var/lib/containers`. Do **not** set `hostPID: true` alongside an `emptyDir` `/var/lib/containers` (PID 1's mount namespace would hide the pod's pulled image).

3. **Test both positive and negative paths**:
   - For opt-in units (e.g., `ConditionKernelCommandLine=...`), boot **with** the flag (verifying the marker/effect) and **without** the flag (verifying it stays inert).
   - For upgrade/lifecycle tests, verify both the positive transition (`baseline -> staged -> upgraded -> rollback`) and the same-digest skip path (exits non-zero/skipped instead of passing).

4. **Capture exact-SHA proof**:
   - Record the Argo workflow name, phase **`Succeeded` (`exit 0`)**, exact tested commit SHA, image digest/tag, verbatim probe lines from the pod log, and explicit `Gaps / Not tested`.

## Invariants

- **Dakota on Dakota**: Never claim Dakota runtime proof from an `ubuntu:*`, `debian:*`, or `fedora:*` pod. Those containers have different toolchains (`runc` vs `crun`, different `podman`/`qemu`/`bootc`/`just` versions, different OVMF paths) and mask real Dakota incompatibilities.
- **No Fake Element Tests**: Never verify a PR that adds or edits `elements/` or `files/` by copying files into `:testing` after boot. Build the exact PR commit SHA via `dakota-build-pipeline` and boot that built image.
- **Do Not Mutate Managed Templates**: ArgoCD owns `WorkflowTemplate`s in namespace `argo`. Submit ad-hoc `Workflow` objects instead of running `kubectl apply` on templates.
- **Separate Runner Checks from OS Proof**: If a check must inspect `ubuntu-26.04` GitHub runner behavior (e.g., `apt-get` dependencies in workflow YAML), label it explicitly as a runner-compatibility check—never as Dakota verification.
- **Evidence Before Assertion**: A `Failed` workflow, a pod whose logs were garbage-collected before capture, or a run against a stale SHA is never proof.

## Common Rationalizations

| Rationalization | Reality |
|---|---|
| "Using `ubuntu:26.04` on the cluster matches the GitHub runner." | It masks Dakota's actual runtime environment (`crun`, QEMU 11, Podman 6, bootc 1.17, OVMF layout) and wastes cycles installing packages Dakota already ships. |
| "Injecting the new systemd unit over SSH into `:testing` proves the BST element works." | It skips BST packaging, file permissions, enablement symlinks, and early-boot ordering. Build the real PR image and boot it. |
| "Running only the positive boot test is enough." | Opt-in contracts must also prove they stay inert when the flag is absent, and skip logic must prove it refuses to pass on identical digests. |

## Red Flags

- An Argo verification workflow running `image: docker.io/library/ubuntu:*` or calling `apt-get install` to test Dakota
- Copying unit files or scripts into a running `:testing` VM instead of building the PR commit via `dakota-build-pipeline`
- Setting `hostPID: true` on a pod whose `/var/lib/containers` is an `emptyDir`
- Omitting `podGC.deleteDelayDuration` or claiming success without verbatim captured probe output
- Presenting a hosted-runner `apt-get` check as Dakota OS verification

## Verification

- [ ] Verification pod runs on `192.168.1.102:30500/dakota:*` (zero foreign base images)
- [ ] PRs touching `elements/` or `files/` were built via `dakota-build-pipeline` at the exact PR head SHA
- [ ] Argo workflow finished `Succeeded` (`exit 0`) with `podGC.deleteDelayDuration: 1h`
- [ ] Both positive and negative/inert paths were exercised
- [ ] Verbatim probe output, image digest, commit SHA, and `Gaps / Not tested` were captured before claiming pass

## References

- [`../SKILL.md`](../SKILL.md)
- [`local-ota.md`](local-ota.md)
- [`../../dakota-ci/SKILL.md`](../../dakota-ci/SKILL.md)
