---
id: T-114-warn-about-reviewers-missing-from-dataset
title: Warn about declared reviewers missing from the dataset
status: todo
priority: low
spec_ref: specs/v0.2.0.md#calibration-command
dependencies:
    - T-097-make-the-documented-calibration-path-work
updated_at: "2026-12-25T21:24:22Z"
---

# T-114-warn-about-reviewers-missing-from-dataset Warn about declared reviewers missing from the dataset

## Description

`calibrate` and `prepare-validation` accept a declared human reviewer whose pseudonym occurs nowhere in the dataset, and say nothing. A wrong account ID or a pseudonym made with another workspace key then removes review decisions from the fit, with exit code 0. Only a low `substantive_decisions` hints at it. `specs/v0.2.0.md`, "Calibration Command", makes the reviewer list an explicit input that no command guesses, so the user needs to learn when an entry has no effect. The documentation of T-097 can only ask the user to check by hand.

## Acceptance

- `calibrate` and `prepare-validation` say on the console how many declared reviewers submitted no review in the dataset, also under `--json`. The message appears only when there is at least one.
- The message holds a count and no pseudonym, login or account ID.
- Exit codes, `model.json`, `calibration.json`, `model-card.md` and `replay-evidence.json` do not change. A declared reviewer who has not reviewed yet stays valid.
- `docs/calibration.md` describes the message instead of asking the user to check `substantive_decisions`.

## Verification Notes

- Reproduced while verifying T-097: an account ID that never reviewed gives a valid pseudonym, and `calibrate` exits 0 without a message.
- Cover both commands with one known and one unknown reviewer, and with only known ones.

## Main code

`src/merge_carlo/cli.py`, `docs/calibration.md`.

## Implementation Notes
