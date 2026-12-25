---
id: T-094-package-shared-work-increments-into-batches
title: Package shared work increments into batches
status: completed
priority: medium
spec_ref: specs/v0.2.0.md#work-and-integration-units
dependencies: []
updated_at: "2026-12-25T00:15:27Z"
---

# T-094-package-shared-work-increments-into-batches Package shared work increments into batches

## Description

Add latent work increments and the rules that group them into integration batches, usable through the Python simulation API.

## Acceptance

- Increments keep their identity and count under every packaging rule; none is dropped, duplicated or regenerated.
- Packaging supports one increment per batch and the bounded count, age or cadence rule, whichever applies first, in `(ready_at, increment_id)` order and without looking ahead.
- Batch-size and maximum-batch-age distributions, their maximums and the cadence are explicit inputs with provenance. No universal duration is built in.
- Each pull-request arrival is one increment. A batch holds one author's increments only, and each author has a separate open batch. Maximum batch age is an input, sampled once per batch and keyed by its first increment; actual branch lifetime is a result.
- An increment abandoned while its batch is open stops counting toward the size limit. The batch keeps its age unless it becomes empty; the next increment then starts a new batch.

## Verification Notes

- Hand-calculated fixtures check which rule closes a batch, including an increment ready exactly on a boundary and two authors whose work is ready at the same time.
- With a count limit of 2, a1 (author A) at 0, b1 (author B) at 10 and a2 (author A) at 20: a1 and a2 close together at 20 and b1 stays open.
- With a count limit of 2 and one author, a1 at 0 is abandoned at 50, a2 is ready at 100 and a3 at 200: a2 and a3 close together at 200.
- Property tests cover conservation and no dependence on later arrivals.

## Main code

A new module under `src/merge_carlo/simulation/`.

## Settled readings

- Batch age counts from its first increment, and cadence from the run start. An increment ready exactly on a boundary joins the closing batch.

## Implementation Notes

- `simulation/packaging.py` holds `WorkIncrement`, the two rules and `package_increments`, which returns `Batch` records.
  It is a Python API only, and no other module imports it. `docs/limitations.md#work-increments-and-batches` holds the
  rules, the draw keys and the order of simultaneous events.
- Readings the spec leaves open:
  - At one time, abandoned increments leave first, then ready increments join in identifier order, then age and cadence
    limits apply. An increment ready when the last member leaves therefore opens a new batch.
  - A batch closes as soon as it reaches its count. Further increments of that author at the same moment open the next.
  - When limits fall together, the recorded reason is count before age and age before cadence.
  - The run start is no cadence boundary. A batch that opens on a later boundary closes at once.
  - The size limit is drawn like the age limit: once per batch, keyed by its first increment, with its own purpose.
  - A drawn value above its maximum is capped, not rejected.
  - A batch that empties is returned as closed by `abandonment`, even if a limit is due at that moment.
  - Nothing happens at the horizon: a batch due exactly then stays open. Work that is ready at or after it is an error.
- `PackagingBasis` reuses `ProvenanceBasis` from `attribution.py` and requires a basis for every value, also for an unused
  cadence. Packaging never reads it.
- The age limit is a sum of floats. Decimal fractions of a second can miss an exact tie by one rounding step; exact
  arithmetic on the same floats would miss more of them.
- Three second-by-second models, two of them written by reviewers, agreed with the code on 40,000, 12,000 and 60,162
  random workloads. They share the readings above, so they do not confirm those choices.
- Differential mutation score: `packaging` 297/314. Of the 17 survivors, ten change only message texts, five change
  nothing observable, and two reject a horizon or a maximum age of at most one second.
- 2026-12-25T00:15:27Z: verification pass
