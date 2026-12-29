---
id: T-164-report-a-damaged-summary-without-its-values
title: Report a damaged summary without its values
status: completed
priority: low
spec_ref: specs/v0.2.0.md#goals
dependencies: []
updated_at: "2026-12-29T20:44:12Z"
---

# T-164-report-a-damaged-summary-without-its-values Report a damaged summary without its values

## Description

`report` prints the raw Pydantic error when `summary.json` of the results bundle has the wrong form. The message repeats unknown keys and the values that were refused, takes several lines and links to `errors.pydantic.dev`. With an unknown key `PRIVATE_KEY` in `evidence`, the command exits 2 with:

```text
Cannot report: 2 validation errors for Summary
evidence.training_cutoff
  Input should be a valid string [type=string_type, input_value=1778500000, input_type=int]
    For further information visit https://errors.pydantic.dev/2.14/v/string_type
evidence.PRIVATE_KEY
  Extra inputs are not permitted [type=extra_forbidden, input_value='PRIVATE_VALUE', input_type=str]
```

`validation.json`, `model.json` and `resolved-scenarios.json` are already refused in one line without their content.

## Acceptance

- For a damaged `summary.json`, `report` exits 2 with one line that names the file and repeats no value and no unknown key.
- `render_report` in the Python API gives the same message as a `ValueError`.
- Every summary that a released version wrote is still read, with the same report.

## Verification Notes

- Test a wrong type, an unknown key and text that is not JSON through `report`, and a valid summary as a control.

## Main code

`render_report` in `src/merge_carlo/reporting.py`, which calls `Summary.model_validate_json`, and `report` in `src/merge_carlo/cli.py`, which prints the exception.

## Implementation Notes

- Found by the independent review of T-162 on 2026-12-29 and reproduced at `a60f0d0` with that change. The change did not touch this code.
- Known exception: a crafted summary that is valid under the contract, with counts whose sum over all runs has more than 4,300 digits and an incomplete comparison, still fails in rendering with Python's own message. It repeats no content, but does not name the file. A bound on the counts would change what the reader accepts.
- 2026-12-29T20:44:04Z: verification pass
- 2026-12-29T20:44:12Z: verification pass
