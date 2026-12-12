---
id: T-068-review-cutoff
title: Keep review completions at the cutoff censored
status: completed
priority: medium
spec_ref: specs/v0.2.0.md#review-policies
dependencies: []
updated_at: "2026-12-12T20:37:24Z"
---

# T-068-review-cutoff Keep review completions at the cutoff censored

## Description

Check the [blocking review policy](../../specs/v0.2.0.md#review-policies)
against a hand-computed saturated FIFO queue. Fractional input times can
place a completion just before the cutoff internally while its trace and
measurement timestamps land on the cutoff.

## Acceptance

- Compare service, wait, merges and unfinished work with a synthetic ledger.
- Censor events at the reported horizon without losing preceding service or
  excluding a completion that can be observed before it.
- Keep trace and measurement counts consistent and document a deterministic rerun.

## Verification Notes

- `uv run pytest -q tests/unit/simulation/metrics_test.py -k cutoff` runs the
  [two hand calculations](../../docs/limitations.md) and the adjacent-float
  check. Before the fix the 21 s trace counted two merges, while the metrics
  and reference counted one. All three cases now pass.
- The same synthetic queue entry at 1 s matched 960 combinations: 1–10 PRs,
  service of 1, 2 or 10 s, and integer cutoffs from 2 through 33 s. For PR
  index `i` starting at zero, count a merge only if `1 + (i + 1) * service`
  is strictly before cutoff. Sum `min(i * service, cutoff - 1)` for total
  wait and cap aggregate service at `cutoff - 1`.
- `mise run check` passed (821 tests). The module-wide mutation run stalled
  on scheduler mutants. The final targeted run killed all 14 selected mutants.
  Independent review confirmed the service cap and completion checks. The
  README makes no cutoff-specific claims.

## Implementation Notes

- 2026-12-12T20:37:24Z: Use the public timestamp for cutoff ties and cap service at the remaining effort for that visit. The exact horizon event still accounts for preceding work.
- 2026-12-12T20:37:24Z: verification pass
