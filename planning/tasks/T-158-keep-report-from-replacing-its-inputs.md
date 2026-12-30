---
id: T-158-keep-report-from-replacing-its-inputs
title: Keep report from replacing its inputs
status: completed
priority: medium
spec_ref: specs/v0.2.0.md#goals
dependencies: []
updated_at: "2026-12-29T11:13:37Z"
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

- Found by round 2 of the synthetic end-to-end QA of v0.2.0 on 2026-12-29, at commit `4adc8d0`, and reproduced by the outer loop for five bundle files and the validation file.
- `bundle_file` in `src/merge_carlo/artifacts.py` names the bundle file that a path leads to. It compares the place (directory and name), the target of a link that stands for a bundle file, and the file itself, so it also finds hard links and missing files. `report` checks the validation file first.
- `missing/../file` does not exist until `write_report` creates `missing`, and then leads to the file. The check therefore resolves the parent of `--out` first. Before, `--out none/../link` could also replace a link.
- A file system ignores case if the manifest is also found as `MANIFEST.JSON`. This was checked on a real one, an NTFS image mounted with `lowntfs-3g -o ignore_case`. There, `<bundle>/REPORT.md` used to replace the report without updating its hash in the manifest. Now it is treated as `report.md`.
- A hard link to `report.md` under another name stays a report of its own.
- Accepted: on a file system that ignores case, a dangling link in place of a bundle file is not recognized if its target differs from `--out` in case. With `traces.jsonl` missing, `--out <bundle>/traces.jsonl/x.md` still creates a directory of that name. Neither loses data, and both were so before.
- Other commands: `schema`, `demo`, `inspect`, `validate`, `prepare-validation` and `collect` refused every `--out` that held or was one of their inputs. `simulate --overwrite` and `calibrate --overwrite` did too, except for an input that the user saved under the exact name of a bundle file in an otherwise complete bundle, such as a scenario file named `<out>/summary.json`. This was left as it is.
- Mutation tests of `bundle_file` and `report`, limited to these two functions: 96 of 98 mutants killed. One survivor decorates the message about the validation file. The other changes the default of `overwrite`, which this task did not touch.
- 2026-12-29T11:13:37Z: verification pass
