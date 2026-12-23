---
id: T-085-calibrate-history-collected-after-the-cutoff
title: Calibrate history from a dataset collected after its cutoff
status: blocked
priority: high
spec_ref: specs/v0.2.0.md#calibration-command
dependencies: []
updated_at: "2026-12-23T20:29:44Z"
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
Decide whether plain calibration reuses that view or rejects such a dataset. The
spec text of Calibration Command may need a change first.

## Acceptance

- Calibrating a dataset collected after the cutoff either uses its dated history or
  fails with a message naming the cause. It never writes a model fitted on zero
  pull requests without saying why.
- The command, the Python API and the live workflow script behave the same way.
- Datasets whose snapshots predate the cutoff keep their current results.

## Verification Notes

- Reproduce with a dataset whose `observed_at` values all follow the cutoff.

## Implementation Notes

- 2026-12-23T20:29:44Z: Needs a maintainer decision: calibrate from the dated history of a dataset collected after its cutoff, or reject such a dataset. The Calibration Command spec text must follow the choice.
