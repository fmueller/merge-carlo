---
id: T-124-explain-unreadable-development-datasets
title: Explain datasets of unreadable development versions
status: completed
priority: medium
spec_ref: specs/v0.2.0.md#ci-enrichment
dependencies:
    - T-077-collect-merge-queue-history-read-only
updated_at: "2026-12-26T17:15:44Z"
---

# T-124-explain-unreadable-development-datasets Explain datasets of unreadable development versions

## Description

T-077 changed the unreleased schema 2. A dataset that a development version wrote with `--ci-checks` before that is refused, but `inspect` and `collect` did not say why. On 2026-12-26 the maintainer asked for an error that says to collect the dataset again.

## Acceptance

- `inspect`, `calibrate`, `prepare-validation` and `collect --resume` say that a development version wrote the dataset and that it must be collected again into a new directory.
- Exit codes stay as they were, and the refused file is not changed.
- Other unreadable files keep their messages.

## Verification Notes

- Use a file written by 1a398b6 with a CI record, and a test that removes the column from a new file.

## Main code

`refuse_outdated` in `src/merge_carlo/store.py`, used by `ProjectedStore` and `read_dataset`.

## Implementation Notes

- 2026-12-26T17:15:44Z: One shared check with its own error type; all four commands print its message.
- 2026-12-26T17:15:44Z: verification pass
