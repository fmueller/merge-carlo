---
id: T-104-clarify-review-clock-tables
title: Clarify the review clock tables in the report
status: completed
priority: low
spec_ref: specs/v0.2.0.md#review-clocks-and-open-work
dependencies:
    - T-072-report-review-clocks-and-open-work-separately
updated_at: "2026-12-27T03:07:52Z"
---

# T-104-clarify-review-clock-tables Clarify the review clock tables in the report

## Description

The end-to-end check of T-072 found the numbers in "Review clocks and open work" correct, but four places where a reader of `report.md` could misunderstand them. The end-to-end check of T-074 added two more in the tables that follow, and the check of T-076 added wording that is unclear once a report has a merge queue. Change what the report shows, not the measures, their saved names or their values.

## Acceptance

- The report says that queue waits include the reviewers' off-duty time. In the shipped example, the first queue wait has a median of 3.3 days, mostly because duty is on Monday only.
- The report says that a clock covers only runs where it is defined, while its sample size covers every run that was not truncated. A row can therefore show a median beside a sample size of zero.
- The report says that zero repeat queue wait means no repeat visit or repeat visits that start at once, and zero author
  response means no fix was needed or fixes take no time.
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

### Result

- The acceptance point on zeros was incomplete and is corrected above. In a run with duty around the clock and no response
  delay, merged pull requests had a median of 2 completed visits, a repeat wait of 0 and an author response of 0.
- `_clocks` starts with a list. Labels name the population first: "First reviews", "All merges" or "Reviewed merges".
- `_workload` compares the defined runs of a cell with the usable ones. If they differ, the cell shows the number of
  undefined runs and the reasons, or `not_recorded` for a bundle without reasons. Truncated runs alone add nothing.
- Undefined demand: the setup in the verification notes, with a busier model, left it undefined in 6 of 20 runs. The old
  report showed only the median.
- `_added_arrivals` takes its list from `_only_demand_added` in `artifacts.py`.
- Trunk breakage is explained once, in "Scenario comparison" with a merge queue and otherwise in "Integration policies". A
  report with neither does not mention it.
- "Fit diagnostics" says for each limitation that it is never part of the validation replay, instead of "unsupported in v0.1".
- `docs/limitations.md` no longer says that demanded service describes the use of the declared duty.
- Length in words, on the same saved bundles: 11032 before and 11040 after for the shipped example with two sets, of which
  10 are list markers. Reports with a queue and policies are 15 to 19 words shorter. New reasons in cells add to it.
- Readings chosen here, which the owner can change: the label "All merges" for ready to merge with bypassed merges, and a
  shorter repeated sentence on trunk breakage.
- The independent review had 6 findings and one leftover, none blocking. All are fixed, except that most reports keep the
  few extra words above.
- Differential mutation of `reporting` ran `_workload` and the changed expressions of `_integration` and `render_report`:
  133 of 134 killed, none crashed. The survivor changes the empty text for a bundle without pull-request runs. `_clocks` and
  `validation` changed only in text and were not run, so there is no verdict for the whole modules.
- 2026-12-27T03:07:52Z: verification pass
