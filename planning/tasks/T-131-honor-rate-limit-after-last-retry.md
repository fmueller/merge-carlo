---
id: T-131-honor-rate-limit-after-last-retry
title: Honor a rate limit after the last retry
status: todo
priority: low
spec_ref: specs/v0.2.0.md#end-to-end-holdout-validation-preparation
dependencies: []
updated_at: "2026-12-27T12:50:36Z"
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
