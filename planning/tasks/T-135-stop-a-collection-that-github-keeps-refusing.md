---
id: T-135-stop-a-collection-that-github-keeps-refusing
title: Stop a collection that GitHub keeps refusing
status: todo
priority: low
spec_ref: specs/v0.2.0.md#end-to-end-holdout-validation-preparation
dependencies:
    - T-131-honor-rate-limit-after-last-retry
updated_at: "2026-12-27T20:29:06Z"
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
