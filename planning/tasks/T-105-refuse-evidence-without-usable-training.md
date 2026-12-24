---
id: T-105-refuse-evidence-without-usable-training
title: Refuse validation evidence without a usable training pull request
status: todo
priority: medium
spec_ref: specs/v0.2.0.md#end-to-end-holdout-validation-preparation
dependencies:
    - T-071-calibrate-a-collected-dataset-from-the-command
updated_at: "2026-12-24T14:15:28Z"
---

# T-105-refuse-evidence-without-usable-training Refuse validation evidence without a usable training pull request

## Description

`prepare-validation` can publish held-out evidence for a model fitted on no usable pull request. `calibrate` refuses the same dataset. The maintainer decided on 2026-12-24 that both commands refuse it.

## Acceptance

- When no training pull request is usable, `prepare-validation` exits 2, names the cause with the same counts as `calibrate`, and writes nothing.
- The Python API and the live workflow script refuse it too.
- One usable training pull request is still enough, and valid datasets give the same evidence as before.
- `docs/limitations.md` or the validation documentation states the rule.

## Verification Notes

- Twelve training pull requests, all closed and reopened, with valid later arrivals: today `prepare-validation` exits 0 with `usable_pull_requests: 0`. With eleven of them reopened it must keep working.

## Implementation Notes
