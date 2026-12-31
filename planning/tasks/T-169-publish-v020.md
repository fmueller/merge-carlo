---
id: T-169-publish-v020
title: Publish and verify 0.2.0
status: in_progress
priority: high
spec_ref: specs/v0.2.0.md#goals
dependencies:
    - T-168-prepare-v020
updated_at: "2026-12-31T19:45:04Z"
---

# T-169-publish-v020 Publish and verify 0.2.0

## Description

Publish the version that T-168 prepared, as `docs/releasing.md` describes, and check what the indexes serve. The maintainer
authorized the release on 2026-12-31 and approves both uploads in GitHub.

## Acceptance

- The tag `v0.2.0` names the commit on `main` whose checks passed.
- TestPyPI has the package before the GitHub release exists. Its files, page, installation and demo are checked.
- PyPI has the package. Its files match the workflow's, and a clean installation reports 0.2.0 and runs the demo.
- The changelog has the date of publication, and its release links open.

## Verification Notes

- Record the commit, both workflow runs, file hashes and installation results.

## Implementation Notes

- Before the tag, the maintainer had the dependency updates #58, #59 and #60 merged.
- The maintainer asked for a shorter README before the release. The first test upload (run 53028261088, on `73a0f11`) was
  cancelled before its approval, so no index received a file. The tag `v0.2.0` then moved to the commit with the new README.
- The maintainer then chose to describe merge-carlo as a simulator for software delivery, not only for review. The second test
  upload (run 53029301993, on `0882256`) was cancelled before its approval too, and the tag moves again.
