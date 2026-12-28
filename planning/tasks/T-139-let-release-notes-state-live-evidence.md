---
id: T-139-let-release-notes-state-live-evidence
title: Let release notes state the live evidence truthfully
status: completed
priority: medium
spec_ref: specs/v0.2.0.md#goals
dependencies: []
updated_at: "2026-12-28T03:14:06Z"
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
- **Rule.** The notes need one line that starts with `Live evidence for <tag>:` and one that starts with `Held-out validation for <tag>:`, each with text on the same line. A `-` or `*` marker and `**` bold are allowed. Headings do not count.
- **Why labels and not sentences.** A fixed sentence becomes false when the evidence changes, as happened here. The labels state nothing themselves, so they also fit a release without evidence ("None.", "Not run."). The tag comes from the release, so the rule does not change with a new version.
- **Copied notes.** The tag in the label costs nothing and stops notes copied unchanged from any earlier version. The v0.1.1 notes do not pass, because they have no labels. Notes in the new form pass once only the version in them is changed. The gate cannot notice that.
- **Limit.** The gate cannot check that a statement is true, and "TODO" passes. `docs/releasing.md` says that a person must compare both lines with `docs/implementation-status.md`. That page now says that the Helm run used a development version and that collection changed afterwards.
- The notes of v0.1.0 and v0.1.1 would no longer pass. Both are published, and their tags contain their own workflow.
- Checked by running the script of the step in a temporary repository tagged v0.2.0. The example in `docs/releasing.md` passed. These did not: empty notes, unrelated notes, the v0.1.1 notes, only one of the two statements, empty headings, empty labels, and labels of another version. A bad tag, a prerelease, a tag that is not on main and a different package version still stop it.
- No workflow was run on GitHub, and no tag or release was created.
- No changelog entry, because only the publishing workflow and maintainer documentation change.
- **Follow-up:** T-141. `release.yml` would build a branch with the same name as the tag.
- 2026-12-28T03:14:06Z: verification pass
