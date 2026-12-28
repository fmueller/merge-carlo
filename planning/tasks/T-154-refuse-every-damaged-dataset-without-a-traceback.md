---
id: T-154-refuse-every-damaged-dataset-without-a-traceback
title: Refuse every damaged dataset without a traceback
status: todo
priority: low
spec_ref: specs/v0.2.0.md#goals
dependencies: []
updated_at: "2026-12-28T10:42:43Z"
---

# T-154-refuse-every-damaged-dataset-without-a-traceback Refuse every damaged dataset without a traceback

## Description

Some damaged or crafted datasets end a command in a traceback or in a message that does not mention the dataset:

- A byte that is not UTF-8 in the stored database schema raises `UnicodeDecodeError`. `inspect` ends in a traceback, and `collect --resume` says only that a value in the input or the stored dataset cannot be used.
- A `schema_migrations` table whose version is text raises `TypeError` in `collect --resume`.
- An extremely deeply nested stored record raises `RecursionError` in `collect --resume --ci-checks`.

The commands behaved like this before T-148 too.

## Acceptance

- `inspect` and `collect --resume` refuse each of these files with exit code 2 and a message that says that the dataset is damaged or cannot be read. `calibrate` and `prepare-validation` refuse them too, with the exit codes that are documented for them.
- No message contains content of the dataset, and the file stays unchanged.

## Verification Notes

- Change single bytes of a synthetic dataset, and run each command on every variant.

## Main code

`read_dataset` in `src/merge_carlo/inspection.py`, and `refuse_other_versions`, `export_extraction` and `ProjectedStore.__init__` in `src/merge_carlo/store.py`.

## Implementation Notes

- Found by the independent review of T-148 on 2026-12-28: 2 of 634 damaged variants of one dataset ended `inspect` in a traceback.
