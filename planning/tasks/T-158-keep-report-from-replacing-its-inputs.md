---
id: T-158-keep-report-from-replacing-its-inputs
title: Keep report from replacing its inputs
status: todo
priority: medium
spec_ref: specs/v0.2.0.md#goals
dependencies: []
updated_at: "2026-12-29T10:27:16Z"
---

# T-158-keep-report-from-replacing-its-inputs Keep report from replacing its inputs

## Description

`report --overwrite` writes the report over any existing file. If `--out` names a results file of the bundle, such as `<bundle>/summary.json`, `manifest.json` or `replications.jsonl`, or the file given as `--validation`, the command exits 0 and that file then holds Markdown. The next `report` fails, and only a new simulation or validation restores the file. The help promises only to "replace an existing report file".

T-149 made the command safe for `<bundle>/report.md` and for the user's own files. It did not cover this case. The code that writes the file is the same in 0.1.1.

## Acceptance

- `report` refuses an `--out` that is any file of the results bundle except `report.md`, or the validation file, with and without `--overwrite`, also through another spelling of the path or a link. It exits with code 2, names the option and changes nothing.
- `<bundle>/report.md`, a new file, and an existing report elsewhere still work as before, also a new file with another name inside the bundle.
- The Python function `experiment.report` has the same protection.
- The changelog and the documentation of `report` say so.

## Verification Notes

- Compare all files of the bundle and the validation file before and after each refusal.

## Main code

`report` in `src/merge_carlo/experiment.py`, and `_BUNDLE` in `src/merge_carlo/artifacts.py`.

## Implementation Notes

- Found by round 2 of the synthetic end-to-end QA of v0.2.0 on 2026-12-29, at commit `2f5ec19`, and reproduced by the outer loop for five bundle files and the validation file.
