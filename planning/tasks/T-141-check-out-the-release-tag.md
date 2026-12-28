---
id: T-141-check-out-the-release-tag
title: Check out the release tag, not a branch of the same name
status: completed
priority: medium
spec_ref: specs/v0.2.0.md#goals
dependencies: []
updated_at: "2026-12-28T03:17:33Z"
---

# T-141-check-out-the-release-tag Check out the release tag, not a branch of the same name

## Description

`release.yml` passes the bare tag name as `ref` to `actions/checkout`. For a bare name, the pinned version of the action looks for a branch `origin/<name>` first and for a tag only after that. If a branch has the same name as the release tag, the workflow builds the branch. The step "Verify release identity and evidence notes" does not notice this: it checks `refs/tags/<tag>` and never compares it with `HEAD`.

Unreviewed code could then be offered for publishing under a valid tag, and a PyPI upload is permanent. Creating such a branch needs push access, and the `pypi` environment still asks for approval. `test-index.yml` is not affected: it passes `refs/tags/<tag>` and compares `HEAD` with the tag.

To reproduce, run the Python script of the step as `tests/unit/release_test.py` does, in a repository whose `HEAD` is one commit after the tag. It ends with exit code 0.

## Acceptance

- `release.yml` checks out the tag also if a branch has the same name.
- The gate of `release.yml` stops if `HEAD` is not the commit of the tag, with a message that says so.
- The other checks, permissions, environments, triggers and action pins do not change.

## Verification Notes

- Run the gate with `HEAD` on the tag and with `HEAD` on a later commit.
- Do not create a tag or release, and do not dispatch a publishing workflow.

## Implementation Notes

- Found by the security review of T-139 on 2026-12-28. The weakness is older than T-139. Until this is settled, make sure that no branch is named like the release tag before publishing.
- `release.yml` now uses the same reference and the same check as `test-index.yml`. One test covers both workflows.
- Checked with the script of the step only: with `HEAD` one commit after the tag it passed before and stops now, and with
  `HEAD` on the tag it passes. The real publishing workflow was not run.
- 2026-12-28T03:17:33Z: verification pass
