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

The end-to-end check of T-072 found the numbers in "Review clocks and open work" correct, but four places where a reader of `report.md` could misunderstand them. Change the report text only, not the measures, their saved names or their values.

## Acceptance

- The report says that queue waits include the reviewers' off-duty time. In the shipped example, the first queue wait has a median of 3.3 days, mostly because duty is on Monday only.
- The report says that a clock covers only runs where it is defined, while its sample size covers every run that was not truncated. A row can therefore show a median beside a sample size of zero.
- The report says that zero repeat queue wait means no repeat visit, and zero author response means no fix was needed.
- The introduction is a short list instead of one 225-word paragraph, and the two "ready to first review start" clocks have labels that name their different populations.
- Reports from v0.1.1 bundles still render.

## Verification Notes

- Read the rendered report of the shipped example and of a run with rare arrivals.

## Implementation Notes

- Text and labels: `_clocks` and `CLOCKS` in `src/merge_carlo/reporting.py`. The golden reports are in `tests/unit/fixtures/`.
