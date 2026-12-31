---
id: T-168-prepare-v020
title: Prepare the 0.2.0 release
status: completed
priority: high
spec_ref: specs/v0.2.0.md#goals
dependencies:
    - T-092-align-public-documentation-with-v0-2-0
updated_at: "2026-12-31T17:46:25Z"
---

# T-168-prepare-v020 Prepare the 0.2.0 release

## Description

Prepare version 0.2.0 for publication, without publishing it: package version, README, release notes, status pages and
the release instructions. The maintainer decides when to tag and publish.

## Acceptance

- Package version, lockfile, README, release notes and the TestPyPI workflow default name 0.2.0.
- The README describes 0.2.0 and says until the release day that it is not on PyPI. Its limitations stay.
- The changelog stays undated under Unreleased. `docs/releasing.md` lists what changes on the release day.
- The built package installs in a clean environment and runs the demo.
- No tag, GitHub release or upload.

## Verification Notes

- `mise run check`; `uv build` and `twine check`; clean install of the wheel; README rendered with readme-renderer.

## Implementation Notes

- The wheel installed in a clean Python 3.13 environment reports 0.2.0. The demo with seed 42 and 200 replications ran,
  and its eight content hashes match.
- The README without its temporary note was rendered at 1,000 and 390 pixels: images load and nothing overflows. This is
  not the real PyPI page. Every `v0.2.0` link names a file and heading of this checkout; the links open once the tag exists.
- Both evidence lines of the release notes match the expression in `release.yml`.
- An independent review found nothing that blocks the release. Its findings are fixed: the calibration guide assumed a
  checkout, the notes left out cases in which 0.1.1 gave wrong results without a message, one status sentence named no
  version, and three smaller wordings. The reviewer rehearsed the changes of the release day on a copy.
- Not checked: TestPyPI and PyPI pages, publisher settings, Windows.
- 2026-12-31T17:46:25Z: verification pass
