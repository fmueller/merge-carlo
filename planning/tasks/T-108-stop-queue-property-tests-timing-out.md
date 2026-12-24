---
id: T-108-stop-queue-property-tests-timing-out
title: Keep the merge queue property tests from failing on slow machines
status: todo
priority: low
spec_ref: specs/v0.2.0.md#merge-queue
dependencies: []
updated_at: "2026-12-24T18:27:02Z"
---

# T-108-stop-queue-property-tests-timing-out Keep the merge queue property tests from failing on slow machines

## Description

`test_failure_draws_do_not_depend_on_group_size_or_concurrency` in
`tests/unit/simulation/merge_queue_test.py` can fail without a defect. Hypothesis
applies its default deadline of 200 ms to each example. During T-084, a mutation run
on a busy two-core orb took 310 ms for one example and 62 ms when it repeated it.
Hypothesis reported `FlakyFailure`, and the mutation run stopped before it tested a
mutant. A slow CI runner could fail the build the same way.

## Acceptance

- The merge queue property tests do not fail because one example ran slowly.
- They still check the same invariants on at least as many examples.
- Property tests elsewhere that can reach the deadline are handled the same way, or
  the task records why they cannot.

## Verification Notes

- Slow the simulated queue down in a temporary copy so that one example takes longer
  than 200 ms. The test must fail before the change and pass after it.
- Compare the suite time before and after.

## Implementation Notes

- T-093 extended `test_queue_invariants` with bisect, flaky builds and abandonment and set `deadline=None` there. The
  other two queue property tests still use the default deadline.
