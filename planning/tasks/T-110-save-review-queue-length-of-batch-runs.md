---
id: T-110-save-review-queue-length-of-batch-runs
title: Save the review queue length of batch runs
status: todo
priority: medium
spec_ref: specs/v0.2.0.md#metrics
dependencies:
    - T-089-run-integration-policies-from-saved-scenario-files
updated_at: "2026-12-25T04:52:01Z"
---

# T-110-save-review-queue-length-of-batch-runs Save the review queue length of batch runs

## Description

The Metrics section of the Trunk-Based Integration spec asks for the peak and the time-average length of the review queue. Runs with an integration policy save neither: `all_work.queue_peak` and `all_work.queue_time_average` have the reason `not_a_pull_request_run`. T-079 names queue length only for review items after integration. Save both for batches that wait for blocking review, and show them in the integration section of the report.

## Acceptance

- Each run with blocking review of batches saves the peak and the time-average number of batches waiting for a review in the measurement window. The time average covers the whole window, including batches that entered the queue before it.
- `docs/limitations.md` defines both, with their window rule and undefined reasons. The names differ from the queue of review items after integration, so that the two are never read as one.
- A queue of batches is a count of batches. It is never subtracted from a queue of pull requests, nor compared between two packagings as if the unit were the same.
- A pull-request run, a truncated run and a run without blocking review give a reason, never a zero.
- Results and draws of `run_integration` do not change, and older bundles still load.

## Verification Notes

- With one increment per batch, both values equal `all_work.queue_peak` and `all_work.queue_time_average` of the matching pull-request run.
- A hand-calculated fixture has a batch that waits across the window start.

## Main code

`src/merge_carlo/simulation/integration.py`, `simulation/metrics.py`, `artifacts.py`, `reporting.py`.

## Implementation Notes

- Found in the independent review of T-089, whose acceptance does not ask for it. Two more measures lower the number of pairs that fit into `summary.json`, so do this before T-106 sets the final cap.
