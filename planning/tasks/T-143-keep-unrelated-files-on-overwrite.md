---
id: T-143-keep-unrelated-files-on-overwrite
title: Keep unrelated files when simulate overwrites
status: completed
priority: high
spec_ref: specs/v0.2.0.md#goals
dependencies: []
updated_at: "2026-12-28T05:39:39Z"
---

# T-143-keep-unrelated-files-on-overwrite Keep unrelated files when simulate overwrites

## Description

`simulate --overwrite` replaces any nonempty directory, also one that holds no experiment bundle. The old directory is deleted with everything in it, including subdirectories, and the command exits 0. One wrong `--out` therefore deletes unrelated files. The refusal without the option even suggests it: "nonempty output directory; explicitly request overwrite".

The help says "Replace an existing experiment bundle explicitly". `calibrate --overwrite` already refuses a directory that holds something other than its bundle. `write_experiment` in the Python API has the same fault. It is also in 0.1.1.

To reproduce, put a file into `notes/` and run `simulate` with `--out notes --overwrite`.

## Acceptance

- `simulate --overwrite` and `write_experiment(overwrite=True)` refuse a directory that is not an experiment bundle, before anything is simulated. They exit 2 or raise, name the problem, and change nothing.
- An existing bundle can still be replaced: one from this version, one from 0.1.1, and one whose report was rendered again with a validation.
- Files that a user added to a bundle are not deleted without a message.
- The help text, the messages and "Publication" in `docs/artifacts.md` match the behavior. The changelog says what changes for users of 0.1.1.

## Verification Notes

- Try a foreign directory with files and subdirectories, a bundle with an added file, a bundle with a missing file, a symbolic link inside, and an empty directory. Compare the directory before and after.

## Main code

`write_experiment` and `publish_directory` in `src/merge_carlo/artifacts.py`; `write_calibration` in `src/merge_carlo/calibration.py` has the pattern.

## Implementation Notes

- Found by round 1 of the synthetic end-to-end QA of v0.2.0 on 2026-12-28, at commit `ab8fc9f`, and reproduced by the outer loop.
- 2026-12-28T05:39:39Z: verification pass
