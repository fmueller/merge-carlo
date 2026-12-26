---
id: T-118-resume-finished-live-workflow
title: Let the live workflow script resume a finished run
status: todo
priority: low
spec_ref: specs/v0.2.0.md#calibration-command
dependencies:
    - T-109-say-what-an-incomplete-collection-is-missing
updated_at: "2026-12-26T03:31:21Z"
---

# T-118-resume-finished-live-workflow Let the live workflow script resume a finished run

## Description

`scripts/run_live_workflow.py --resume` collects again and then stops, if the earlier run had finished. The model directory of that run exists, and `write_calibration` refuses to replace it. The repository ends as `blocked` at the stage `calibration`, with exit code 2. By then the dataset, its inspection and the files in `inputs/` are new, while `model/` and `experiment/` still come from the old dataset. The review of T-109 found this. Before T-109, such a run stopped earlier, at the inspection.

## Acceptance

- After a finished run, `--resume` replaces the model and the experiment together with the dataset, or the script refuses before it collects anything. The choice is recorded here.
- If a resumed run stops before it has a new model, no model or experiment of the old dataset looks like its result, neither in the summary nor in the directory.
- Files that the script did not write are never deleted.
- `docs/live-workflow.md` says what `--resume` replaces.

## Verification Notes

- Run the script twice on a synthetic repository whose pull requests have dated `ready_for_review` events, the second time with `--resume` and one more pull request. At T-109 the second run prints `blocked (calibration)`.
- Repeat with a second collection that is incomplete.

## Main code

`_run_repository` in `scripts/run_live_workflow.py`. `write_calibration` and `simulate` already accept `overwrite`.
