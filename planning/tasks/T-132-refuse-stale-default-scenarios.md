---
id: T-132-refuse-stale-default-scenarios
title: Refuse a default scenario file made for other dates
status: completed
priority: low
spec_ref: specs/v0.2.0.md#calibration-command
dependencies:
    - T-118-resume-finished-live-workflow
updated_at: "2026-12-27T21:11:57Z"
---

# T-132-refuse-stale-default-scenarios Refuse a default scenario file made for other dates

## Description

`scripts/run_live_workflow.py` writes `default-scenarios.yaml` into the output directory when no `--scenarios` is given, and never changes it again. A run with `--resume` and another `--cutoff`, `--timezone` or `--horizon-days` therefore calibrates with the new values but simulates the period, time zone and warm-up of the first run, without saying so. On 2026-12-27 the maintainer decided that the script stops and explains the mismatch.

## Acceptance

- If the script would use an existing `default-scenarios.yaml` whose start, time zone, horizon or warm-up differ from what the options of this run give, it stops with exit code 2 before any request and before it changes anything.
- The message names the file and the options that differ, and says what to do: repeat the earlier options, move the file away, or pass it with `--scenarios`.
- The script never overwrites or deletes the file. Users may have edited it, and edits to other values, such as scenarios or replications, do not stop a run whose dates match.
- A file passed with `--scenarios` is used as it is. If that is the default file itself, passing it is a deliberate choice.
- `docs/live-workflow.md` describes the rule.

## Verification Notes

- Reproduced on `58c0331` with `_default_scenarios`: a first call for a cutoff of 2026-06-16, UTC and 7 days, then one for 2026-08-01, Europe/Berlin and 14 days. The file still starts on 2026-06-17, in UTC, with 7 days.

## Main code

`_default_scenarios` and `main` in `scripts/run_live_workflow.py`. `main` treats a `--scenarios` path equal to the default path like no option.

## Implementation Notes

- The check runs in `_default_scenarios` when the file exists. The output directory then exists too, and the workspace key
  is opened later, so a stop changes nothing. An invalid, unreadable or linked file and a directory stop at the same
  place; an invalid file stopped only at the simulation before, after the collection.
- The file counts as the simulation reads it. A removed horizon or warm-up is 7 days. A removed `observation_start` stops
  the run, because the simulation would refuse it. Without `execution`, the simulation takes the start from the cutoff of
  the run, so only the days are compared.
- Time zone: one calendar in the zone of the run is enough, because reviewers can work in several zones. Without
  calendars, the file names no zone, and another `--timezone` shows only in the start. Names are compared, so `Etc/UTC`
  does not match `UTC`.
- The start is compared in whole seconds, as the script writes it. If it fits the cutoff in the zone of the file, only the
  time zone is named as different.
- Around a clock change, two cutoffs can give the same start, and some starts have no cutoff. The message therefore names a
  cutoff that gives the start, not the earlier one, and only if converting it back gives the same start. It adds "and the
  earlier --start and --end", because the cutoff must lie between them.
- `--scenarios` with the path of the default file no longer creates it: a file that is passed must exist.
- The message stays within the 500 characters of `_safe_error` with the longest zone names, so it names the file without
  its directory. A test holds this.
- Checked with the real collection, calibration and simulation on synthetic HTTP: a finished run, a refused repeat with
  the same directory tree and no request, and a repeat with the named options.
- Review (medium tier, one reviewer without nested agents), no blocking finding. Fixed: `--timezone` was not named for
  files with several or no calendars; "No options match it" could be false; the changelog promised too much; tests missed
  the horizon alone, fractions of a second and the preferred zone. Kept: with calendars in several zones, a cutoff moved by
  exactly their offset is reported as another time zone, because the file does not tell them apart. A cutoff at the end of
  the year 9999 still ends in an uncaught `OverflowError`, as before. `comment-hygiene` was skipped because `uncomment` is
  not installed.
- No module under `src/` changed, and the mutation tests cover only `src/merge_carlo/`, so there is no score.
- 2026-12-27T21:11:57Z: verification pass
