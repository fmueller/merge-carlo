---
id: T-085-calibrate-history-collected-after-the-cutoff
title: Calibrate history from a dataset collected after its cutoff
status: todo
priority: high
spec_ref: specs/v0.2.0.md#calibration-command
dependencies: []
updated_at: "2026-12-23T20:33:24Z"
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
