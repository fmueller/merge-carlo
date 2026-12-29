---
id: T-156-check-the-stored-dataset-before-the-live-script
title: Check the stored dataset before the live script resumes
status: completed
priority: low
spec_ref: specs/v0.2.0.md#goals
dependencies: []
updated_at: "2026-12-29T07:40:24Z"
---

# T-156-check-the-stored-dataset-before-the-live-script Check the stored dataset before the live script resumes

## Description

Since T-154, `collect --resume` checks the whole stored dataset before the first request and refuses a damaged one unchanged. `scripts/run_live_workflow.py --resume` opens the same kind of dataset with `_ResumedStore` and calls `collect_cohort` directly, so it does not have this check:

- A stored record that is damaged is replaced without a word if the new collection succeeds.
- Damage to an index can stop the script only at the save, after all requests to GitHub.

The script already refuses a dataset that cannot be opened, such as a truncated one.

## Acceptance

- `scripts/run_live_workflow.py --resume` refuses a damaged dataset before any request to GitHub for that repository, and says that the dataset is damaged.
- The dataset and the earlier results of that repository stay unchanged, and the other repositories of the run continue as they do after any other blocked repository.
- An unfinished write of a killed run is still undone, and a dataset without an extraction still gets the advice to start again with a new `--out`.
- `docs/live-workflow.md` says so.

## Verification Notes

- Use the mocked GitHub of `tests/unit/live_workflow_test.py`. Damage one stored review record, and in a second case one index page, and count the requests.

## Main code

`_run_repository` and `_ResumedStore` in `scripts/run_live_workflow.py`, and `read_dataset` in `src/merge_carlo/inspection.py`.

## Implementation Notes

- Found by the independent review of T-154 on 2026-12-28. A dataset with an invalid review record was replaced without a message. Version 0.1.1 has no such check either.
- Call `read_dataset` only after the store was opened, because opening it undoes an unfinished write.
- The script now calls `read_dataset` as `collect` does. It ignores `ExtractionError`, because `collect_cohort` already refuses a dataset without exactly one extraction, and the advice for an empty one belongs to that refusal. This refusal still comes after one request.
- Measured with mocked GitHub on nine kinds of damage. Before, a damaged review record was replaced with exit 0. A missing table and two kinds of damage to the index of the reviews stopped the script after all 23 requests, with the earlier results moved. A dataset whose extraction was hidden by damage got the advice for an empty one. Now all nine end with exit code 3, no request and unchanged files.
- Datasets written by version 0.1.1, one complete and one without reviews, resume with the same stored rows and the same model as before the change.
- Exit code 3 is that of every repository blocked in the collection stage. `collect` exits 2 for the same damage.
- The message does not say that the dataset is damaged for an empty file, a damaged fingerprint of the key, or byte 18 of the file header (see T-154). The script refuses these without a request too.
- 2026-12-29T07:40:24Z: verification pass
