---
id: T-136-keep-rate-limit-wait-between-repositories
title: Keep a rate limit's wait between repositories
status: todo
priority: low
spec_ref: specs/v0.2.0.md#end-to-end-holdout-validation-preparation
dependencies:
    - T-135-stop-a-collection-that-github-keeps-refusing
updated_at: "2026-12-27T23:08:16Z"
---

# T-136-keep-rate-limit-wait-between-repositories Keep a rate limit's wait between repositories

## Description

The live script creates a new transport for each repository. The transport keeps the time before which GitHub wants no request, so the next repository does not know it and sends its first request at once. The limit belongs to the token, so it still holds. GitHub warns that requests during a rate limit can lead to a ban.

With three repositories and `Retry-After: 600` on every request after the first pull-request lists, T-135 measured this: the first repository stops after its last refusal at 6600 seconds. The second is requested at 6600 seconds, although GitHub asked for a wait until 7200, and the third at 8400 instead of 9000. The same happens after a last answer with `x-ratelimit-remaining: 0`.

## Acceptance

- The script sends no request for the next repository before the time that GitHub named in the last answer for the one before, or 60 seconds after a limit without a deadline.
- A stop of one repository still lets the next one try, as T-135 decided. If the wait is longer than `max_wait`, the task records what happens to the remaining repositories.
- A repository that GitHub never returned cannot be continued with `--resume`. The task records whether this stays.
- `docs/live-workflow.md` matches the behavior.

## Verification Notes

- Run `main` of the script with an injected clock that only the sleep moves, no jitter, three repositories, and a `429` with `Retry-After: 600` for every request after the lists of the first one. Record the time of each request.

## Main code

`_run_repository` in `scripts/run_live_workflow.py` and `GitHubTransport` in `src/merge_carlo/github.py`. One transport for all repositories would keep the wait, but also the count of T-135.

## Implementation Notes
