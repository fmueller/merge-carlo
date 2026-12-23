---
id: T-085-calibrate-history-collected-after-the-cutoff
title: Calibrate history from a dataset collected after its cutoff
status: completed
priority: high
spec_ref: specs/v0.2.0.md#calibration-command
dependencies: []
updated_at: "2026-12-23T21:17:17Z"
---

# T-085-calibrate-history-collected-after-the-cutoff Calibrate history from a dataset collected after its cutoff

## Description

`build_features` ignores every pull request observed after the training cutoff. A
dataset collected once, after the fact, therefore calibrates on no history. On the
Helm dataset collected for T-048, plain feature construction at the cutoff found 0
usable pull requests and 34 empty weeks, while `prepare-validation` found 712.
`scripts/run_live_workflow.py` still calibrates this way and only shows evidence
flags. The `calibrate` command of T-071 would inherit the problem, because the spec
makes it a thin layer over the same function.

T-048 rebuilds the dataset as of the cutoff before calling `build_features`.
The maintainer decided that plain calibration uses the same rebuild, and the
Calibration Command section of the spec states the rule. T-071 adds the command
afterwards, so this task covers the Python API and the live workflow script.

## Acceptance

- When any pull request created before the cutoff was observed after it, calibration
  uses the dated history from before the cutoff, through one implementation shared
  with `prepare-validation`. The outputs state that the rebuild was used.
- Changing only history after the cutoff leaves the model files byte-identical, apart
  from the recorded dataset hash and the exceptions documented by T-048.
- Size, head commit and draft state are unavailable in the rebuilt view and never
  come from later snapshots.
- When the rebuilt view holds no usable pull request, calibration fails with a
  message naming the cause and writes no bundle.
- The Python API and the live workflow script behave the same way.
- Datasets whose snapshots all predate the cutoff keep their current results, and
  `prepare-validation` output stays byte-identical.

## Verification Notes

- Reproduce with a dataset whose `observed_at` values all follow the cutoff.
- Also cover a dataset observed partly before and partly after the cutoff, and an
  event dated exactly at the cutoff.

## Implementation Notes

- 2026-12-23T20:29:44Z: Needs a maintainer decision: calibrate from the dated history of a dataset collected after its cutoff, or reject such a dataset. The Calibration Command spec text must follow the choice.

### What changed

- `as_of` moved from `holdout.py` to `features.py`. `build_features` calls it when a
  pull request created before the cutoff was observed after it; `prepare_holdout`
  still calls it directly. The live workflow script needed no code change.
- `calibrate_model` replaces the supplied readiness, origin and exclusion counts
  with those of the rebuilt view, because the supplied ones carry later history into
  the evidence flags.
- `calibration.json`, the model card and the evidence references in `model.json`
  state the rebuild. `prepare-validation` bundles do not, to stay byte-identical.
- A pull request closed before the analysis start and reopened after the cutoff is
  left out of plain calibration. The collector keeps it only for that reopening.
- The rebuild never certifies weeks after the collected interval, and never treats
  a pull request last observed before the cutoff as known up to it.

### Evidence (2026-12-23)

- Compared with 2e766be on 150 random datasets each: `prepare-validation` output and
  calibration of early snapshots are byte-identical.
- On 150 random datasets, rewriting only later history left all three model files
  identical 149 times; one dataset had no usable pull request and stopped with that
  message.
- An independent reviewer ran 150 random histories through the real collector and
  store, once just after the cutoff and after three random futures. All matched.
  Without the filter for reopened work, 39 differed.
- Not rerun: the Helm dataset of T-048 is not available here.
- `mise run check` passed with 876 tests in 20 s (872 before). Differential mutation
  against 2e766be passed the floor: calibration 89.1%, features 88.6%, holdout 91.5%.

### Review

High-tier review by a coordinator and three specialists. One blocking defect, the
reopened work above, was fixed with a failing test first. Kept as documented
behavior: a dataset with no pull request created before the cutoff is not rebuilt, as
the spec states, so its coverage counts describe later pull requests; and an
incomplete collection of a later pull request still marks the model exploratory.
- 2026-12-23T21:17:17Z: verification pass
