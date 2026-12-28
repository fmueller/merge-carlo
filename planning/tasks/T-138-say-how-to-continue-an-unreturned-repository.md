---
id: T-138-say-how-to-continue-an-unreturned-repository
title: Say how to continue a repository that GitHub never returned
status: completed
priority: low
spec_ref: specs/v0.2.0.md#end-to-end-holdout-validation-preparation
dependencies:
    - T-136-keep-rate-limit-wait-between-repositories
updated_at: "2026-12-28T02:05:41Z"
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

- **Choice: name a new `--out`; `--resume` still does not start such a repository.** This only adds a sentence to the summary, fits what `docs/live-workflow.md` already said, and leaves `--resume` with one meaning: it replaces a dataset that exists. If `--resume` started these repositories, the user would not need a second directory. But the script would then need rules for a dataset without an extraction, and `merge-carlo collect --resume` would still refuse one. The maintainer has not decided this. To change it, replace `_START_AGAIN` and the branch that uses it.
- **Condition.** The advice follows the text about the cause if the collection fails and the dataset holds no extraction. It does not depend on `--resume`: a later `--resume` run over the empty dataset gives the same advice, also if GitHub refuses again. Before, that run gave only the cause, for most causes with "repeat the command", which could not work either.
- **Several repositories.** Only the summary of an unreturned repository has the advice, and it says to pass `--repo` only for repositories with this advice. The others are not collected a second time.
- A repository that was collected before keeps its dataset and its text. Repeating with `--resume` works for it.
- `describe_repository_failure` is unchanged, because its text is right for `merge-carlo collect`, which deletes the empty file. Results, stages, exit codes and order are unchanged. No other printed line contradicts the advice, and such a repository has no `inspection/report.md`.
- The longest message has 394 characters. The script cuts at 500.
- If GitHub refuses and the stored manifest is also damaged, the summary now names the damaged manifest instead of the refusal. That dataset cannot be resumed anyway.
- Checked with `main`, a mocked transport and two repositories, for a `404` of the first and for `Retry-After: 7200` before the second. Following the summary collected and simulated the missing repository with exit code 0, and requested only that one. The same command and `--resume` still fail, as before.
- No module under `src/` changed, and the mutation tests cover only `src/merge_carlo/`, so there is no score.
- 2026-12-28T02:05:34Z: verification pass
