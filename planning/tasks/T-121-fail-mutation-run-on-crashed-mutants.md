---
id: T-121-fail-mutation-run-on-crashed-mutants
title: Fail the mutation run when a mutant crashes
status: completed
priority: medium
spec_ref: specs/v0.2.0.md#mutation-discovery
dependencies:
    - T-117-finish-weekly-mutation-run
updated_at: "2026-12-26T13:07:53Z"
---

# T-121-fail-mutation-run-on-crashed-mutants Fail the mutation run when a mutant crashes

## Description

The mutation floor check counted a mutant whose test process crashed as not caught. The tests gave no answer for such a mutant, so the score was wrong without saying so. On 2026-12-26 the maintainer decided that a crashed mutant fails the run instead.

## Acceptance

- A mutant recorded as `segfault`, `suspicious` or `check was interrupted by user` leaves its module without a verdict, and the check exits with 2, as for a mutant that never ran.
- This holds for the full, weekly and differential checks, and for modules with fewer than ten mutants.
- The report names the module and the number of crashed mutants.
- A timeout still counts as killed, and a mutant without a covering test as not killed.
- `docs/mutation-policy.md` states the rule.

## Verification Notes

- `scripts/check-mutation-floor-test.sh` covers each outcome, a small module and a selected module.

## Implementation Notes

- 2026-12-26T13:07:53Z: Crashed, killed and interrupted mutants leave their module without a verdict.
- 2026-12-26T13:07:53Z: verification pass
