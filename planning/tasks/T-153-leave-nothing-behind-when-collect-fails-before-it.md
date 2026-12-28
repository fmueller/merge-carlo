---
id: T-153-leave-nothing-behind-when-collect-fails-before-it
title: Leave nothing behind when collect fails before it stores anything
status: completed
priority: low
spec_ref: specs/v0.2.0.md#goals
dependencies: []
updated_at: "2026-12-28T14:29:38Z"
---

# T-153-leave-nothing-behind-when-collect-fails-before-it Leave nothing behind when collect fails before it stores anything

## Description

If the disk fills before the first save of `collect`, the command leaves files that block the next attempt:

- An empty `dataset.sqlite` in `--out`. Without `--resume`, the command then says that `--out` must be empty. With `--resume`, it says that the file holds no dataset.
- A workspace directory whose `actor.key` is empty. The next attempt says "invalid private workspace".

If reading the extractions fails after a first run stopped early, a `dataset.sqlite` with tables but no extraction can stay in the same way. Version 0.1.1 leaves the same files. T-148 names the cause of the first failure and documents which files to delete by hand.

## Acceptance

- After a full disk at the creation of the dataset or of the key, the same command succeeds once there is space again, without deleting anything by hand.
- `collect` removes only what the same run created. It never removes a dataset that holds an extraction, a dataset or key that existed before, or a file that another program created meanwhile.
- The recovery steps in `docs/cohort-collection.md` match the new behavior.

## Verification Notes

- Fill a small file system before the dataset and before the key, then repeat the command with more space.
- Start two first runs with the same `--out`, one of which cannot open the dataset because the other uses it. The dataset of the other must survive.

## Main code

`collect` in `src/merge_carlo/cli.py` (`discard_empty`), `ProjectedStore.__init__` and `WorkspaceKey.create` in `src/merge_carlo/store.py`.

## Implementation Notes

- Found while implementing T-148 on 2026-12-28, with real full disks on small tmpfs mounts and a mocked GitHub.
- 2026-12-28T14:29:38Z: verification pass
