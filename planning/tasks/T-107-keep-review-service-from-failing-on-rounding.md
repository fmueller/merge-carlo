---
id: T-107-keep-review-service-from-failing-on-rounding
title: Keep review service from failing on rounding
status: todo
priority: low
spec_ref: specs/v0.2.0.md#capacity-and-throughput-comparisons
dependencies: []
updated_at: "2026-12-24T15:20:07Z"
---

# T-107-keep-review-service-from-failing-on-rounding Keep review service from failing on rounding

## Description

`run_fifo` can stop with "review service must be finite and nonnegative" although every input is valid. While a review runs, the engine adds `float(total) - active` to the stored active time. Rounding can leave the stored value slightly above the exact total. If the next event is closer than one float step, the next difference is negative and `consume_review_service` raises.

The defect predates the merge queue, which only adds event times that can trigger it. It is rare: 18,000 random runs on 2026-12-24 did not hit it. No wrong number is reported, because the run stops.

## Acceptance

- The example below completes, and active review time is never negative or above the visit's effort.
- Results that work today keep every saved byte, or the change in the last digit is measured and the model version rule in `docs/artifacts.md` is applied.

## Verification Notes

- On `2e00239`, without a merge queue, this raises: one reviewer on duty for a 300-second run, 200 seconds of service, immediate checks, 53.993 seconds of coordination, and pull requests ready at 0, 2.593 and 54.549, plus one at 0.556 that bypasses review.
- The same example with a merge queue build of 53.993 seconds instead of the coordination delay also raises.

## Main code

`src/merge_carlo/simulation/engine.py` (the loop over `active_assignments`) and `consume_review_service` in `domain.py`.

## Implementation Notes
