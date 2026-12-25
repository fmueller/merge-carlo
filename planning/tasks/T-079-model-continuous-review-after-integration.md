---
id: T-079-model-continuous-review-after-integration
title: Model continuous review after integration
status: todo
priority: medium
spec_ref: specs/v0.2.0.md#review-policies
dependencies:
    - T-089-run-integration-policies-from-saved-scenario-files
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
- `direct_to_trunk` runs with this review policy through the public commands.
- Review bypass stays a separate policy and is rejected in combination with this one.
- This task also adds review bypass for batches. A batch bypasses review only when every increment is eligible and none is audited; otherwise it gets blocking review. `direct_to_trunk` accepts bypass only with eligible fraction one and audit fraction zero.
- Effort for a review item is the sum over the batch's increments, and its author never reviews it.
- Integration-to-review-start, integration-to-completion, debt count and age, queue length, utilization and findings are saved with denominators, censoring and undefined reasons.
- Reports state that remediation after a post-integration finding is not modeled, and the order of simultaneous events is documented.

## Verification Notes

- A batch is ready at 0 and integrates at 600, the reviewer is on duty from 1,000 and a review takes 300 seconds: review runs from 1,000 to 1,300, and integration-to-review-start is 400 seconds. With a horizon of 1,200 there is one debt item and the integration still stands at 600.
- Compare direct-to-trunk with short-lived pull requests through the public commands and inspect the report.
- Bypass fixtures cover a batch with one ineligible increment, a batch with one audited increment, and a rejected `direct_to_trunk` scenario with eligible fraction 0.5.
- Fixtures cover no available reviewer, capacity that drains debt and a finding after integration.

## Main code

The integration model from T-078 and the review-capacity code in `src/merge_carlo/simulation/engine.py` and `capacity.py`. The policy is selectable in saved scenario files and visible in the saved report.

## Implementation Notes

- `WorkIncrement.from_arrival` does not carry `bypass_eligible` or `bypass_audited`. Only operator-supplied eligibility
  labels come from the arrival, whose identifier the increment keeps. Draw fractional eligibility and every audit flag
  with the keys `run_fifo` uses (`bypass-eligibility`, `bypass-audit`); generated arrivals have both flags unset.
