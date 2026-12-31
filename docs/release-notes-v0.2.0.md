# merge-carlo v0.2.0

merge-carlo is now a simulator for software delivery, not only for code review. It follows a change from the
moment it is ready until it reaches production: checks, review, merging and deployment. Planning and coding
are not simulated. The whole path from a collected dataset to a report now works on the command line.

## What is new

- **Calibrate from the command line.** `calibrate` turns a collected dataset into a model, and
  `prepare-validation` prepares a comparison with history that the model has not seen.
- **Test your assumptions.** `simulate --assumptions` runs several named sets on the same work and names
  each measure whose direction reverses between them.
- **Compare ways to integrate.** Scenarios can add a merge queue, group work into batches, review it before
  or after integration, and follow it through a deployment pipeline.
- **See where review time goes.** Reports list checks, waiting, active review and author response separately.
- **Collect more history if you ask for it:** CI checks, merge queue events and deployments.

## Before you upgrade

- **Check earlier results.** Version 0.1.1 gave no message in these cases:
  - A scenario has `bypass` without `eligible_fraction`: it bypassed nothing. Set the value and simulate again.
  - A file sets a key twice: only the last value counted. With two `actor_origins` lists, the origins in the
    first became `unknown`; correct the file and repeat `collect` with `--resume`.
  - `report --overwrite` wrote to one of its input files: the report replaced that file.
  - You passed a GitHub login as a reviewer to the live workflow script: it had no effect, but was saved in
    `inputs/human-reviewers.json`. Delete it from the outputs you keep.
- **`simulate --overwrite` replaces only an experiment bundle.** It refuses a directory that holds anything else.
- **Some scenario and assumption files are refused that 0.1.1 accepted**, such as a file that sets a key twice
  or gives a number in quotes. The message names the file and what to change.
- **Calibrate again** if your training cutoff was later than the collection, or if a dataset was collected
  after the cutoff.
- **Collect again** if a period you rely on ended while `collect` was running. Version 0.1.1 cannot read
  newly collected datasets.
- **`collect` exits 3 instead of 2** when the disk is full or the dataset cannot be stored.
- With `--json`, some commands print several objects, one per line.

The [changelog](https://github.com/fmueller/merge-carlo/blob/v0.2.0/CHANGELOG.md) has every change.

## Evidence and limitations

- **Live evidence for v0.2.0:** A development version collected core data of one public repository,
  `helm/helm`, with a token on 2026-12-23. Later changes to collection, and all collection of CI
  checks, merge queue history and delivery history, were tested only with synthetic GitHub answers.
- **Held-out validation for v0.2.0:** One run with that development version, against
  `helm/helm`, failed four of five gates.
- The model is not validated for any team. The demo is synthetic. Comparisons of scenarios do not establish
  productivity gains, defect or security risk, or the safety of review bypass.
- Trunk breakage, the work after a finding, rollback and runner capacity are not modeled, so no comparison
  shows the main benefit of a merge queue.
- merge-carlo now brings its own time-zone rules for systems without them, such as Windows. It was not
  tested on Windows.
- Performance measurements cover one synthetic workload, not a general runtime or scalability guarantee.

See the [implementation evidence](https://github.com/fmueller/merge-carlo/blob/v0.2.0/docs/implementation-status.md)
and [model limitations](https://github.com/fmueller/merge-carlo/blob/v0.2.0/docs/limitations.md).
