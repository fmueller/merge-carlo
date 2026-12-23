---
id: T-079-model-continuous-review-after-integration
title: Model continuous review after integration
status: todo
priority: medium
spec_ref: specs/v0.2.0.md#review-policies
dependencies:
    - T-078-simulate-integration-policies-over-shared-work
updated_at: "2026-12-23T19:07:53Z"
---

# T-079-model-continuous-review-after-integration Model continuous review after integration

## Description

Add `continuous_post_integration_review`, where a verified batch integrates first and then enters a continuous human-review queue.

## Acceptance

- Post-integration items use the existing duty, absence, no-self-review, ordering, interruption and active-time rules.
- An unfinished item at the horizon is review debt, neither a completed review nor a failed integration.
- Created, completed and unresolved items balance.
- A finding is counted, creates no follow-up work and cannot change a terminal integration state.
- Review bypass stays a separate policy.

## Verification Notes

- Fixtures cover no available reviewer, capacity that drains debt and a finding after integration.

## Main code

The integration model from T-078 and the review-capacity code in `src/merge_carlo/simulation/engine.py` and `capacity.py`. The policy is selectable in saved scenario files and visible in the saved report.

## Implementation Notes
