---
id: T-131-honor-rate-limit-after-last-retry
title: Honor a rate limit after the last retry
status: completed
priority: low
spec_ref: specs/v0.2.0.md#end-to-end-holdout-validation-preparation
dependencies: []
updated_at: "2026-12-27T20:51:59Z"
---

# T-131-honor-rate-limit-after-last-retry Honor a rate limit after the last retry

## Description

When the last allowed attempt for a page is refused, the transport ends the collection with `retry_limit` and drops the `Retry-After` or rate-limit reset time of that answer. The next collection on the same transport then sends its first request at once, although GitHub has just asked for a wait. `collect` reads the reviews and lifecycle events of many pull requests in a row, so each one can repeat this. The review of T-119 found it, and the code from before T-119 behaves the same.

An answer that breaks off on the last allowed attempt loses its rate-limit headers in the same way and ends in `network_error`.

## Acceptance

- After a collection ends in `retry_limit` or `network_error`, the next collection on the same transport does not send a request before the time that the last answer's `Retry-After` names, or its `x-ratelimit-reset` if `x-ratelimit-remaining` is `0`.
- A wait longer than `max_wait` still ends in `wait_limit` without a request.
- The task records whether a 5xx answer or a connection failure without rate-limit headers also delays the next collection.
- `docs/github-transport.md`, "Bounds and retries", matches the behavior.

## Verification Notes

- Use `max_retries=1`, a `429` with `Retry-After: 600` for every request, a clock that only the injected sleep moves, and no jitter. Collect `/a`, then `/b`. At T-119, `/a` is requested at 0 and 600 seconds, and `/b` also at 600 seconds instead of 1200.

## Main code

`GitHubTransport._collect` in `src/merge_carlo/github.py`, where `retry_limit` and `network_error` are returned before `_ready_at` is set.

## Implementation Notes

- The three branches that retry now share `_back_off`. Waits, requests and reasons within one collection are unchanged.
- **No limit, no delay.** A 5xx answer, a connection failure or another broken answer without rate-limit headers does not delay the next collection. It is not a request to slow down, and the next collection has its own retries. A 5xx with `Retry-After`, or with `x-ratelimit-remaining: 0`, does delay it.
- **60 seconds for a limit without a deadline.** This covers a `429`, a secondary limit known only by its text, and a GraphQL `RATE_LIMITED`. GitHub asks for at least one minute. The backoff belongs to a page, so it does not go on to 480 seconds: every following collection would then wait that long as well.
- A `403` that broke off without headers also counts as a limit without a deadline, as in T-119.
- A deadline that has passed delays the next request by 1 second, as after a first refusal.
- A deadline that is not finite now ends all later collections with `wait_limit`. Before, this held for about a second, and a collection that began later slept an hour and then sent its request.
- No request is sent before the stored deadline, so a new deadline cannot replace one that is still ahead, unless the system clock is set back during a request.
- Whole run with 100 pull requests (200 collections) and a lasting refusal, before and after, with the default limits and no jitter. The first three send 800 requests both times:
  - secondary limit known by its text: 23.3 and 26.7 hours
  - `Retry-After: 600`: 100 and 133 hours
  - `503` or connection failure without headers: 0.39 hours, unchanged
  - `Retry-After: 7200`: one request, no wait, unchanged
- T-135 covers a run that goes on although GitHub keeps refusing.
- 2026-12-27T20:51:59Z: verification pass
