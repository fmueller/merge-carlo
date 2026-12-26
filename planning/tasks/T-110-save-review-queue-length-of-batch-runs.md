---
id: T-110-save-review-queue-length-of-batch-runs
title: Save the review queue length of batch runs
status: completed
priority: medium
spec_ref: specs/v0.2.0.md#metrics
dependencies:
    - T-089-run-integration-policies-from-saved-scenario-files
updated_at: "2026-12-26T05:51:18Z"
---

# T-110-save-review-queue-length-of-batch-runs Save the review queue length of batch runs

## Description

The Metrics section of the Trunk-Based Integration spec asks for the peak and the time-average length of the review queue. Runs with an integration policy save neither: `all_work.queue_peak` and `all_work.queue_time_average` have the reason `not_a_pull_request_run`. T-079 names queue length only for review items after integration. Save both for batches that wait for blocking review, and show them in the integration section of the report.

The same section asks for completed reviews with requested changes or findings. Since T-079, runs with review after integration save findings, but batches with blocking review do not save requested changes: `all_work.requested_changes` has the reason `not_a_pull_request_run`, and no `integration.*` measure replaces it. Save that count here too.

## Acceptance

- Each run with blocking review of batches saves the peak and the time-average number of batches waiting for a review in the measurement window. The time average covers the whole window, including batches that entered the queue before it.
- Each run with blocking review of batches saves the reviews that complete in the window and those of them that request changes, whenever the batch became ready. A review that ends because its last increment left is not a completed review.
- `docs/limitations.md` defines all four measures, with their window rule and undefined reasons. The names differ from the queue of review items after integration, so that the two are never read as one.
- A queue of batches is a count of batches. It is never subtracted from a queue of pull requests, nor compared between two packagings as if the unit were the same.
- A pull-request run, a truncated run and a run without blocking review give a reason, never a zero.
- Results and draws of `run_integration` do not change, and older bundles still load.

## Verification Notes

- With one increment per batch, the number of reviews that request changes equals `all_work.requested_changes` of the matching pull-request run, where the documented differences do not apply.
- With one increment per batch, both queue values equal `all_work.queue_peak` and `all_work.queue_time_average` of the matching pull-request run.
- A hand-calculated fixture has a batch that waits across the window start.

## Main code

`src/merge_carlo/simulation/integration.py`, `simulation/metrics.py`, `artifacts.py`, `reporting.py`.

## Implementation Notes

- Found in the independent review of T-089, whose acceptance does not ask for it. More measures lower the number of pairs that fit into `summary.json`, so do this before T-106 sets the final cap.
- The end-to-end check of T-079 found the missing count of requested changes. In `examples/review-policies.yaml`, the baseline has
  a median of 5, and `review-first` has no value.
- The measures are `integration.blocking_review_queue_peak`, `blocking_review_queue_time_average`,
  `completed_blocking_reviews` and `blocking_reviews_requesting_changes`. "Integration measures" in `docs/limitations.md`
  defines them. `run_integration` records each wait when it ends, and `queue_length` measures the waits, as it does for the
  merge queue and for items after integration.
- Readings chosen here, which the owner can change:
  - A batch waits from the moment it needs a blocking review until a reviewer starts it. Each repeat review is a new wait. A
    review that pauses off duty has started, so its batch does not wait.
  - A batch counts as one while any increment is left. When the last one leaves, its wait ends, or its review ends without
    being completed.
  - The reasons follow the settings, not what happened: `reviewed_after_integration`, and `every_review_bypassed` only for a
    bypass with eligible fraction one and audit fraction zero. A run whose batches all happen to bypass has zeros. A reason
    there would drop exactly the runs without reviews from the summary.
  - None of the four has a paired delta, also between runs with the same packaging, like the other counts of batches.
  - The report lists only scenarios whose settings allow a blocking review.
- Evidence: 20,000 random batch runs and 20,000 pull-request runs give the results and the order of draws of `4b670bd`. The
  measures match a separate count at every event in the 7,645 runs that have them, and the pull-request run in 5,292 matching
  runs. 14 bundles of the seven example scenario files with 2 seeds differ only in the new rows, keys and report table.
- In `examples/review-policies.yaml`, `review-first` now has a value where the count of requested changes was missing.
- The independent review found no defect in the simulation. It found docs and report sentences that were too broad and gaps in
  assertions, among them a conflict counted as a requested change and any bypass without audits read as a full one. All are
  fixed.
- Differential mutation: `integration` 1,360 of 1,378 killed. One survivor was in new code, a `continue` that is now gone; the
  others are message text, default seeds or nothing observable, on older lines. In `reporting`, the helper that selects the
  scenarios has no survivor in 11, and `_integration` did not run. `metrics` and `artifacts` did not change. Generating the
  mutants of `integration` needs 2.4 GB, so run nothing else beside it on a machine with 4 GB.
- 2026-12-26T05:51:18Z: verification pass
