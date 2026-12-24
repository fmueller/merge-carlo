---
id: T-104-clarify-review-clock-tables
title: Clarify the review clock tables in the report
status: todo
priority: low
spec_ref: specs/v0.2.0.md#review-clocks-and-open-work
dependencies:
    - T-072-report-review-clocks-and-open-work-separately
updated_at: "2026-12-24T09:47:12Z"
---

# T-104-clarify-review-clock-tables Clarify the review clock tables in the report

## Description

The end-to-end check of T-072 found the numbers in "Review clocks and open work" correct, but four places where a reader of `report.md` could misunderstand them. The end-to-end check of T-074 added two more in the tables that follow, and the check of T-076 added wording that is unclear once a report has a merge queue. Change what the report shows, not the measures, their saved names or their values.

## Acceptance

- The report says that queue waits include the reviewers' off-duty time. In the shipped example, the first queue wait has a median of 3.3 days, mostly because duty is on Monday only.
- The report says that a clock covers only runs where it is defined, while its sample size covers every run that was not truncated. A row can therefore show a median beside a sample size of zero.
- The report says that zero repeat queue wait means no repeat visit, and zero author response means no fix was needed.
- The introduction is a short list instead of one 225-word paragraph, and the two "ready to first review start" clocks have labels that name their different populations.
- In "Work balance and reviewer service", a cell whose value is undefined in some usable runs shows how many runs it covers and the reason. Today it shows a median, or a bare `null`, as if it covered all of them.
- The text above "Merge difference per added arrival" names every difference that makes a pair undefined, including replacement demand, and says that an absence or bypass that changes nothing still counts.
- In a report with a merge queue, "Work balance and reviewer service" says that the queue its visits enter is the review queue, and the clock introduction says that the coordination delay comes before a pull request enters the merge queue.
- "Fit diagnostics" says where it lists merge queues that the validation replay never uses one, so it does not seem to contradict the merge queue scenarios in the same report.
- The first mention of trunk breakage in a report explains the term, and "red build" is replaced by plain words.
- Reports from v0.1.1 bundles still render.

## Verification Notes

- Read the rendered report of the shipped example and of a run with rare arrivals.
- Undefined demand: 20 replications with `active_service: {kind: lognormal, median_seconds: 1.0e+298, sigma: 1.6}` leave it undefined in some usable runs, with the reason `exceeds_number_range`.

## Implementation Notes

- Text and labels: `_clocks` and `CLOCKS` in `src/merge_carlo/reporting.py`. The golden reports are in `tests/unit/fixtures/`.
- Merge queue wording: `_clocks`, `_workload`, `_trunk_breakage` and `_queue_comparisons` in `reporting.py`, and
  `_STRUCTURAL_FIT_LIMITATION_LABELS` in `src/merge_carlo/validation.py`.
