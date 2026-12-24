---
id: T-103-bound-weekly-mutation-runtime
title: Keep the weekly mutation run inside its time limit
status: blocked
priority: medium
spec_ref: specs/v0.2.0.md#mutation-discovery
dependencies: []
updated_at: "2026-12-24T07:05:43Z"
---

# T-103-bound-weekly-mutation-runtime Keep the weekly mutation run inside its time limit

## Description

The weekly `Mutation tests` workflow may reach its 90-minute job timeout once the v0.2.0 branch is merged. Four hosted runs between 2026-11-30 and 2026-12-21 took 35 to 74 minutes for 10,417 or 10,427 mutants. The branch has 12,855 mutants. If time grows in proportion, the same runs would take about 43 to 91 minutes. The two of them that used mutmut 3.10.0 would take about 61 and 83 minutes. That is an estimate; no hosted run of the branch exists. A run stopped by the timeout uploads no results and enforces no floor.

T-033 measured about 110 minutes of active time on a two-core orb. It left the workflow unchanged, because changing CI limits was outside its scope.

## Acceptance

- A hosted run of the merged v0.2.0 code finishes with a recorded margin below the job timeout.
- The remedy keeps every module and mutant in the full gate. Raising the timeout, splitting the run, or a faster mutmut release (T-102) are options for the maintainer to choose from.
- `docs/mutation-policy.md` records the hosted runtime, the mutant count, and the limit.

## Verification Notes

- Read the duration of the "Run mutation tests" step from several hosted runs, because it varied by a factor of two for the same mutants.

## Implementation Notes

- 2026-12-24T07:05:43Z: Needs the maintainer to choose the remedy (longer limit, split run, or a faster mutmut release), and acceptance needs a hosted run of the merged v0.2.0 code.
