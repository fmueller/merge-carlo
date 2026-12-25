---
id: T-109-say-what-an-incomplete-collection-is-missing
title: Say what an incomplete collection is missing
status: todo
priority: medium
spec_ref: specs/v0.2.0.md#end-to-end-holdout-validation-preparation
dependencies:
    - T-084-retain-dismissed-review-decisions
updated_at: "2026-12-24T18:50:34Z"
---

# T-109-say-what-an-incomplete-collection-is-missing Say what an incomplete collection is missing

## Description

When GitHub sends a record that the projection rejects, `collect` exits 3 and prints only "Collection incomplete; resume to reconcile." Resuming fetches the same record and fails the same way, so the advice cannot work. No command names the affected pull request; it can only be found by querying `collection_status` in the SQLite file. The end-to-end check of T-084 found this with a dismissed review in an unsupported state. `prepare-validation` and the live workflow script then refuse the whole dataset.

On 2026-12-25 the maintainer decided that an unsupported state or review ID in a dismissal is stored as unknown and counted, so that it no longer makes a collection incomplete. Other rejected records still do.

## Acceptance

- A dismissal event with an unsupported state or review ID is stored with that value as null, and the collection stays complete. The other value is kept when it is valid. The unsupported value itself is never stored or printed.
- `collect`, `inspect`, `calibrate`, `prepare-validation` and the live workflow script report how many stored dismissals have an unknown state or review ID. Events from older datasets, which lack both fields, are not counted as unsupported.
- Such a dismissal follows the existing rules for a missing state or ID in `docs/feature-builder.md`, "Dismissed reviews". That section and `docs/projected-store.md` no longer say that it makes the history incomplete.
- Any other invalid field in an event still makes the collection incomplete.
- For an incomplete collection, `collect` and `inspect` name each affected kind, pull request ID and reason, up to a stated number of entries, without any text from the rejected record.
- The message suggests `--resume` only for reasons that a new attempt can fix, and otherwise says what the user can do.
- `prepare-validation` and the live workflow script point to the same information when they refuse a dataset.
- `docs/feature-builder.md`, "Dismissed reviews", says that `--resume` adds the original decisions to an older dataset, says that a dismissal without a review ID cannot be matched, and gives an example of a dismissal exactly at the cutoff with and without a rebuild.

## Verification Notes

- Collect a synthetic history with `"dismissed_review": {"review_id": 500, "state": "weird"}`, and one with a valid state and the ID `"abc"`. Both are complete, count one unknown dismissal, and work with `calibrate` and `prepare-validation`.
- Collect a history with another invalid record, such as a review in an unsupported state, then repeat it with `--resume`. It stays incomplete and is named.
- A marker string in the rejected record must not appear in any output.

## Implementation Notes

- `_DismissedReview` in `src/merge_carlo/store.py` already accepts null for both values, and `_restore_dismissed` in
  `features.py` already handles them, so no new stored value is needed.
