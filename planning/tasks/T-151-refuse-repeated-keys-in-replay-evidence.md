---
id: T-151-refuse-repeated-keys-in-replay-evidence
title: Refuse repeated keys in replay evidence
status: completed
priority: medium
spec_ref: specs/v0.2.0.md#end-to-end-holdout-validation-preparation
dependencies:
    - T-148-say-which-local-problem-stopped-a-command
updated_at: "2026-12-28T12:17:01Z"
---

# T-151-refuse-repeated-keys-in-replay-evidence Refuse repeated keys in replay evidence

## Description

`validate --input` keeps only the last value of a key that is set twice, without a message. A second `thresholds` replaces the declared gates, and a second `dataset_content_hash` names another dataset in the report. The file is usually written by `prepare-validation`, but the README and `docs/validation.md` also describe one that a person writes. Version 0.1.1 does the same.

T-150 closed this fault for the assumptions, coverage and reviewer files. It left this file out, because `validate` answers every bad file with "invalid or inaccessible evidence/output". A file that worked before would be refused without a reason.

## Acceptance

- `validate` refuses evidence in which an object at any depth sets a key twice, also with equal values or an escaped key. It exits with code 2 and writes nothing.
- The message names the file, and the key if the contract knows it. It shows no value and no unknown key, because the file holds pseudonyms and pull-request IDs.
- Valid evidence, also of 16 MiB, gives the same result as before.
- The documentation says what a user of 0.1.1 may have to change.

## Verification Notes

- Run `validate` on evidence with a second `thresholds`, a second `dataset_content_hash`, and a repeated key inside one arrival.
- Compare the time for a file near 16 MiB before and after.

## Main code

`load_validation_input` in `src/merge_carlo/validation.py`, and `validate` in `src/merge_carlo/cli.py`. `_unique` in `src/merge_carlo/holdout.py` already refuses repeated keys, but `holdout.py` imports `validation.py`, so it would have to move.

## Implementation Notes

- Found while implementing T-150 on 2026-12-28, and reproduced with synthetic evidence.
- T-148 changes the same message of `validate`. Do that task first, or both together.
- 2026-12-28T12:17:01Z: verification pass
