---
id: T-154-refuse-every-damaged-dataset-without-a-traceback
title: Refuse every damaged dataset without a traceback
status: completed
priority: low
spec_ref: specs/v0.2.0.md#goals
dependencies: []
updated_at: "2026-12-28T16:56:51Z"
---

# T-154-refuse-every-damaged-dataset-without-a-traceback Refuse every damaged dataset without a traceback

## Description

Some damaged or crafted datasets end a command in a traceback or in a message that does not mention the dataset:

- A byte that is not UTF-8 in the stored database schema raises `UnicodeDecodeError`. `inspect` ends in a traceback, and `collect --resume` says only that a value in the input or the stored dataset cannot be used.
- A `schema_migrations` table whose version is text raises `TypeError` in `collect --resume`.
- An extremely deeply nested stored record raises `RecursionError` in `collect --resume --ci-checks`.

Two neighboring refusals have the same fault:

- On Python 3.12, `collect` ends in a traceback if `--out` or `--workspace` is a symlink that points to itself. Python 3.13 refuses it with a message.
- `inspect` answers a missing dataset and a damaged one with the same sentence, "cannot read projected dataset".

The commands behaved like this before T-148 too.

## Acceptance

- `inspect` and `collect --resume` refuse each of these files with exit code 2 and a message that says that the dataset is damaged or cannot be read. `calibrate` and `prepare-validation` refuse them too, with the exit codes that are documented for them.
- `collect` refuses a symlink loop in `--out` or `--workspace` without a traceback on every supported Python version.
- `inspect` says whether the dataset is missing or cannot be read as a dataset.
- No message contains content of the dataset, and the file stays unchanged.

## Verification Notes

- Change single bytes of a synthetic dataset, and run each command on every variant.
- Run `collect` with a symlink loop on Python 3.12.

## Main code

`read_dataset` in `src/merge_carlo/inspection.py`, and `refuse_other_versions`, `export_extraction` and `ProjectedStore.__init__` in `src/merge_carlo/store.py`.

## Implementation Notes

- Found by the independent review of T-148 on 2026-12-28: 2 of 634 damaged variants of one dataset ended `inspect` in a traceback.
- The outer loop reproduced the symlink loop on Python 3.12 and added it and the missing dataset on 2026-12-28.
- `reading_dataset` in `store.py` turns the errors that a file can cause into one refusal. It lets `TypeError` and `KeyError` pass, because those would rather be a mistake in the program.
- A single changed byte in stored text was the common cause of the tracebacks: 873 of 5,996 variants of one dataset ended `inspect` in a `UnicodeDecodeError`, and `calibrate` and `prepare-validation` printed the raw text of that error.
- `collect --resume` calls `read_dataset` after it opened the store, which undoes an unfinished write, and before the first request. Before, 31 of the 5,996 variants were saved and refused afterwards.
- `read_dataset` runs SQLite's `integrity_check`. Without it, damage to an index or page header hides records, and `inspect` could report 0 extractions, which the documentation gives as a reason to delete the file.
- Not covered: a value that was changed into another valid value, and byte 18 of the file header, which makes SQLite treat the file as read-only. SQLite itself reports a disk sector that cannot be read (`EIO`) as damage. T-156 covers the live workflow script.
- 2026-12-28T16:56:51Z: verification pass
