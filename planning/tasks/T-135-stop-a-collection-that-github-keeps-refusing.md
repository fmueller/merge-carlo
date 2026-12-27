---
id: T-135-stop-a-collection-that-github-keeps-refusing
title: Stop a collection that GitHub keeps refusing
status: completed
priority: low
spec_ref: specs/v0.2.0.md#end-to-end-holdout-validation-preparation
dependencies:
    - T-131-honor-rate-limit-after-last-retry
updated_at: "2026-12-27T23:59:02Z"
---

# T-135-stop-a-collection-that-github-keeps-refusing Stop a collection that GitHub keeps refusing

## Description

If GitHub keeps refusing, `collect` still tries every remaining part. For each one it waits for all retries, and shows nothing meanwhile. With 100 pull requests and a secondary rate limit that names no time, it sends 800 refused requests in 26.7 hours and then reports every part as `retry_limit`. Before T-131 it took 23.3 hours. GitHub warns that requests during a rate limit can lead to a ban.

A long wait that GitHub asked for already ends the run quickly: a wait above `max_wait` gives `wait_limit` for all following parts without a request. A refusal that names a wait of up to an hour, or none, has no such end. The measurements of T-131 found this.

## Acceptance

- After a rate limit has outlasted the retries of a declared number of collections in a row, the rest of the run sends no request. The parts that were left out are incomplete with a reason that says so, and `--resume` can fetch them.
- A single part that fails, or a limit that ends within that number, does not stop the run.
- The task records whether server errors and broken connections in a row also stop the run.
- What was already collected is saved, and data of an earlier run is kept as it is today.
- `docs/github-transport.md` and `docs/cohort-collection.md` match the behavior.

## Verification Notes

- Use an injected clock that only the sleep moves, no jitter, a pull-request list of 100, and a `403` with the text "secondary rate limit" for every later request. Count the requests and the total wait.

## Main code

`collect_cohort` in `src/merge_carlo/cohort.py` and `GitHubTransport` in `src/merge_carlo/github.py`.

## Implementation Notes

- **Maintainer's decision, 2026-12-27.** `collect` stops early after three rate-limited parts in a row, in v0.2.0. It saves what it has and tells the user to continue later with `--resume`. Server errors and lost connections do not stop the run. A part is one collection of the transport.
- **What counts.** The last answer of a part decides. A `429`, a `403` or GraphQL error that names a limit, and a `403` that broke off after headers that prove one count. The reason of the part does not matter, so one refused up to its request budget counts too.
- **What starts the count again.** Any other answer to the request itself: data, `401`, `403` for a missing permission, `404`. This includes a retry that gets through and a page that arrives before the next one is refused.
- **What does neither.** Server errors, also with `Retry-After`; lost connections; a `403` that broke off without such headers, which is only a possible limit; answers that merge-carlo refuses or cannot read, such as invalid JSON, even with a `200`; parts that send no request. A redirect does neither as well: GitHub redirects every request to a renamed repository, so the count would never reach three.
- **REST and GraphQL have a count each.** Three refused queries stop only queries, so deployments and trunk still arrive. Three refused REST parts stop both, as the acceptance criterion asks. The merge queue events that GraphQL might still have given are then lost.
- The count is a constant of the transport, not a setting, and lasts as long as the transport.
- The new reason is `rate_limit_stop`. It is last in the list of incomplete parts, so the refused ones are named first. In `reason_to_keep` it hides every reason but a leaked token. Otherwise `unavailable` could hide that checks of trunk were left out, and nobody would learn that the run stopped.
- It is only a new value in the dataset. Schema and hashes of older datasets stay. `inspection.json` has the new field `rate_limit_stop` with the counts of core and optional parts.
- `calibrate`, `prepare-validation` and the summary of the live script name the stop if it affects core data that they need. The first two also print the full line if optional data was left out. Without it, `no_production_deployment` would look as if there were none.
- The messages about optional data said that a gap "does not affect the other collections". Refused CI checks can now end the run before the merge queue and delivery history, so they name pull requests, reviews and lifecycle events instead.
- **The live script goes on with the next repository.** Its first request shows if the limit has ended, and costs at most four refused requests. A repository that is skipped would have no dataset, so `--resume` could not continue it.
- Whole run with 100 pull requests, default limits, no jitter, before and after. The three answers for the repository and the lists are included:
  - core only, secondary limit known by its text, from the first review: 803 requests in 26.65 hours, now 15 in 0.38
  - the same from the middle: 503 in 13.32 hours, now 115 in 0.38
  - the same with `Retry-After: 600`, from the first review: 803 in 133.17 hours, now 15 in 1.83
  - all optional data, from the first review: 2015 in 67.05 hours, now 15 in 0.38
  - only the optional parts refused: 1415 in 40.38 hours, now 215 in 0.38
  - only GraphQL refused: 809 in 13.47 hours, now 417 in 0.40
  - `503`, also with `Retry-After`, a lost connection, and `Retry-After: 7200`: unchanged
- Still slow, by the decision above: a `503` with `Retry-After: 600` for every request takes 133 hours, and a limit that ends within every second part takes 17.85 hours.
- The transport of the next repository in the live script does not know the wait that GitHub asked for in the last answer for the one before. This was so before as well. T-136 covers it.
- Differential mutation run, one module at a time: `_collect` 492 of 560 killed (87.9%), the three changed functions of `completeness.py` 67 of 72 (93.1%). Four of those five survivors showed that a stop that leaves out only job lists had no test, so one was added. The run of `__init__` was stopped, because two of its mutants called GitHub. T-137 covers it.
- 2026-12-27T23:59:02Z: verification pass
