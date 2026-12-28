---
id: T-149-keep-late-files-and-links-when-report-rewrites-a
title: Keep late files and links when report rewrites a bundle
status: completed
priority: low
spec_ref: specs/v0.2.0.md#goals
dependencies: []
updated_at: "2026-12-28T12:59:31Z"
---

# T-149-keep-late-files-and-links-when-report-rewrites-a Keep late files and links when report rewrites a bundle

## Description

`report --out <bundle>/report.md --overwrite` replaces the whole bundle: it copies
the directory, writes the report and the manifest hash into the copy, swaps the two
and deletes the old directory. Files that a user added are copied, so they survive.
Two cases go wrong:

- A file that appears after the copy and before the swap is deleted without a
  message. The window is short, because no simulation runs in it.
- A symbolic link in the bundle becomes a copy of its target. A link to a large
  directory copies all of it, and a dangling link stops the command.

`rewrite_report_in_bundle` in `src/merge_carlo/artifacts.py` does this. It is also in
0.1.1. T-143 fixed the same kind of loss for `simulate`, which has a long window.

## Acceptance

- A file that appears in the bundle while `report` runs is never deleted without a
  message.
- A symbolic link in the bundle stays the same link.
- A failure leaves the old report and the old manifest in place, and the manifest
  hash matches the report after success.

## Verification Notes

- Add a file while the report is written, and compare the directory before and after.
- Try a link to a file, a link to a directory and a dangling link.

## Implementation Notes

- Found while T-143 checked which commands delete files they did not write.
- 2026-12-28T12:59:31Z: verification pass
