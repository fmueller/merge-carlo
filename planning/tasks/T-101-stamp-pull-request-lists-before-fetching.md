---
id: T-101-stamp-pull-request-lists-before-fetching
title: Do not certify unmerged outcomes from a list stamped after its fetch
status: todo
priority: medium
spec_ref: specs/v0.2.0.md#calibration-command
dependencies: []
updated_at: "2026-12-24T02:46:20Z"
---

# T-101-stamp-pull-request-lists-before-fetching Do not certify unmerged outcomes from a list stamped after its fetch

## Description

`collect` stamps every pull request with the time after both list fetches finished. A pull request that merges after its page was read, but before that stamp, is stored as unmerged with a later observation time. If its outcome horizon ends in between, calibration certifies `merged_within_horizon` as false although it merged. The window is the duration of the list fetch. The behavior is older than T-096, which found it. Since T-096 it also applies when only the reviews were observed after the cutoff; before, those pull requests were not eligible.

## Acceptance

- An observation time never claims knowledge of a pull request later than the page that supplied it was requested.
- A merge during the list fetch cannot produce a certified negative merge outcome.
- Reviews get the same guarantee, or the documentation says why they do not need it.
- `docs/cohort-collection.md` describes the new meaning, and existing datasets remain readable.

## Verification Notes

- Use a synthetic transport in which a pull request merges between its page and the end of the list fetch.
- Check the effect on the cutoff rebuild and on the observation check in `prepare-validation`.

## Main code

`collect_cohort` in `src/merge_carlo/cohort.py`.

## Implementation Notes

- Since T-100, the earliest observation time of any stored pull request also decides which training weeks count. Earlier
  stamps fit that rule without a change. Then update the last paragraph of "Complete training weeks" in
  `docs/feature-builder.md`, which describes the present stamp.
