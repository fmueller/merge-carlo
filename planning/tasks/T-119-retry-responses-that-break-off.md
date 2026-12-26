---
id: T-119-retry-responses-that-break-off
title: Retry a response that breaks off
status: todo
priority: low
spec_ref: specs/v0.2.0.md#end-to-end-holdout-validation-preparation
dependencies:
    - T-109-say-what-an-incomplete-collection-is-missing
updated_at: "2026-12-26T03:31:21Z"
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
