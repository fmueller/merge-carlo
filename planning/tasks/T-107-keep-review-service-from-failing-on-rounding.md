---
id: T-107-keep-review-service-from-failing-on-rounding
title: Keep review service from failing on rounding
status: completed
priority: low
spec_ref: specs/v0.2.0.md#capacity-and-throughput-comparisons
dependencies: []
updated_at: "2026-12-27T06:57:55Z"
---

# T-107-keep-review-service-from-failing-on-rounding Keep review service from failing on rounding

## Description

`run_fifo` can stop with "review service must be finite and nonnegative" although every input is valid. While a review runs, the engine adds `float(total) - active` to the stored active time. Rounding can leave the stored value slightly above the exact total. If the next event is closer than one float step, the next difference is negative and `consume_review_service` raises.

The defect predates the merge queue, which only adds event times that can trigger it. It is rare: 18,000 random runs on 2026-12-24 did not hit it. No wrong number is reported, because the run stops.

## Acceptance

- The example below completes, and active review time is never negative or above the visit's effort.
- Results that work today keep every saved byte, or the change in the last digit is measured and the model version rule in `docs/artifacts.md` is applied.

## Verification Notes

- On `3f580ed`, without a merge queue, this raises: one reviewer on duty for a 300-second run, 200 seconds of service, immediate checks, 53.993 seconds of coordination, and pull requests ready at 0, 2.593 and 54.549, plus one at 0.556 that bypasses review.
- The same example with a merge queue build of 53.993 seconds instead of the coordination delay also raises.

## Main code

`src/merge_carlo/simulation/engine.py` (the loop over `active_assignments`) and `consume_review_service` in `domain.py`.

## Implementation Notes

- When the stored time is already above the exact total, the engine now adds nothing, and the next events make up for it.
  The alternative, storing the rounded exact total, changed the last digit of a saved result in 1 of 1,500 random runs.
- The stored time can be one float step above the exact total, only during the first visit, and never above the effort. From
  the second visit on, the exact total is at most twice the stored time, so the subtraction has no rounding error. At the
  end of a visit the total is a whole number and is stored exactly.
- An assertion on the exact seconds replaces what the domain check caught here. That check stays for other callers.
- The batch engine adds exact fractions and converts them once, so it does not have this defect. v0.1.1 has it.
- Nothing else in `engine.py` or `metrics.py` can cause this failure. Utilization slightly above one is T-128.
- The 14 bundles of the shipped examples, each as shipped and with 20 traces, and the demo are byte-identical before and
  after. Of 9,000 random runs, only the 2 that raised before differ. `MODEL_VERSION` stays, because no history changes.
- Mutation run of `run_fifo` only, stopped after about 60 minutes: 562 of 573 tested mutants killed, 5 of them by timeout, but
  22 of 595 never ran, all at the end of the function, so it has no verdict. Of the 13 on the changed lines, 12 were killed.
  The other asserts `seconds > 0`, which no test contradicts. To fit the time, most mutants ran with a timeout
  multiplier of 2 instead of 15, set only locally.
- 2026-12-27T06:57:55Z: verification pass
