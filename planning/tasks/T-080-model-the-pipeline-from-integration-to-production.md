---
id: T-080-model-the-pipeline-from-integration-to-production
title: Model the pipeline from integration to production
status: completed
priority: medium
spec_ref: specs/v0.2.0.md#delivery-pipeline
dependencies:
    - T-089-run-integration-policies-from-saved-scenario-files
updated_at: "2026-12-25T12:35:00Z"
---

# T-080-model-the-pipeline-from-integration-to-production Model the pipeline from integration to production

## Description

Add the typed deployment pipeline with declared triggers, speed, reliability and fix-forward delay.

## Acceptance

- `per_integration` and `scheduled` triggers work, with at most one run at a time in integration order.
- Increment failure draws are keyed by replication, increment, attempt and purpose, never by run or scenario. Flake draws have their own documented key.
- Flake retries, increment failures and exhausted retries follow the spec. A failed run deploys nothing and blocks later runs until fix-forward ends.
- No increment deploys before it integrates, and a deployment failure never changes an integration.
- Integrated increments are conserved as deployed or censored, and the engine safety limit covers deployment attempts.
- Ready-to-deployment and integration-to-deployment time, attempts, runs, increments deployed per run, failures by reason, failure rate, blocked time and undeployed work are saved with denominators, censoring and undefined reasons.

## Verification Notes

- Both hand-calculated fixtures pass: deployments at 600 and 1,200, and both batches at 2,100 after a failure with a 900-second fix-forward delay.
- A flaky run that succeeds on retry is covered.
- When a flake and an increment failure hit the same 600-second run, it counts as an increment failure: with a 900-second fix-forward delay and later draws that pass, the work deploys at 2,100.

## Main code

The integration model from T-078 plus a new pipeline module. Triggers, durations and failure assumptions are selectable in saved scenario files, and deployed, waiting and failed counts are visible in the saved report.

## Settled readings

- A `per_integration` run also starts when a run or fix-forward delay ends with work waiting. The spec's 1,200-second example requires this.
- Settle all integrations at a timestamp before starting a run.
- `scheduled` skips a tick that falls in a run or fix-forward delay, and never starts an empty run.
- Only increment failures are shared across packaging. After a failed run only the failing increments draw again; the others keep their result.
- Also test simultaneous integrations, a run with passing and failing increments, and the `scheduled` trigger with exact deployed counts.

## Implementation Notes

- `run_pipeline` in `simulation/pipeline.py` runs after `run_integration` has finished and reads its integrated batches,
  so no integration, review or draw can depend on it. A scenario needs `integration` to have a `pipeline`. A
  pull-request run without one is rejected with a pointer to `one_increment_per_batch`. The rules are in `docs/limitations.md`,
  "Deployment pipeline", and the 14 `pipeline.*` measures in "Pipeline measures".
- Readings chosen here, which the owner can change:
  - Batches that integrate at the same time are ordered by batch identifier.
  - A flaky retry keeps the batches of its run and draws a new duration. Batches that integrate meanwhile wait.
  - An increment failure ends the run at its first attempt, without a retry, also if that attempt flakes.
  - The number of an increment's failure draw grows only when the increment fails a run, not with each attempt that
    carries it. Paired scenarios therefore always share these draws.
  - Duration and flake keys hold the leading increment and the number of attempts that carried it. Paired scenarios
    share them only where both are equal.
  - `max_deployment_attempts`, 100 by default, counts attempts that carry one increment, flaky retries included. An
    increment that needs one more truncates the whole replication. Work is censored if the horizon comes first.
  - Nothing happens at the horizon. A cadence counts from the run start, which is no tick itself.
  - A declared time starts at most one run, also if a failed run and its delay take no time.
  - The failure rate divides failed runs by runs that finish in the window. Blocked time is cut at the window's edges.
  - Five measures compare in pairs: deployed and undeployed increments, the two median times and blocked time. Counts of
    runs, the failure rate and averages per run do not, because runs carry different numbers of increments.
- Event times add up exactly, as in the engine. Decimal seconds that add up to a declared time can therefore miss it.
- `WeeklySchedule` in `calendars.py` holds the daylight-saving rules that duty calendars and declared times share.
- Existing behavior, not changed: a local time such as `"10:00:00,5"` is accepted although the exported schema rejects
  it, and decimals after the sixth are dropped. This applies to duty windows and now to `calendar.times`.
- Evidence: 12,000 random engine runs before the last fixes and 6,000 after them give the digest of `e95121a`, also with
  a pipeline. 16 saved bundles over 4 seeds and 4 examples differ from it only in added `pipeline` keys and rows, and
  no report changed. 68 runs that got a pipeline kept every other saved value.
- A model that steps through every second agrees on 25,000 random pipelines. A reviewer wrote a simulator from the
  documented rules. It matched every measure of 48 traced runs, and later of 60 with two assumption sets, added demand
  and an absent reviewer.
- Differential mutation: `pipeline` 411 of 424 killed. Two survivors are equivalent: `at > horizon` in `reached`, where
  the second condition covers equality, and the bisect without `lo=first`. Seven change message text and four the size
  of the half-microsecond guard. `_run_metrics`, `_pipeline`, `_integration_policies` and `_basis` in `artifacts.py`
  have no survivor in 218. `_summary_size_bound` stopped after 29 of 171 mutants with 14 survivors; its code is
  unchanged, and T-106 has its test gap. `_bundle` did not run, because a mutant took about 20 seconds.
- `integration` 728 of 740 and `PipelineConfig.policy` 31 of 31 killed. One survivor there is in new code and equivalent:
  a pipeline log exists exactly when a policy does. Three survivors in `WeeklySchedule.materialize` showed that the
  daylight-saving test could miss a dropped timezone, and its inputs now catch them. `reporting` and `runner` did not run.
- 2026-12-25T12:35:00Z: verification pass
