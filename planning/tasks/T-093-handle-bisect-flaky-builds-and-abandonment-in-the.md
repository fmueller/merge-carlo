---
id: T-093-handle-bisect-flaky-builds-and-abandonment-in-the
title: Handle bisect, flaky builds and abandonment in the merge queue
status: todo
priority: medium
spec_ref: specs/v0.2.0.md#merge-queue
dependencies:
    - T-075-simulate-a-merge-queue-between-approval-and-merge
updated_at: "2026-12-23T20:29:44Z"
---

# T-093-handle-bisect-flaky-builds-and-abandonment-in-the Handle bisect, flaky builds and abandonment in the merge queue

## Description

Complete the merge queue from T-075 with `bisect`, bounded retries of flaky builds and abandonment of queued or building entries.

## Acceptance

- `bisect` rebuilds the halves one after the other in the failed group's own build slot, merges a half as soon as it passes and every earlier entry has merged or left the queue, and confirms each failing member with its own build. The first half takes the larger share and is fully resolved before the second half starts, and each rebuild costs time and counts as a build.
- A flaky build retries up to its limit. When the limit is reached, members return to the queue tail without a new revision, recorded as `retry_exhausted`.
- Member failure takes precedence when a flake fires in the same build. Flake draws have a documented key.
- An abandonment deadline at or before a candidate merge wins, removes the entry, and makes the rest of a building group rebuild without it. An entry superseded while building is handled the same way. During `bisect`, only the half being built restarts; a member of the other half is removed without interrupting it.

## Verification Notes

- A, B, C and D build together from 0 in 600 seconds and D fails: A and B merge at 1,200, C merges at 2,400, D is ejected at 3,000, and five builds are counted.
- With the same group and B and D failing: A merges at 1,800, B is ejected at 2,400, C merges at 3,600, D is ejected at 4,200, and seven builds are counted.
- With only D failing and A abandoned at 900: B merges at 1,500, C merges at 2,700 and D is ejected at 3,300.
- Fixtures cover a retry that succeeds, an exhausted retry and an abandonment during a build.

## Main code

The queue module from T-075 and `src/merge_carlo/simulation/engine.py`.

## Implementation Notes

- T-075 added `simulation/merge_queue.py`; `docs/limitations.md#merge-queue` holds its rules and the order of simultaneous
  events. Queue attempts count from one for each revision, so members that return as `retry_exhausted` get attempt 2.
- `settle_merge_queue` in the engine treats every outcome except `merged` as a return to the author. `retry_exhausted`
  and `abandoned` need their own branches.
- `test_queue_invariants` expects a merge from the last build of its group. `bisect` halves break that assumption.
