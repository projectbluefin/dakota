---
name: dakota-release
description: Stable promotion, release-branch hotfixes, image signing, digest locking, rollback, and release automation for Dakota.
metadata:
  context7-sources:
    - /sigstore/cosign
    - /bootc-dev/bootc
---

# Dakota Release and Promotion

Release workflows cross a cryptographic and security boundary. Stop for human approval before changing signing identities, token permissions, provenance, or promotion gates.

## When to Use

- Modifying `.github/workflows/execute-release.yml` or `rollback-stable.yml`
- Auditing or updating cosign keyless OIDC signatures or SLSA build provenance attestations
- Managing image digest pinning, release receipts, or immutable tag promotion
- Managing the on-demand stable promotion flow or rollback procedures

## When NOT to Use

- Routine CI build or validation workflow updates → load `dakota-ci`
- Local container image builds or testing → load `dakota-image`
- PR review workflows → load `dakota-review`

## Core Process

For a [stable hotfix](../../../docs/stable-hotfix.md), build from the release branch. Publish from `testing` with `source_sha` and pass the same full `sha=` to both preflight and apply. Check the release tag and automatic stable ISO against the promoted SHA. A separate ISO dispatch is for approved recovery only.

1. **Trace Digest Flow**: Map the exact SHA/digest path from build receipt to the target publication tag.
2. **Verify Cryptographic Policy**: Confirm cosign certificate identity and issuer rules match repository policy.
3. **Lock Tested SHA**: Always pin and verify the tested source commit SHA; fail closed if upstream advanced during testing.
4. **Verify Variant Coverage**: Inspect the actual promotion and rollback workflows independently. Both move all four variants (`dakota`, `dakota-nvidia`, `dakota-gaming`, `dakota-nvidia-gaming`) as a set and refuse a partial set; a variant added to one must be added to the other.
5. **Human Gate**: Stop and obtain human confirmation before executing any production promotion, signing change, or tag rollback.

## Invariants

- **Branch Model**: `testing` is the default branch and integration trunk. `sync-next.yml` derives `next` with its stream overlay. Stable candidates are published `testing` or approved release-branch SHAs, not commits from `main`. Use the promoted `BUILD_SHA`, not the GitHub release tag, to identify the previous stable source. Promotion must neither move `main` nor require it to match the candidate; post-release verification compares image digests directly.
- **Manual Preflight**: `just release` dispatches a remote preflight, not a local simulation or a full signature/variant verification. `--apply` explicitly enables promotion. `sha=<full-40-character-SHA>` is a recovery override that bypasses the successful-publish-run lookup; malformed or repeated SHA arguments must fail before dispatch.
- **Rolling Streams**: `next` and `btw` are rolling development streams; they never promote to `:stable`.
- **Promotion Gates**: Stable promotion intentionally avoids the testsuite e2e gate. It enforces freshness locking, cosign verification, and digest-based copy.
- **Cryptographic Anchoring**: Anchor `--certificate-identity-regexp` with `^...$` and restrict it strictly to the authorized publishing workflow and branch.
- **Digest-Based Promotion**: Promotion operates on immutable digests (`@sha256:...`) or tested source SHAs, never by re-resolving a mutable tag name.

## Common Rationalizations

| Rationalization | Reality |
|---|---|
| "Adding an e2e test gate to promotion makes stable safer." | Promotion occurs hours after build. Re-running e2e adds flakiness and delays security hotfixes. CI owns test gates during build. |
| "A regex without `^` and `$` is good enough for cosign identity." | Unanchored regular expressions allow malicious forks or subpaths to forge signatures. Always anchor with `^` and `$`. |
| "The rollback workflow covers every published variant." | It covers the four variants in its `IMAGES` list. Check that list against promotion before claiming recovery of a new variant. |

## Red Flags

- Pull requests targeting `main` instead of `testing`
- Adding testsuite e2e gates into `execute-release.yml`
- Re-resolving mutable tags instead of copying by immutable digest
- Unanchored `--certificate-identity-regexp` in cosign verification commands
- Promoting a new release without human approval

## Verification

- [ ] All third-party release actions are pinned to 40-character commit SHAs
- [ ] Certificate identity regex is anchored with `^` and `$`
- [ ] Digest copy commands use skopeo/cosign without intermediate re-tagging
- [ ] Every affected variant is accounted for; promotion and rollback cover the same variant set
- [ ] No Git branch update gates promotion or post-release verification; stable-digest checks and cleanup remain intact
- [ ] Human approval obtained before any release execution
- [ ] `python3 -m unittest scripts.test_release` passes offline; new tests are registered in the CI-facing `validate` recipe


## References

- [`.github/workflows/execute-release.yml`](../../../.github/workflows/execute-release.yml)
- [`scripts/release.py`](../../../scripts/release.py)
- [`scripts/test_release.py`](../../../scripts/test_release.py)
- [`.github/workflows/rollback-stable.yml`](../../../.github/workflows/rollback-stable.yml)
- [`docs/ci.md`](../../../docs/ci.md)
- [`SECURITY.md`](../../../SECURITY.md)
