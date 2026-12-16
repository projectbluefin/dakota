---
name: dakota-ci
description: Diagnose or change Dakota validation, build, publish, e2e, cache, remote-execution, and architecture workflows.
metadata:
  context7-sources:
    - /apache/buildstream
---

# Dakota CI

Workflow YAML in `.github/workflows/` is the current source of truth. Do not rely on historical runbooks when the workflow says something different.

## When to Use

- Modifying or debugging GitHub Actions workflows in `.github/workflows/`
- Diagnosing runner startup, syntax, matrix, or permission failures
- Changing build, publish, or validation triggers and artifact flows
- Investigating remote CAS caching or remote execution integration

## When NOT to Use

- Stable promotion, image signing, cosign attestation, or rollback → load `dakota-release`
- BST element syntax or internal build errors → load `dakota-buildstream`
- Reviewing PRs and issue management → load `dakota-review`

## Core Process

1. **Route the Workflow**: Identify the failing workflow:
   - `validate.yml`: PR graph checks and patch drift
   - `build.yml` / `build-aarch64.yml`: Remote execution x86/ARM builds into CAS
   - `publish.yml`: CAS artifact checkout, squashing, tagging, signing
   - `daily-iso.yml`: Daily `dakota-nvidia:testing` (`bluefin-testing-x86_64.iso`) and manual `stable` (`bluefin-stable-x86_64.iso`) live ISO build, QEMU smoke-boot, and R2 rotation
   - `e2e.yml`: Manual testsuite dispatch against published images
   - `pr-testsuite.yml`: testsuite on a labelled PR's `:pr-N` images after its build; report-only PR comment, never a required check
2. **Inspect at Run SHA**: Read the workflow YAML at the exact commit that executed.
3. **Isolate Root Cause**: Distinguish syntax/permission failure (zero jobs run), source fetch failure, remote CAS cache failure, or BST compilation error.
4. **Enforce Least Privilege**: Ensure workflow caller permissions strictly match what reusable workflows demand.
5. **Validate Locally**: Run `just validate` before submitting.


## Invariants

- **Third-Party Actions**: Pin all third-party actions to full 40-character commit SHAs with an inline version comment. `projectbluefin/actions@v1` is an intentional managed-tag exception.
- **Build vs Publish Separation**: `build.yml` writes artifacts to the remote CAS; `publish.yml` only exports artifacts already present in the CAS for that exact resolved SHA.
- **e2e Workflow Gate**: `e2e.yml` runs only via `workflow_dispatch` against an already-published tag. It does **not** gate PRs. A `build`-labelled same-repo PR gets testsuite runs on its own `:pr-N` images from `pr-testsuite.yml`, a report-only PR comment that is never a required check.
- **Atomic Matrices**: Do not cancel or serialize matrix siblings (the `standard` and `gaming` jobs in `build`, `pr-image` and `publish-image`) without explicit human approval. Each job covers two variants, so a job's result alone does not show which of its images built or published; read the step logs and the publish job summary.
- **Truth in Reporting**: Never report CI as green while workflows are pending, queued, or skipped.
- **A Failed Track Freezes One Pin Silently**: `track-bst-sources.yml` tolerates per-element failures — the element keeps its current pin, `update_sources.py` restores its file, and the bundle PR lists it under "Not updated" while every other element ships. Nothing else advances that pin, so an obsolete local patch can stall an element for weeks. When a bundled source update lands, check the bundle PR's "Not updated" table; reconcile the patch (refresh it, or delete it when upstream adopted its content) instead of waiting for the next run.

## Common Rationalizations

| Rationalization | Reality |
|---|---|
| "I will add `e2e.yml` to PR checks so we catch regressions earlier." | Only `build`-labelled same-repo PRs push `:pr-N`; others push nothing, so e2e there tests a stale public tag. `pr-testsuite.yml` already tests labelled PRs' `:pr-N` images, report-only. Do not make it, or `e2e.yml`, a required check. |
| "A commit SHA is overkill; a version tag like `@v2` is fine." | Tags are mutable. Security policy requires 40-character commit SHAs for third-party actions. |
| "CI is basically green, only one matrix variant is still running." | All matrix siblings must complete. Partial runs leave broken variant pairs. |

## Red Flags

- Unpinned third-party actions (using `@v1`, `@main` instead of SHA)
- Adding `e2e.yml` as a required pull-request status check
- Modifying release gates or promotion steps in `build.yml` or `publish.yml`
- Asserting CI passed when checks are still in progress

## Verification

- [ ] `just validate` passes

- [ ] All modified workflow files pass YAML linting and schema validation
- [ ] Third-party actions are pinned to full commit SHAs with version comments
- [ ] PR description specifies local checks run vs CI status

## References

- [`docs/ci.md`](../../../docs/ci.md)
- [`.github/workflows/`](../../../.github/workflows/)
- [`Justfile`](../../../Justfile)
