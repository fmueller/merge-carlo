---
id: T-105-refuse-evidence-without-usable-training
title: Refuse validation evidence without a usable training pull request
status: completed
priority: medium
spec_ref: specs/v0.2.0.md#end-to-end-holdout-validation-preparation
dependencies:
    - T-071-calibrate-a-collected-dataset-from-the-command
updated_at: "2026-12-26T03:04:29Z"
---

# T-105-refuse-evidence-without-usable-training Refuse validation evidence without a usable training pull request

## Description

`prepare-validation` can publish held-out evidence for a model fitted on no usable pull request. `calibrate` refuses the same dataset. The maintainer decided on 2026-12-24 that both commands refuse it.

## Acceptance

- When no training pull request is usable, `prepare-validation` exits 2, names the cause with the same counts as `calibrate`, and writes nothing.
- The Python API and the live workflow script refuse it too.
- One usable training pull request is still enough, and valid datasets give the same evidence as before.
- `docs/limitations.md` or the validation documentation states the rule.

## Verification Notes

- Twelve training pull requests, all closed and reopened, with valid later arrivals: today `prepare-validation` exits 0 with `usable_pull_requests: 0`. With eleven of them reopened it must keep working.

## Implementation Notes

- `prepare_holdout` now refuses after `build_features`, before the delay benchmark. Reopened work counts in the benchmark
  but is not usable. In the other direction, a dataset without any ready time used to be refused for missing seven-day
  follow-up, which was only a consequence.
- `calibrate_model` is unchanged, including its message. Both messages share `describe_no_usable`.
- The counts cover the fitting interval: pull requests that became ready in it, or were created in it with unknown
  readiness. `calibrate` also counts older ones, so its numbers can be higher, and it accepts a dataset whose only usable
  pull requests are older than the analysis start.
- Reproduced at 435c9ba with the real commands on a mocked collection, all 56 training pull requests reopened:
  `calibrate` exited 2, `prepare-validation` exited 0 with `usable_pull_requests: 0`. Now both exit 2 with the same counts,
  and an absent or empty output directory stays as it was. With one usable, `prepare-validation` still exits 0.
- 1,500 random datasets under both policies, compared with 435c9ba: all 686 prepared with a usable pull request are
  byte-identical. 153 prepared with none are now refused. 351 that failed for another reason now name this cause, and
  the other 310 errors are unchanged.
- The live workflow script already refused through `calibrate_model`; checked with reopened work, nothing added.
- Differential mutation against 435c9ba, all mutants of both modules in 12 minutes: calibration 89.8%, holdout 91.1%. In
  the changed lines only three text mutants of the messages survived.
- Review (low tier, one reviewer without nested agents): nothing blocking. Fixed: the documentation said one usable pull
  request is enough without naming the follow-up rule, and the changelog listed a fix to an unreleased command.
  `comment-hygiene` was skipped because `uncomment` is not installed.
- Open for the maintainer: work closed before the analysis start, marked ready while closed and reopened after the cutoff
  is usable for `prepare-validation` but left out by `calibrate`. As the only usable work, it still lets the first publish
  evidence that the second refuses. T-085 kept this difference so that `prepare-validation` output stays the same.
- 2026-12-26T03:04:29Z: verification pass
