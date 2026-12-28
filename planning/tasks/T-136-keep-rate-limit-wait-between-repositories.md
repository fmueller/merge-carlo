---
id: T-136-keep-rate-limit-wait-between-repositories
title: Keep a rate limit's wait between repositories
status: completed
priority: low
spec_ref: specs/v0.2.0.md#end-to-end-holdout-validation-preparation
dependencies:
    - T-135-stop-a-collection-that-github-keeps-refusing
updated_at: "2026-12-28T01:46:45Z"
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

- **One transport for the whole run.** It keeps the wait. The new `reset_refusals` starts the count of T-135 again for each repository, so a stop in one still lets the next one try. All limits of `TransportLimits` hold per collection. `requests_sent` now runs across repositories, but its only reader compares it with its value at the start of the delivery history, which the script does not request.
- Only the rest of the wait is slept. Calibration and simulation of the repository before count toward it.
- **The transport also dropped waits.** It kept `x-ratelimit-remaining: 0` only from a refusal or a page that it accepted. After a `404`, a `401`, an unsafe redirect or a page that it refused, the next request went out at once, so a first repository that does not exist could lose the wait. Now every answer with a readable `Retry-After` or `x-ratelimit-remaining: 0` delays the next request. This also holds within one repository and for `collect`.
- **More than an hour, or no end.** Nothing is sent for the remaining repositories while more than `max_wait` is left. Each is checked on its own, so one that comes up after enough local work still runs. The others are blocked in the collection stage with "GitHub asked for a wait of more than an hour because of a rate limit", and the exit code is 3. Before, the script asked GitHub again at once. A wait that is not finite lasts for the rest of the run. The transport adds up to a second of jitter after a refusal before it compares, as before, so a `Retry-After` of exactly 3600 also counts as more than an hour.
- **What they leave.** A new run leaves an empty `dataset/dataset.sqlite` and nothing else. `--resume` cannot continue it, and the same command refuses the directory, so they need a new `--out`. This stays, as T-118 documented it. The summary only says to repeat the command, as for every repository that GitHub never returned. T-138 covers that. With `--resume`, an earlier dataset and its results stay, and a later `--resume` works.
- The script prints a line before each wait of 10 seconds or more, with the time in UTC when it goes on. Before, it printed nothing until a repository ended. Shorter waits are the usual retries.
- A transport that cannot be created now ends the run with exit code 2 before the first repository, instead of blocking every repository.
- Times of the requests in seconds, before and after, with three repositories and refusals for every request after the lists of the first. Its last request is at 6600 or 1380 both times:
  - `Retry-After: 600`: second from 6600, now 7200; third from 8400, now 9600
  - no deadline: second from 1380, now 1440; third from 1800, now 1920
  - `Retry-After: 7200`: second and third at 0, now not requested
  - no refusal, a `404` without these headers or a lost connection in the first: unchanged
- Differential mutation run for the two functions whose logic changed: 495 of 562 detected (88.1%), none crashed. By function name, `_collect` 490 of 556 and `reset_refusals` 5 of 6. The survivor of the latter starts the count at one instead of zero.
- 2026-12-28T01:46:45Z: verification pass
