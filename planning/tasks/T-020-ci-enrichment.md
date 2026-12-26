---
id: T-020-ci-enrichment
title: Enrich with optional CI check and status observations
status: completed
priority: low
spec_ref: specs/v0.2.0.md#ci-enrichment
dependencies:
    - T-018-cohort-collection
updated_at: "2026-12-26T14:24:31Z"
---

# T-020-ci-enrichment Enrich with optional CI check and status observations

## Description

Release assignment: v0.2.0 (moved from v0.1.0 by maintainer decision on
2026-09-11; v0.1.0 ships without CI enrichment).

Optionally enrich with check-run and commit-status metadata for known, correctly
attributed commit SHAs, preserving attempt and completeness information. An
unavailable CI endpoint must not prevent a core dataset, but it disables
CI-derived estimates.

## Acceptance

- Missing checks are recorded as unknown, never as successful.
- Checks on different SHAs, merge-test SHAs, or reruns are not merged into one timeless result.
- A legacy status without a start event yields no runtime measurement.
- A permission-denied CI endpoint yields `unavailable` and still produces a complete core dataset with CI-derived estimates disabled.
- An explicit `collect` option requests CI. When only optional data is unavailable, the command succeeds and says so; resuming is not suggested. Incomplete core data still exits 3.
- The stored record holds source type, attempt, commit SHA and scope (pull-request head, merge group or trunk), and its parent pull request is optional.
- Datasets written by earlier versions still open with unchanged content hashes.

## Verification Notes

- Fixture tests for permission-denied checks and for multi-attempt runs.
- Fixtures use the wrapped check-run response and include a check run and a commit status that share an ID.
- A dataset saved in the old schema opens with the same hash as before.
- A test that a green final snapshot does not produce a first-attempt failure probability.

## Implementation Notes

- 2026-12-26T14:24:31Z: verification pass
