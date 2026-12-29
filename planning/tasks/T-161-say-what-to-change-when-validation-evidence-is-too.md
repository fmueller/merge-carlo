---
id: T-161-say-what-to-change-when-validation-evidence-is-too
title: Say what to change when validation evidence is too large
status: completed
priority: low
spec_ref: specs/v0.2.0.md#end-to-end-holdout-validation-preparation
dependencies: []
updated_at: "2026-12-29T13:11:41Z"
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
- `prepare_holdout` compares the encoded evidence with `MAX_JSON_BYTES` of `src/merge_carlo/calibration.py` before it writes the file. `load_validation_input` now uses the same constant and keeps its message, which `validate` shows for a file from elsewhere.
- Reproduced with the real commands on a synthetic dataset of 98,000 fitted and 12,000 held-out pull requests. Before and after, `prepare-validation` exits 2 and writes nothing. The message was "validation evidence exceeds 16 MiB" and is now "the evidence would hold 19,052,009 bytes, but validate reads at most 16,777,216; collect a shorter interval".
- The remedy works: with a collection that starts 8 weeks later, the evidence has 11,839,209 bytes, and `prepare-validation` and `validate` exit 0. With a cutoff 10 weeks earlier it still has 17,876,930 bytes and is refused.
- Evidence of exactly 16,777,216 bytes is written and read, and all output files are identical to those of the unchanged code. With one byte more it is refused.
- An earlier cutoff can still help just above the limit: it saved 6 to 12%. Duty windows of the scenario file count too, about 92 bytes each. If they fill the file, only an earlier end of the collected interval or a later cutoff helps. `docs/calibration.md` says so; the message names the remedy for the usual case.
- After an earlier cutoff, which the model limits of T-159 name first, `prepare-validation` can still refuse the evidence. `docs/calibration.md` recommends the shorter interval there, and the shared message of `write_calibration` stays.
- Mutation tests, limited to `prepare_holdout` and `load_validation_input`: 434 of 478 mutants killed, among them all of the new size check. Ten survivors are on changed lines: two read more bytes than needed, with the same result, and eight change JSON formatting arguments, which no test pinned before either.
- 2026-12-29T13:11:41Z: verification pass
