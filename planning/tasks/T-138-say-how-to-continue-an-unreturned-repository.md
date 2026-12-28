---
id: T-138-say-how-to-continue-an-unreturned-repository
title: Say how to continue a repository that GitHub never returned
status: todo
priority: low
spec_ref: specs/v0.2.0.md#end-to-end-holdout-validation-preparation
dependencies:
    - T-136-keep-rate-limit-wait-between-repositories
updated_at: "2026-12-28T00:59:56Z"
---

# T-138-say-how-to-continue-an-unreturned-repository Say how to continue a repository that GitHub never returned

## Description

If GitHub does not return a repository in its first run, the live script stores no extraction for it, only an empty dataset file. The summary then says "repeat the command", but no form of the command works as written. The same command ends with `output directory must be absent or empty; choose a new --out`. With `--resume`, that repository ends with `resume requires one existing extraction`, on every attempt.

The text is right for `merge-carlo collect`, which deletes the empty file. The script shares it. It applies to every reason: a missing repository, denied access, a lost connection and a rate limit. Since T-136 it is easier to meet, because after a wait of more than an hour all remaining repositories end this way. `docs/live-workflow.md` says that a new `--out` is needed, but the summary does not.

## Acceptance

- The summary of the live script says what to do for a repository that GitHub never returned, and following it as written works.
- The task records the choice between naming a new `--out` in the message and letting `--resume` start such a repository.
- The messages of `merge-carlo collect` stay correct for that command, and earlier results of a repository that was collected before stay as they are today.
- `docs/live-workflow.md` matches the behavior.

## Verification Notes

- Run `main` of the script with a mocked transport and two repositories. Answer `404` for the first in one run, and `Retry-After: 7200` before the second in another. Then do what the summary says and check that both repositories are collected.

## Main code

`_run_repository` in `scripts/run_live_workflow.py` and `describe_repository_failure` in `src/merge_carlo/completeness.py`.

## Implementation Notes
