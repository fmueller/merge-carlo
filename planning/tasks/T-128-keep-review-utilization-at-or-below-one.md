---
id: T-128-keep-review-utilization-at-or-below-one
title: Keep review utilization at or below one
status: completed
priority: low
spec_ref: specs/v0.2.0.md#capacity-and-throughput-comparisons
dependencies: []
updated_at: "2026-12-27T18:42:01Z"
---

# T-128-keep-review-utilization-at-or-below-one Keep review utilization at or below one

## Description

Review utilization of pull requests can be one float step above one when a reviewer is busy for the whole duty time.
`Measurement` in `src/merge_carlo/simulation/metrics.py` adds float differences of the event times, and `finish` divides
that sum by the exact duty. The rounding errors can leave the sum above the duty. `AGENTS.md` names utilization never
above one as a model invariant. No run stops because of it, and the report shows 100%.

The batch engine adds review service as exact fractions, so it should not have this defect. Merge queue utilization is
exact as well.

## Acceptance

- Review utilization and consumed review service of pull requests never exceed one and the declared duty.
- The change in the last digit of saved values is measured, and the model version rule in `docs/artifacts.md` is applied.
- A property test over fractional event times checks the bound and fails before the fix.

## Verification Notes

- Found during T-107. In 3,000 random runs on `c892eb8`, 5 had a utilization of 1.0000000000000002, one of them without a
  merge queue: 39.04200000000001 seconds consumed in 39.042 seconds of duty.

## Implementation Notes

- The engine already knew the exact seconds of every review between two events and kept only which reviews were active.
  `Measurement` now adds those seconds as fractions. They sum to at most the exact duty, and dividing two correctly rounded
  floats keeps that order. The same holds for repeat visits and new work, which add a part of the same seconds.
- Nothing is limited to the duty, so a real accounting error would still show as a value above one. The new property test
  compares consumed service with the reviewer's own account. It fails on `e68052b` with and without its pinned example.
- Service is counted before the interval is skipped for having no length as a float, because its exact length can be positive.
- In 9,000 random runs, the old engine exceeded the duty in 88 and the new one in none. The four service values changed in
  3,504 runs, by at most 3.9e-12 of the value. No pull request, event, queue or other measure changed.
- 12 experiments with the shipped scenario and merge queue examples and three invented loads: 280 of 7,560 saved rows
  changed, by at most 2.6e-13. No sign of a difference and no `report.md` changed. The demo is byte-identical.
- `MODEL_VERSION` stays, because this is a new measurement of the same history.
- `report` still opens a v0.1.1 bundle whose utilization is set to 1.0000000000000002, and shows 1.
- Run time of 1,000 pull requests and five reviewers over 60 days: 2.63 to 2.65 s before, 2.51 to 2.58 s after.
- Mutation run of the changed functions only (`Measurement.__init__`, `advance` and `finish`): 374 of 382 mutants killed. Six
  survivors are on unchanged lines of `finish`. The other two are in the new loop: one only adds a zero, and the other stops
  the loop early, which matters only if an event rounds to the horizon. All 8 mutants of the changed line in `run_fifo`
  were killed. The other functions of both modules were not run, so neither module has a verdict.
- 2026-12-27T18:42:01Z: verification pass
