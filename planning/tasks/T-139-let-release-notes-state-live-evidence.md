---
id: T-139-let-release-notes-state-live-evidence
title: Let release notes state the live evidence truthfully
status: todo
priority: medium
spec_ref: specs/v0.2.0.md#goals
dependencies: []
updated_at: "2026-12-28T02:29:32Z"
---

# T-139-let-release-notes-state-live-evidence Let release notes state the live evidence truthfully

## Description

`release.yml` publishes to PyPI only if the release notes contain the sentences "Live GitHub integration has not been run." and "No authorized dataset was". Both were true for v0.1.1. They are not true for v0.2.0: T-048 collected the public repository `helm/helm` with a token on 2026-12-23 and ran one held-out validation, which failed four of five gates. A release of v0.2.0 therefore fails the gate, or its notes make a false statement.

To reproduce, run the Python script of the step "Verify release identity and evidence notes" as `tests/unit/release_test.py` does, with notes that describe the Helm run truthfully. It ends with `release notes must state that live integration was not run`.

## Acceptance

- The gate still refuses release notes that say nothing about live evidence or about held-out validation.
- True notes for v0.2.0 pass it. They can say that core data of one public repository was collected, that its held-out validation failed, and that the other collection was tested only with synthetic answers.
- `docs/releasing.md` says what the notes must contain. The published notes and changelog sections of v0.1.0 and v0.1.1 do not change.

## Verification Notes

- Run the gate with notes without evidence, with the v0.1.1 notes and with true v0.2.0 notes.
- Do not create a tag or release, and do not dispatch a publishing workflow.

## Implementation Notes

- Found by T-092 on 2026-12-28. This must be settled before a v0.2.0 release.
