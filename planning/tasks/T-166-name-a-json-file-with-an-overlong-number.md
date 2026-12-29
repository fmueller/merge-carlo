---
id: T-166-name-a-json-file-with-an-overlong-number
title: Name a JSON file with an overlong number
status: completed
priority: low
spec_ref: specs/v0.2.0.md#goals
dependencies: []
updated_at: "2026-12-29T21:46:35Z"
---

# T-166-name-a-json-file-with-an-overlong-number Name a JSON file with an overlong number

## Description

If `manifest.json`, `validation.json` or `model.json` holds a whole number of more than 4,300 digits, `report` or `simulate` exits 2 with Python's own message, which does not name the file and suggests a function that the user cannot call:

```text
Cannot report: Exceeds the limit (4300 digits) for integer string conversion: value has 5000 digits; use sys.set_int_max_str_digits() to increase the limit
```

Every other kind of invalid JSON in these files gives a message such as `invalid validation artifact`. The message repeats no content, and only a damaged or crafted file causes it.

## Acceptance

- `report` with such a number in `manifest.json` or `validation.json`, and `simulate` with one in `model.json`, exit 2 with one line that names the artifact like the messages for other invalid JSON.
- The messages for text that is not JSON, for deep nesting and for files above 16 MiB stay the same.

## Verification Notes

- Test one number of 5,000 digits through the shared reader, by extending an existing test of invalid artifacts.

## Main code

`_read_json` in `src/merge_carlo/experiment.py`, which catches `json.JSONDecodeError` but not the plain `ValueError` that `json.loads` raises here. `_read_json` in `src/merge_carlo/holdout.py` already handles it.

## Implementation Notes

- Found by the independent review of T-164 on 2026-12-29 and reproduced at `103719f` with that change for all three files. The change did not touch this code.
- Not part of this task: a `summary.json` with consistent replication counts of about 4,300 digits passes the contract, and rendering then fails with the same Python message.
- 2026-12-29T21:46:35Z: verification pass
