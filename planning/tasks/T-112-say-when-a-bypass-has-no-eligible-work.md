---
id: T-112-say-when-a-bypass-has-no-eligible-work
title: Say when a review bypass has no eligible work
status: todo
priority: low
spec_ref: specs/v0.2.0.md#review-policies
dependencies:
    - T-079-model-continuous-review-after-integration
updated_at: "2026-12-25T07:39:14Z"
---

# T-112-say-when-a-bypass-has-no-eligible-work Say when a review bypass has no eligible work

## Description

A scenario that sets `bypass` without `eligible_fraction` bypasses nothing. The engine then relies on each pull request's own label, and simulated arrivals have no labels. The run equals one without a bypass, and neither `simulate` nor `report` says so, so a reader can take "bypass changes nothing" as a result. This follows the bypass rule in `specs/v0.2.0.md`, "Review policies". It affects pull-request runs since v0.1.0 and batches since T-079.

## Acceptance

- A run whose bypass has no eligible work says so in the command output or the report, and names `eligible_fraction` as the missing setting.
- The message does not appear when `eligible_fraction` is set, including when a small fraction happens to select nothing in one replication, or when the workload carries its own labels.
- `docs/configuration.md` and `docs/limitations.md`, which already state the rule, describe the new message.
- Results, draws and saved values of existing scenarios do not change. The file stays valid: version 0.1.1 accepted it, and "When a file version changes" does not allow a stricter check here.

## Verification Notes

- Reproduced on `fc85ae8`, before T-079, with a pull-request run: a scenario with `bypass` and no `eligible_fraction` gave the same results as its baseline, and 0 of 28 merges were unreviewed.

## Main code

`src/merge_carlo/simulation/engine.py` (`ReviewBypass`), `configuration.py`, `reporting.py` and `docs/configuration.md`.

## Implementation Notes
