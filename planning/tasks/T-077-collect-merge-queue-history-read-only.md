---
id: T-077-collect-merge-queue-history-read-only
title: Collect merge queue history read-only
status: completed
priority: low
spec_ref: specs/v0.2.0.md#merge-queue
dependencies:
    - T-020-ci-enrichment
updated_at: "2026-12-26T16:02:18Z"
---

# T-077-collect-merge-queue-history-read-only Collect merge queue history read-only

## Description

Record queue entry and removal events where the source exposes them, plus group verification durations from checks on merge-group commits.

## Acceptance

- Any GraphQL request is a read-only query to the approved origin with redaction, bounded sizes and collection status. No mutation, enqueue or dequeue is possible.
- A repository without collected history records `unavailable`, not "no queue".
- A removal reason maps to an ejection reason only when the source states it, otherwise `unknown`.
- Merge-group checks stay separate from pull-request head checks. Enqueue-to-merge delay is never used as verification time.
- A queue configuration is stored as a snapshot with its retrieval time.
- Collection is requested by an explicit `collect` option and follows the exit-code rule T-020 sets for optional data.

## Verification Notes

- Use saved synthetic HTTP fixtures, including permission-denied and unknown-reason responses.

## Main code

`src/merge_carlo/github.py`, `cohort.py`, `store.py`, `inspection.py`. Ejection reasons use the five names listed in the spec; ingestion must not import the simulator. Datasets written by earlier versions must still open. Comparing held-out replay with observed queue latency is optional in the spec and out of scope here.

## Settled readings

- Opening an older dataset must not change its content hash, or its existing coverage records stop matching.
- Check first which queue events the source really provides; this was not verified during planning. If they need GraphQL, allow queries only. Split merge-group checks into their own task if the change becomes too large.
- Turning observed group durations into a simulation assumption is not part of this task; state that it is unsupported.

## Implementation Notes

- 2026-12-26T16:02:18Z: verification pass
