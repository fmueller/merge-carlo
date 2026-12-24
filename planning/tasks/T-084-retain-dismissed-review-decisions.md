---
id: T-084-retain-dismissed-review-decisions
title: Retain the original decision of a dismissed review
status: completed
priority: medium
spec_ref: specs/v0.2.0.md#end-to-end-holdout-validation-preparation
dependencies: []
updated_at: "2026-12-24T18:36:46Z"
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

A `review_dismissed` event keeps `dismissed_review` with `review_id` and `state`. The
shared rebuild `as_of` restores the original state, so `calibrate`,
`prepare-validation`, the Python API and the live workflow script agree. Choices:

- A decision dismissed before the cutoff keeps its submission time but not its
  decision, as before. It was already withdrawn at the cutoff, and early collections,
  which only show `DISMISSED`, treat it the same way.
- A dismissed comment is a comment in every view, also without a rebuild.
- The first dismissal with the review's ID decides. A later one must not change what
  was known before it.
- An unsupported state or ID makes the lifecycle collection `partial`, by the rule in
  `docs/projected-store.md`. That excludes the pull request from calibration and makes
  `prepare-validation` reject the dataset, even for a dismissal after the cutoff.
- GitHub's event page gives the ID as a string and lists three states. Its endpoint
  schema gives an integer and does not restrict the state. Both ID forms are accepted.
- Schema version 1 stays. An event without the object is stored without the field, so
  older content hashes do not change.

Known limits: a review dismissed between the review and event requests keeps its
decision. A dismissal without a review ID cannot be matched, so a later complete one
then counts as the first; both GitHub schemas always include the ID.
- 2026-12-24T18:36:46Z: verification pass
