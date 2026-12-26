---
id: T-120-leave-later-reopened-work-out-of-validation
title: Leave later-reopened work out of the validation fit
status: todo
priority: medium
spec_ref: specs/v0.2.0.md#end-to-end-holdout-validation-preparation
dependencies:
    - T-105-refuse-evidence-without-usable-training
updated_at: "2026-12-26T09:38:30Z"
---

# T-120-leave-later-reopened-work-out-of-validation Leave later-reopened work out of the validation fit

## Description

A pull request that closed before the analysis start, was marked ready while closed, and was reopened only after the training cutoff is usable for `prepare-validation`, but `calibrate` leaves it out. Only the later reopening brought it into the dataset, so the training data depends on something that happened after the cutoff. If it is the only usable work, `prepare-validation` publishes evidence that `calibrate` refuses. T-085 kept the difference so that existing output would not change, and T-105 reproduced it. On 2026-12-26 the maintainer decided that `prepare-validation` leaves such work out too.

## Acceptance

- `prepare-validation` and `prepare_holdout` leave work out of the fit when it closed before the analysis start and was reopened only after the training cutoff. The model, the delay benchmark, the fitting counts, the coverage counts and the evidence flags all follow this rule.
- Both commands use one implementation of the rule.
- The validation interval, the starting backlog and the drafts at the cutoff are checked for the same dependence on a later event. Each is either corrected or explained in `docs/validation.md`.
- A dataset without such work gives byte-identical evidence.
- If no usable work is left, the command refuses the dataset as T-105 defined.
- `docs/validation.md` and `CHANGELOG.md` state the rule. The sentence that describes the difference between the two commands is gone.

## Verification Notes

- Use a pull request that closed before the start, became ready while closed, and was reopened after the cutoff, alone and beside usable work. Move the reopening to just before, exactly at and just after the cutoff.
- Compare varied datasets, with and without such work, with the parent commit.

## Main code

`prepare_holdout`, `_within` and `_population` in `src/merge_carlo/holdout.py`, and the `revived` rule in `build_features` in `src/merge_carlo/features.py`.

## Implementation Notes
