---
id: T-148-say-which-local-problem-stopped-a-command
title: Say which local problem stopped a command
status: todo
priority: low
spec_ref: specs/v0.2.0.md#goals
dependencies: []
updated_at: "2026-12-28T04:50:02Z"
---

# T-148-say-which-local-problem-stopped-a-command Say which local problem stopped a command

## Description

Some refusals do not say what to correct:

- `collect` answers an existing output directory, a bad date, a key directory inside the output and a full disk with the same sentence: "invalid input, unavailable repository, or inaccessible dataset/workspace".
- `inspect` and `validate` say only "invalid or inaccessible dataset/output" or "evidence/output" for an existing output directory.
- "scenario absence reviewer is not declared by execution", and the same for a calendar, names neither the scenario nor the missing name.

`simulate`, `calibrate` and `prepare-validation` already name such causes.

## Acceptance

- Each case above names the cause and the option, or the scenario and the missing name.
- A full disk or another local storage failure during `collect` is reported as a local problem, not as invalid input or an unavailable repository.
- Messages contain no token, no data from GitHub and no content of a dataset.
- Exit codes stay as they are, unless a documented rule requires another one. Existing data stays unchanged.

## Verification Notes

- Trigger each case with a mocked GitHub. Limit the file size or mount a small file system to fill the disk.

## Main code

`collect`, `inspect` and `validate` in `src/merge_carlo/cli.py`, `src/merge_carlo/store.py`, and `build_experiment` in `src/merge_carlo/experiment.py`.

## Implementation Notes

- Found by round 1 of the synthetic end-to-end QA of v0.2.0 on 2026-12-28, at commit `ab8fc9f`, and reproduced by the outer loop.
