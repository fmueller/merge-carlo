---
id: T-075-simulate-a-merge-queue-between-approval-and-merge
title: Simulate a merge queue between approval and merge
status: todo
priority: medium
spec_ref: specs/v0.2.0.md#merge-queue
dependencies: []
updated_at: "2026-12-23T19:07:53Z"
---

# T-075-simulate-a-merge-queue-between-approval-and-merge Simulate a merge queue between approval and merge

## Description

Add the optional typed queue policy to the simulator, with grouping, speculative builds, `oracle_isolation`, ejection and censoring. The queue contract must not assume that every entry is a pull request. A follow-up task adds `bisect`, flaky builds and abandonment of queued work.

## Acceptance

- Without a queue policy, v0.1.0 results are unchanged.
- Entry order, minimum-size wait, group size, concurrency and in-order merging follow the spec.
- `oracle_isolation` works, and ejection invalidates every later group built on the ejected member. `bisect`, flake settings and abandonment combined with a queue are rejected with a clear message until they are supported.
- Latent failure draws are keyed by replication, pull request, revision, queue attempt and purpose, never by group or scenario.
- Ejection for `member_failure`, `merge_conflict` and `superseded`, the engine safety limit and horizon censoring behave as specified.

## Verification Notes

- All four hand-calculated 600-second fixtures pass.
- With maximum size 3, minimum size 2, a 300-second wait and 600-second builds, entries at 0 and 100 merge at 700, and a lone entry at 0 merges at 900.
- Property tests cover conservation, passed-group merges, group order, no merge from an ejected attempt and shared failure draws.

## Main code

`src/merge_carlo/simulation/engine.py`, `domain.py`, plus a new queue module. Exposed through the Python simulation API; T-076 adds scenario files and reports. Record the chosen order for simultaneous queue events in `docs/limitations.md`.

## Settled readings

- A group builds on trunk plus every earlier unmerged group, including one that passed and is waiting. The spec says "still building", which would leave the two groups untested together.
- The minimum-size wait starts when the oldest waiting entry was enqueued.
- The existing coordination delay applies before enqueue.
- Conflict draws happen at group start and use the same key parts as member failure.
- Work that completes exactly at the horizon is censored, as in v0.1.0.
- The simulator creates revisions only from AUTHOR_RESPONSE, so test `superseded` at the queue level.
- Also test a failure that lands while a later group is mid-build, and a group of three whose middle member fails. The spec's own fixtures miss both.

## Implementation Notes
