---
id: T-084-retain-dismissed-review-decisions
title: Retain the original decision of a dismissed review
status: todo
priority: medium
spec_ref: specs/v0.2.0.md#end-to-end-holdout-validation-preparation
dependencies: []
updated_at: "2026-12-23T20:20:42Z"
---

# T-084-retain-dismissed-review-decisions Retain the original decision of a dismissed review

## Description

GitHub's `review_dismissed` issue event carries `dismissed_review.state` and
`dismissed_review.review_id`, but the collector drops both. A dismissed review
therefore has a known submission time and an unknown decision. A dismissal after
the training cutoff can change requested-change prevalence, its decision count,
and through that count a calibration evidence flag. T-048 documents this as an
exception to its leakage rule. Retaining the two fields removes the exception.

## Acceptance

- Collection stores the original state and review ID of each dismissal, without
  its message or any other text, and older datasets remain readable.
- The as-of view restores the original decision for a dismissal after the cutoff,
  so later dismissals no longer change any fitted value or evidence flag.
- A dismissed comment-only review is not counted as a substantive decision.
- Documentation no longer lists dismissal as a route for later history.

## Verification Notes

- Extend the T-048 leakage test with a dismissal after the cutoff.
- Property list: https://docs.github.com/en/rest/using-the-rest-api/issue-event-types

## Implementation Notes
