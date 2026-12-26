---
id: T-109-say-what-an-incomplete-collection-is-missing
title: Say what an incomplete collection is missing
status: completed
priority: medium
spec_ref: specs/v0.2.0.md#end-to-end-holdout-validation-preparation
dependencies:
    - T-084-retain-dismissed-review-decisions
updated_at: "2026-12-26T04:10:04Z"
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
- A missing, null or malformed `dismissed_review` in a new collection is stored as two nulls and counted. An older dataset
  lacks the object, so the stored data already tells the three cases apart. Only the collector is lenient;
  `ProjectedStore.save` still rejects an unsupported value.
- `invalid_payload` had three causes: a rejected record, two conflicting snapshots, and a response of the wrong form. A new
  attempt repeats the first, usually fixes the second and may fix the third, and nothing in the file told them apart. The
  new reasons `invalid_record` and `conflicting_records` do. Schema version 1 stays, as for other optional values.
- A collection keeps one reason. It was that of the first failed request, or `invalid_payload` if any record was rejected or
  in conflict, which could hide the one that blocks the user. Now it is a leaked token, or else the reason that is hardest
  to fix. The order of `_ADVICE` in `completeness.py` decides this and the order of the entries.
- The transport sets `invalid_response` also when a connection breaks inside a body, so a new attempt is advised. T-119 will
  retry it.
- `--resume` of the live workflow script stopped at the inspection of the earlier run, which made the advice false. It now replaces
  the two inspection files. T-118 covers a resumed run after a finished one.
- The pull request number is shown beside the ID, because GitHub's pages show only the number. Both come from the store.
- The count is printed only when it is above zero, and not when `calibrate` or `prepare-validation` fail. `inspection.json`
  always holds it. The artifacts of `calibrate` and `prepare-validation` do not.
- 80 random datasets collected at 60800d2, 60 of them incomplete, and the same ones without the fields that v0.1.1 lacked:
  hash, `inspect`, `historical`, `calibrate` at three cutoffs and `prepare-validation` at two are identical in both
  versions, apart from the added `inspect` fields, the count line and the pointer to `inspect`. 40 new collections without
  rejected records or unknown dismissals are identical too.
- Every reason that `collect` can set, except `interrupted`, was produced through the command. A plain `--resume` with the same cause failed each
  time, and following the advice completed the collection for all 14 reasons that promise it.
- Review (high tier, one reviewer without nested agents): nothing blocking. Fixed: advice that told `inspect` users to
  repeat "the same command", a leaked token hidden by an unreadable record, and a wait hidden by a failed connection. Kept:
  `invalid_payload` ranks above the waits, because a retry may not fix it. `comment-hygiene` was skipped because
  `uncomment` is not installed.
- Differential mutation against 60800d2, all 4,407 mutants in 34 minutes: cli 81.6%, features 91.7%, holdout 91.4%,
  inspection 84.5%, store 85.0%. After the review fixes, on the final code: cohort 91.4%, completeness 95.2%. CLI commands are
  decorated and get no mutants.
- 2026-12-26T04:10:04Z: verification pass
