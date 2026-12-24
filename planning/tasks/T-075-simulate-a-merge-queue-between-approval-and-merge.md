---
id: T-075-simulate-a-merge-queue-between-approval-and-merge
title: Simulate a merge queue between approval and merge
status: completed
priority: medium
spec_ref: specs/v0.2.0.md#merge-queue
dependencies: []
updated_at: "2026-12-24T17:18:19Z"
---

# T-075-simulate-a-merge-queue-between-approval-and-merge Simulate a merge queue between approval and merge

## Description

Add the optional typed queue policy to the simulator, with grouping, speculative builds, `oracle_isolation`, ejection and censoring. The queue contract must not assume that every entry is a pull request. A follow-up task adds `bisect`, flaky builds and abandonment of queued work.

## Acceptance

- Without a queue policy, v0.1.0 results are unchanged.
- Entry order, minimum-size wait, group size, concurrency and in-order merging follow the spec.
- `oracle_isolation` works, and ejection invalidates every later group built on the ejected member. `bisect`, flake settings, abandonment and replacing an entry that is already building are rejected with a clear message until they are supported.
- Latent failure draws are keyed by replication, pull request, revision, queue attempt and purpose, never by group or scenario.
- Ejection for `member_failure` and `merge_conflict`, and for `superseded` while an entry is waiting, the engine safety limit and horizon censoring behave as specified.

## Verification Notes

- All four hand-calculated 600-second fixtures pass.
- With maximum size 3, minimum size 2, a 300-second wait and 600-second builds, entries at 0 and 100 merge at 700, and a lone entry at 0 merges at 900.
- Property tests cover conservation, passed-group merges, group order, no merge from an ejected attempt and shared failure draws.

## Main code

`src/merge_carlo/simulation/engine.py`, `domain.py`, plus a new queue module. Exposed through the Python simulation API; T-076 adds scenario files and reports. Record the chosen order for simultaneous queue events in `docs/limitations.md`.

## Settled readings

- A group builds on trunk plus every earlier unmerged group, including one that passed and is waiting.
- The minimum-size wait starts when the oldest waiting entry was enqueued.
- The existing coordination delay applies before enqueue.
- All failing members of a group are ejected together. The survivors rebuild at once as one group, without a new minimum-size wait, and keep their queue attempt and draws. With A, B and C building from 0 and B failing, B is ejected at 600 and A and C merge at 1,200.
- Conflict draws happen at group start and use the same key parts as member failure.
- Work that completes exactly at the horizon is censored, as in v0.1.0.
- The simulator creates revisions only from AUTHOR_RESPONSE, so test `superseded` at the queue level.
- Also test a failure that lands while a later group is mid-build, and a group of three whose middle member fails. The spec's own fixtures miss both.

## Implementation Notes

- `run_fifo(..., merge_queue=MergeQueuePolicy(...))` drives the queue. `FIFOResult.merge_queue` lists its visits and
  builds, and `docs/limitations.md#merge-queue` holds the rules and the order of simultaneous events. Rules for entries
  live in `simulation/merge_queue.py`, which does not know what an item is.
- Readings the spec leaves open:
  - Queue attempts count from one for each revision. `max_queue_attempts` and `max_builds` count per pull request across
    all revisions, and `max_builds` includes rebuilds that another entry caused.
  - An entry whose conflict draw fires leaves when its group starts. The rest of the group builds at once, without
    another entry in its place and without a new minimum-size wait.
  - Every build draws its duration, keyed by the group's first entry and how many builds that entry has headed. This
    matters only when `build_seconds` has more than one value.
  - A group that passed holds no build slot while it waits. When it must build again, it goes before new groups.
  - A pull request approved at the moment a group starts can join it.
  - A build that would end at the moment an earlier group loses a member is invalidated.
  - The Python policy records its values as assumed in its docstring, like the other Python parameters. T-076 must add a
    basis for each parameter in the scenario file.
- Avoided review effort is now counted at each bypass, because an ejected pull request can bypass review twice. Without a
  queue the value is the same.
- Hand-calculated fixtures are in `tests/unit/simulation/merge_queue_test.py`.
- Differential mutation scores: `merge_queue` 287/298, `engine` 807/843, `domain` 326/412. Three endless `engine` mutants
  were stopped by hand after six CPU minutes and count as timeouts. For `artifacts`, all 15 mutants of the changed
  expression were killed; the rest of the module was not finished (362 of 468 killed so far, 749 not run).
- T-107 holds an older rounding error in review service that the review found.
- 2026-12-24T17:18:19Z: verification pass
