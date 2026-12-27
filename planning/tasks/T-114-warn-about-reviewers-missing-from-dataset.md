---
id: T-114-warn-about-reviewers-missing-from-dataset
title: Warn about declared reviewers missing from the dataset
status: completed
priority: low
spec_ref: specs/v0.2.0.md#calibration-command
dependencies:
    - T-097-make-the-documented-calibration-path-work
updated_at: "2026-12-27T08:38:53Z"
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

- The count uses the whole exported extraction, before any rebuild at the cutoff. A review counts as submitted when it has
  an author and a submission time, whatever its state, so dismissed and comment-only reviews count. A review without an
  author counts for nobody.
- A pull-request author who never reviewed is reported too, because the estimates use a declared reviewer only through
  reviews.
- When every declared reviewer is missing, both commands still exit 0 and give the message. A `--workspace` key of another
  workspace fails earlier with `workspace key mismatch`: exit code 3 from `calibrate`, 2 from `prepare-validation`. So the
  key to check is the one that made the pseudonyms.
- `prepare-validation` now reads the reviewer file before it parses the cutoff. If both are invalid, it names the reviewer
  file instead of the cutoff, still with exit code 2.
- Old and new code wrote the same bytes to every output file for known, mixed, only missing and no reviewers.
- `preparation.json` records the number of declared reviewers, as before, so it differs between reviewer lists.
- Mutation tests of `describe_missing_reviewers`: 31/32 (96.9%), without a crash. The survivor changes only the type given
  to `cast`. They ran before the last test additions. mutmut skips the decorated commands in `cli.py`.
- 2026-12-27T08:38:53Z: verification pass
