---
id: T-119-retry-responses-that-break-off
title: Retry a response that breaks off
status: completed
priority: low
spec_ref: specs/v0.2.0.md#end-to-end-holdout-validation-preparation
dependencies:
    - T-109-say-what-an-incomplete-collection-is-missing
updated_at: "2026-12-27T13:38:15Z"
---

# T-119-retry-responses-that-break-off Retry a response that breaks off

## Description

The transport retries a connection that fails before GitHub answers, but not one that breaks while the body arrives. That error is caught outside the retry loop and stored as `invalid_response` after one request. One lost connection then makes a whole pull request, or the pull-request list, incomplete, and `collect` must read everything again. `docs/github-transport.md`, "Bounds and retries", says that connection-level transport failures are retried. The check of T-109 found this.

## Acceptance

- A connection that breaks or times out while the body arrives is retried within the same budgets as one that fails earlier. If it keeps failing, the reason is `network_error`.
- A complete response that is not valid JSON keeps the reason `invalid_response` and is not retried.
- No record of a page that broke off is stored, and `requested_at` is the time of the request that succeeded.
- `docs/github-transport.md` and the table in `docs/cohort-collection.md`, "When a collection is incomplete", match the behavior.

## Verification Notes

- Use a synthetic stream that sends one byte and then raises `httpx.ReadError`, and complete the second request. At T-109 there is one request and the result is `unavailable` with `invalid_response`. The same error raised before the answer gives two requests and a complete result.

## Main code

`GitHubTransport._collect` in `src/merge_carlo/github.py`.

## Implementation Notes

- httpx raises `ReadError` for a reset, `ReadTimeout` for a timeout, and `RemoteProtocolError` for a body that is shorter than announced or badly chunked. All are `httpx.TransportError`, which is retried. `DecodingError` is not one and keeps `invalid_response`.
- If an answer announces no length and ends early, the connection reports no error, so it is not retried. A `200` then gives `invalid_response`, and a `403` without rate-limit evidence gives `permission`.
- A broken `403` without rate-limit headers waits 60 seconds or more, because the lost part could have named a secondary limit. A broken GraphQL `200` without such headers waits about 1, 2 and 4 seconds, as other broken answers do, although GraphQL can report a limit in the body of a `200`.
- An error from the transport's own final close no longer changes the outcome. httpx also closes a fully read `200` or `403` itself. A `CloseError` there is retried like a broken connection.
- The advice for `invalid_response` in `completeness.py` is unchanged, so it stays true for datasets of earlier versions.
- T-131 covers a rate limit that arrives with the last allowed attempt.
- 2026-12-27T13:38:15Z: verification pass
