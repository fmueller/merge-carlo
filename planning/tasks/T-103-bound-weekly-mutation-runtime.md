---
id: T-103-bound-weekly-mutation-runtime
title: Keep the weekly mutation run inside its time limit
status: completed
priority: medium
spec_ref: specs/v0.2.0.md#mutation-discovery
dependencies: []
updated_at: "2026-12-26T02:38:07Z"
---

# T-103-bound-weekly-mutation-runtime Keep the weekly mutation run inside its time limit

## Description

The weekly `Mutation tests` workflow may reach its 90-minute job timeout once the v0.2.0 branch is merged. Four hosted runs between 2026-11-30 and 2026-12-21 took 35 to 74 minutes for 10,417 or 10,427 mutants. The branch has 12,855 mutants. If time grows in proportion, the same runs would take about 43 to 91 minutes. The two of them that used mutmut 3.10.0 would take about 61 and 83 minutes. That is an estimate; no hosted run of the branch exists. A run stopped by the timeout uploads no results and enforces no floor.

T-033 measured about 110 minutes of active time on a two-core orb. It left the workflow unchanged, because changing CI limits was outside its scope.

## Acceptance

- The `Mutation tests` job timeout is 180 minutes, as the maintainer decided on 2026-12-24. Every module and mutant stays in the full gate.
- `docs/mutation-policy.md` states the new limit, the estimate behind it, and that no hosted run of the merged code has confirmed it yet.

## Verification Notes

- The first weekly run after the merge confirms the margin. Do not start one for this task.
- Read the duration of the "Run mutation tests" step from several hosted runs, because it varied by a factor of two for the same mutants.

## Implementation Notes

- 2026-12-24T07:05:43Z: Needs the maintainer to choose the remedy (longer limit, split run, or a faster mutmut release), and acceptance needs a hosted run of the merged v0.2.0 code.
- 2026-12-24T14:15:28Z: The maintainer chose a 180-minute limit on 2026-12-24.
- 2026-12-26T02:38:07Z: verification pass
