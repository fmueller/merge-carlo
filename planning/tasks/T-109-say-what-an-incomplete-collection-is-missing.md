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

## Acceptance

- For an incomplete collection, `collect` and `inspect` name each affected kind, pull request ID and reason, up to a stated number of entries, without any text from the rejected record.
- The message suggests `--resume` only for reasons that a new attempt can fix, and otherwise says what the user can do.
- `prepare-validation` and the live workflow script point to the same information when they refuse a dataset.
- `docs/feature-builder.md`, "Dismissed reviews", says that `--resume` adds the original decisions to an older dataset, says that a dismissal without a review ID cannot be matched, and gives an example of a dismissal exactly at the cutoff with and without a rebuild.

## Verification Notes

- Collect a synthetic history with `"dismissed_review": {"review_id": 500, "state": "weird"}`, then repeat it with `--resume`.
- A marker string in the rejected record must not appear in any output.

## Implementation Notes

- Open maintainer decision: whether an unsupported state or ID in a dismissal should be stored as unknown instead of making
  the collection incomplete. An event with a null state already costs only the decision. Follow the answer if it is
  recorded here; otherwise keep the current rule.
