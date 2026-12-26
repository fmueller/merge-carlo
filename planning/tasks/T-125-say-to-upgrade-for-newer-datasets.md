---
id: T-125-say-to-upgrade-for-newer-datasets
title: Tell the user to upgrade for a newer dataset
status: completed
priority: medium
spec_ref: specs/v0.2.0.md#ci-enrichment
dependencies:
    - T-124-explain-unreadable-development-datasets
    - T-082-collect-deployment-and-integration-history-read
updated_at: "2026-12-26T19:20:41Z"
---

# T-125-say-to-upgrade-for-newer-datasets Tell the user to upgrade for a newer dataset

## Description

A dataset that a later version of merge-carlo writes in a newer schema is refused, but `inspect` and `collect` only gave a general error, as if the file were broken. On 2026-12-26 the maintainer asked for a message that says to upgrade. It has to ship before a newer schema exists.

## Acceptance

- `inspect`, `calibrate`, `prepare-validation` and `collect --resume` say that a newer version wrote the dataset and to upgrade merge-carlo.
- Exit codes stay as they were, and the refused file is not changed.
- The message for unreadable development datasets and the error for an unknown list of schema versions stay.

## Verification Notes

- Use a file whose schema version is one higher than the newest supported one, with all four commands.

## Main code

`refuse_other_versions` in `src/merge_carlo/store.py`, used by `ProjectedStore` and `read_dataset`.

## Implementation Notes

- A later version that adds a field without raising the schema version is not recognized and still gives the general error.
- 2026-12-26T19:20:41Z: Shares its check and error type with the message for development datasets.
- 2026-12-26T19:20:41Z: verification pass
