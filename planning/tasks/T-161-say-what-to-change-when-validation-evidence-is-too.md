---
id: T-161-say-what-to-change-when-validation-evidence-is-too
title: Say what to change when validation evidence is too large
status: todo
priority: low
spec_ref: specs/v0.2.0.md#end-to-end-holdout-validation-preparation
dependencies: []
updated_at: "2026-12-29T11:30:53Z"
---

# T-161-say-what-to-change-when-validation-evidence-is-too Say what to change when validation evidence is too large

## Description

`prepare-validation` publishes only evidence that `validate` can read, so it already refuses a `replay-evidence.json` above 16 MiB with exit code 2 and writes nothing. The message is "validation evidence exceeds 16 MiB". It names neither the actual size nor what to change.

This is the first limit that a large repository reaches with this command. One fitted pull request takes about 184 bytes of evidence and one held-out pull request about 149, so the file is full after about 91,000 fitted ones, before the model reaches a limit of `simulate`.

## Acceptance

- `prepare-validation` names the limit, the actual size and a remedy that works, exits with code 2 and writes nothing. The remedy is a shorter collected interval, because an earlier cutoff only moves pull requests from one side to the other.
- The writer and `load_validation_input` use one definition of the limit.
- Evidence of exactly the limit is still written and read, and smaller evidence stays byte-identical.
- `docs/calibration.md` and `docs/validation.md` describe the new message.

## Verification Notes

- Test at and one above the limit, with a lowered limit instead of a large dataset.

## Main code

`prepare_holdout` in `src/merge_carlo/holdout.py` and `load_validation_input` in `src/merge_carlo/validation.py`, which holds the limit as a literal. `MAX_JSON_BYTES` in `src/merge_carlo/calibration.py` has the same value for models.

## Implementation Notes

- Found while implementing T-159 on 2026-12-29: a synthetic dataset with 100,000 fitted pull requests gave a readable model and was then refused for its evidence.
