---
id: T-129-stop-hung-build
title: Stop a hung build after 15 minutes
status: completed
priority: low
spec_ref: specs/v0.2.0.md#merge-queue
dependencies:
    - T-108-stop-queue-property-tests-timing-out
updated_at: "2026-12-27T08:16:55Z"
---

# T-129-stop-hung-build Stop a hung build after 15 minutes

## Description

The jobs of the Build workflow had no time limit, so GitHub would stop a hung test only after its default of 6 hours. T-108 found the gap. Property tests, such as those of the merge queue, have no time limit of their own. On 2026-12-27 the maintainer chose a limit of 15 minutes.

## Acceptance

- Every job of `.github/workflows/build.yml` stops after 15 minutes.
- The hosted Build still passes.

## Verification Notes

- The last 12 Builds before the change took 1.8 to 2.3 minutes each, for all jobs together.

## Implementation Notes

- The limit applies to each job, so a hung test on one Python version does not shorten the others.
- 2026-12-27T08:16:55Z: verification pass
