---
id: T-120-leave-later-reopened-work-out-of-validation
title: Leave later-reopened work out of the validation fit
status: completed
priority: medium
spec_ref: specs/v0.2.0.md#end-to-end-holdout-validation-preparation
dependencies:
    - T-105-refuse-evidence-without-usable-training
updated_at: "2026-12-26T13:03:49Z"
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

- The rule moved from `build_features` into `as_of`, the one function both commands use to rebuild history.
  `prepare_holdout` always rebuilds, because it refuses a dataset observed before the analysis end, so the condition in
  `build_features` needs no counterpart there.
- Rule as implemented: the last close known at the cutoff lies strictly before the analysis start. A reopening exactly at
  the cutoff is after it. Earlier reopenings that were closed again before the start do not count.
- The delay benchmark never held such work, because it closed before it became ready. The model, the counts and the flags
  did.
- Validation interval, corrected: `as_of` at the analysis end now applies the same rule. Such work reopened only at or
  after the end was counted, and without an author it raised `arrivals_unplaced`, which is evidence. No arrival or other
  observed outcome changes. Work reopened inside the interval stays an arrival, as `docs/validation.md` explains.
- Starting backlog and drafts, explained: they hold only work open at the cutoff, which the collector keeps anyway.
- 1,200 generated datasets under both policies, compared with 4d7e84e: `calibrate` never changed. All 637 datasets
  without such work gave the same files or the same error. Affected datasets gave the parent's fit with that work removed
  from the dataset, in all 458 comparable cases; `already_fitted`, arrivals, benchmark, backlog and drafts never changed.
- With such work as the only usable work, the parent published evidence. Now the command refuses it as T-105 defined.
- Differential mutation of `features`, the only changed module: 91.6% (1,222 of 1,334) in 20 minutes with one worker. With
  the default two, generation ran out of memory at 4 GB. On the changed lines only a `cast` mutant survived.
- Review (medium tier, three reviewers and a final check): no code defect. Fixed: a missing test for a rule that leaves
  out too much, one for repeated closes, and documentation that was broader than the behavior. `comment-hygiene` was
  skipped because `uncomment` is not installed.
- 2026-12-26T13:03:49Z: verification pass
