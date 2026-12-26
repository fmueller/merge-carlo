---
id: T-122-tell-ci-checks-apart
title: Tell CI checks apart without storing names
status: completed
priority: medium
spec_ref: specs/v0.2.0.md#ci-enrichment
dependencies:
    - T-020-ci-enrichment
    - T-077-collect-merge-queue-history-read-only
updated_at: "2026-12-26T17:03:13Z"
---

# T-122-tell-ci-checks-apart Tell CI checks apart without storing names

## Description

A stored CI check has no name, so a rerun of one check looks the same as a different check on the same commit. Pipeline and merge-group durations need that difference. On 2026-12-26 the maintainer decided to store each name as a keyed code, as for actors, and never as plain text.

## Acceptance

- A check run and a commit status store a code of their name or context, computed with the private workspace key. The same name gives the same code within a workspace, and another workspace gives another code.
- Codes of actors and of check names cannot collide by construction, and a check run and a commit status with the same text stay distinguishable.
- What identifies a check is decided from GitHub's documentation, for example whether two apps can report the same check name, and is documented.
- The plain name never reaches the dataset, a report, a log or an error message.
- A missing or malformed name is stored as unknown and is never matched with another unknown one.
- This holds for pull-request head, merge-group and trunk checks.
- Reruns stay separate observations, and the code does not make the attempt number known.
- Datasets without the field open with unchanged content hashes.
- `docs/projected-store.md`, `docs/cohort-collection.md` and `CHANGELOG.md` state the rule, and that a check cannot be selected by its name later.

## Verification Notes

- Fixtures hold a rerun, two different checks, a check run and a status with the same text, and a missing name. A test asserts that the plain names appear nowhere in the saved file.

## Main code

`src/merge_carlo/store.py` (`WorkspaceKey`, `_CIRecord`), `cohort.py` and `inspection.py`.

## Implementation Notes

- 2026-12-26T17:03:13Z: verification pass
