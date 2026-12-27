---
id: T-118-resume-finished-live-workflow
title: Let the live workflow script resume a finished run
status: completed
priority: low
spec_ref: specs/v0.2.0.md#calibration-command
dependencies:
    - T-109-say-what-an-incomplete-collection-is-missing
updated_at: "2026-12-27T12:29:53Z"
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

## Implementation Notes

- Choice: `--resume` replaces. Just before the new dataset is stored, `model/` and `experiment/` move whole to
  `replaced-<n>/`. Refusing would leave a finished run without any way to resume. `overwrite` would delete the whole old
  directory of the experiment, and names cannot tell a user's file from the script's: `merge-carlo report` can also rewrite
  the report there. Moving needs no such guess and keeps the earlier results. The directories add up until the user
  deletes them.
- The moment is the only `save` of a resumed collection, which comes after all requests and is atomic. If GitHub does not
  return the repository, or the script is interrupted while fetching, the earlier dataset, model and experiment therefore
  stay. After an interruption the summary stays too, unless the same run already replaced an earlier repository.
- The summary, the two inspection files, the coverage and the reviewer candidates are deleted at the same moment, so a stop
  or an interruption before they are written again leaves none from the old dataset. Before, the script replaced each
  only when it reached that step.
- Before the first request, the script refuses links at every path it replaces and other files in `inspection/`, where it
  stopped after the collection before. It checks again before it moves anything, because fetching can take long.
- A stop at `calibration-inputs` no longer links the reviewer files, which can be missing or come from the earlier run.
- Not changed: an incomplete collection replaces a complete dataset, as with `collect --resume`. The old dataset is not kept,
  and `docs/live-workflow.md` says so.
- Checked with a synthetic repository, once finished and then resumed with one more pull request: stops at fetch, save,
  export, inspection, inputs, incomplete list, incomplete reviews, calibration and simulation, and interruptions at fetch,
  save, inspection and simulation. Each left the summary and the directory as described, and the next `--resume` finished.
- Review (high tier, one reviewer without nested agents): fixed two blocking findings, a missing link check for the roster
  and the assumptions, and a false promise in the documentation that a failed collection keeps the earlier dataset. Fixed
  test gaps for the order of moving and saving, for links in parent directories and for the note about the kept dataset.
  Kept: an empty `replaced-<n>/` can remain if a deletion fails. `comment-hygiene` was skipped because `uncomment` is
  not installed.
- No module under `src/` changed, and the mutation tests cover only `src/merge_carlo/`, so there is no score.
- 2026-12-27T12:29:53Z: verification pass
