---
id: T-093-handle-bisect-flaky-builds-and-abandonment-in-the
title: Handle bisect, flaky builds and abandonment in the merge queue
status: completed
priority: medium
spec_ref: specs/v0.2.0.md#merge-queue
dependencies:
    - T-075-simulate-a-merge-queue-between-approval-and-merge
updated_at: "2026-12-24T20:23:14Z"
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

- `docs/limitations.md#merge-queue` holds the rules, the draw keys and the order of simultaneous events.
  `MergeQueuePolicy` takes `isolation="bisect"`, `flake_probability` and `max_build_attempts`; `run_fifo` accepts
  `abandonment` together with `merge_queue`. `MergeQueue.withdraw` replaces `supersede` and also removes entries that
  are building. Each `QueueBuild` has a `cause`.
- Readings the spec leaves open:
  - Later groups keep building while an earlier group is in `bisect`. Only an ejection or withdrawal restarts them, and
    then as whole groups, even if they were already split.
  - `max_build_attempts` counts the first build and defaults to 3. The count starts again when the members of the build
    change or an earlier group loses an entry.
  - When the attempts of a half run out, only the members of that half return, not the whole failed group. They re-enter
    at that moment, without another coordination delay.
  - When an entry is withdrawn from a group or half that has passed and waits, the other members keep their pass. The
    spec asks for a rebuild only in a group that is building.
  - A build that would end at the moment one of its members or an entry of an earlier group is abandoned has no result.
    It neither fails nor flakes.
  - The flake draw uses the key of the build's duration: the build's first entry and how many builds it has headed, with
    purpose `queue-flake`.
- A second model written from the rules, which walks through every second, agreed with the engine on 32,000 random runs.
  The old and the new engine gave identical results on 9,000 runs without the new features, with the same draws apart
  from the new flake draws.
- `test_queue_invariants` now covers the new features and sets no Hypothesis deadline. T-108 covers the other queue
  property tests.
- Differential mutation scores: `merge_queue` 416/426, `engine` 817/852, `bypass` 59/61. Two `merge_queue` survivors
  showed missing checks; the tests added for them fail with each fault. The other eight only change message texts or the
  offset of the group numbers. No `engine` survivor is in a line of this change. Seven endless `engine` mutants were
  stopped by hand after at least 150 CPU seconds and count as timeouts.
- 2026-12-24T20:23:14Z: verification pass
