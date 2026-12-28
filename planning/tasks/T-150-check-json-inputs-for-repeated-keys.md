---
id: T-150-check-json-inputs-for-repeated-keys
title: Check JSON inputs for repeated keys and deep nesting
status: completed
priority: medium
spec_ref: specs/v0.2.0.md#calibration-command
dependencies: []
updated_at: "2026-12-28T08:06:08Z"
---

# T-150-check-json-inputs-for-repeated-keys Check JSON inputs for repeated keys and deep nesting

## Description

T-144 closed two faults for the attribution file. The JSON files that people write still have them:

- A key set twice keeps only the last value. With `human` written twice in the review effort, the first value is dropped without a message, and the calibrated model uses the other one. This affects `calibrate --calibration-assumptions`, `prepare-validation --assumptions` and `--assumptions` of `scripts/run_live_workflow.py`. `calibrate --coverage` uses the same reader.
- `--assumptions` and `--human-reviewers` of the live script end in a `RecursionError` traceback and exit code 1 for a deeply nested file. The other two commands already refuse it.

## Acceptance

- Each file above is refused if a key is set twice in one object. The message names the file or option and the key, if the contract knows it, and no value.
- A deeply nested file is refused by the live script with exit code 2, before it sends a request or creates anything.
- Valid files give the same result as before.
- The documentation says what a user of 0.1.1 may have to change.

## Verification Notes

- Run all three commands on a file with two different values for one origin, and on 200,000 nested lists.

## Main code

`_read_json` in `scripts/run_live_workflow.py` and `_read_json` in `src/merge_carlo/holdout.py`. The two readers could become one.

## Implementation Notes

- Found while implementing T-144 on 2026-12-28. The YAML loader does not fit these files: YAML reads some JSON numbers, such as `1e3`, as text.
- A number of more than 4,300 digits in any of these files gives Python's own message, which names no file, with exit code 2.
- 2026-12-28T08:06:08Z: verification pass
