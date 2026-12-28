---
id: T-147-accept-only-plain-numbers-for-bypass
title: Accept only plain numbers for bypass fractions
status: todo
priority: low
spec_ref: specs/v0.2.0.md#integration-gates
dependencies: []
updated_at: "2026-12-28T04:50:02Z"
---

# T-147-accept-only-plain-numbers-for-bypass Accept only plain numbers for bypass fractions

## Description

`bypass` in a scenario file reads `eligible_fraction: yes` as 1, so every eligible review is skipped, and accepts quoted numbers such as `"0.5"`. The exported schema rejects both, and other fractions in the file, such as `fraction` under `demand`, do too. 0.1.1 accepts the same values.

## Acceptance

- `yes`, `true` and quoted numbers for `eligible_fraction` and `audit_fraction` are refused with exit code 2 and a message that names the field.
- Whole and decimal numbers from 0 to 1, and an unset or null `eligible_fraction`, still work with the same results.
- No other number in the scenario, assumption or quality-signal file accepts a value that its exported schema rejects.
- "When a file version changes" in `docs/configuration.md` is followed, and the changelog tells users what to write.

## Verification Notes

- Compare the loader with the exported schema for each numeric field, with `true`, a quoted number and a valid number.

## Main code

`ReviewBypassConfig` in `src/merge_carlo/configuration.py`.

## Implementation Notes

- Found by round 1 of the synthetic end-to-end QA of v0.2.0 on 2026-12-28, at commit `ab8fc9f`, and reproduced by the outer loop.
