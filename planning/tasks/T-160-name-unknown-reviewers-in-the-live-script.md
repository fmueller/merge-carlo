---
id: T-160-name-unknown-reviewers-in-the-live-script
title: Name unknown reviewers in the live script
status: todo
priority: low
spec_ref: specs/v0.2.0.md#calibration-command
dependencies: []
updated_at: "2026-12-29T10:27:16Z"
---

# T-160-name-unknown-reviewers-in-the-live-script Name unknown reviewers in the live script

## Description

`scripts/run_live_workflow.py --human-reviewer LOGIN` exits 0 without a warning if somebody passes a GitHub login instead of a pseudonym. The entry matches no reviewer, so it has no effect on the model, and the raw login is saved in `inputs/human-reviewers.json`. The documentation asks for pseudonyms and says that no login is stored in the dataset.

`calibrate` and `prepare-validation` tell the user since T-114 when a declared reviewer submitted no review in the dataset. The script does not.

## Acceptance

- The script says for each repository how many declared reviewers submitted no review in its dataset, with the message of `calibrate`.
- An entry of `--human-reviewer` or `--human-reviewers` that cannot be a pseudonym of this workspace, such as a login, is never saved or printed. Either the script refuses it before any request, or it leaves it out and says so.
- A pseudonym that reviewed in one repository and not in another stays valid.
- `docs/live-workflow.md` says so.

## Verification Notes

- Use the mocked GitHub of `tests/unit/live_workflow_test.py` with a login, a pseudonym that never reviewed and one that did. Search every file of the output for the login.

## Main code

`_load_reviewers` and `_run_repository` in `scripts/run_live_workflow.py`, and `describe_missing_reviewers` in `src/merge_carlo/completeness.py`.

## Implementation Notes

- Found by round 2 of the synthetic end-to-end QA of v0.2.0 on 2026-12-29, at commit `2f5ec19`, as an open question. The outer loop reproduced it and decided to fix it.
- A pseudonym is the hexadecimal HMAC-SHA256 that `WorkspaceKey.actor` returns.
