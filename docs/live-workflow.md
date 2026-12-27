# Local authorized-repository workflow

Use [`scripts/run_live_workflow.py`](../scripts/run_live_workflow.py) on a
machine where a read-only `GITHUB_TOKEN` is available. The script runs the
existing collect, inspect, Python feature/calibration, and persisted simulate
interfaces for up to five repositories. It never accepts a token as a command
argument and never writes the token to an artifact.

```bash
export GITHUB_TOKEN='token kept in the shell environment'
uv run python scripts/run_live_workflow.py \
  --repo markupsafe/markupsafe \
  --repo helm/helm \
  --repo fastapi/fastapi \
  --repo pandas-dev/pandas \
  --repo github/codeql \
  --out out/live
```

With no `--repo`, those five repositories are the defaults. The default window
is `[2026-04-01T00:00:00Z, 2026-09-01T00:00:00Z)` and the training cutoff is
the interval midpoint. Override dates, limits, timezone, and the scenario YAML
with the script's `--help` options. The default active-effort input is a
lognormal assumption with median 900 seconds and log-space sigma 0.4 for every
declared work-origin cohort; it is an operator assumption, not an estimate from
elapsed review delay. Pass `--assumptions path.json` to replace it.

The collection usually happens after the cutoff. Calibration then uses
[history rebuilt at the cutoff](feature-builder.md#datasets-collected-after-the-cutoff),
as the Python API does. `inputs/calibration-coverage.json` describes the whole
collection, while `model/calibration.json` counts only the rebuilt view. Under the
default `strict` readiness policy, a pull request is usable only if a
`ready_for_review` event is dated before the cutoff. If the rebuilt history holds
no usable pull request, the repository stops at the calibration stage and gets no
model; declare `created_at_proxy` with `--attribution-config` to use creation
times instead. A repository whose pull requests were all created at or after the
cutoff stops at the same stage.

Work origin and human-review status are not inferred from GitHub account type.
Pass a JSON array of pseudonymous reviewer IDs with `--human-reviewers`, or
repeat `--human-reviewer`. If none are supplied, the run still produces a
valid but exploratory model with zero declared human decisions. Each repository
also gets `inputs/reviewer-candidates.json`; select IDs from that file and use a
fresh output directory for a rerun with an explicit reviewer roster. The
default private key is `~/.local/share/merge-carlo/workspace/actor.key` (or the
path supplied to `--workspace`); keep it private because it stabilizes actor
pseudonyms across extractions.

Each repository directory contains:

- `dataset/dataset.sqlite`: the projected, allowlisted dataset;
- `inspection/report.md` and `inspection/inspection.json`: coverage evidence;
- `inputs/calibration-coverage.json`, the resolved assumptions, and the
  selected pseudonymous `human-reviewers.json` roster;
- `model/model.json`, `calibration.json`, and `model-card.md` after calibration;
- `experiment/report.md` and the saved simulation artifacts; and
- `inputs/reviewer-candidates.json` for explicit roster preparation.

`summary.md` and `summary.json` link these artifacts. Partial or unavailable
pull-request, review, or lifecycle collections stop that repository before
feature construction and calibration; no successful report is fabricated. The error in both files
says if GitHub rejected the token, denied [access](cohort-collection.md#access) or did not return the
data. The script does not request CI checks, merge queue history or delivery history.
`inspection/report.md` then names what is missing and [what you can
do](cohort-collection.md#when-a-collection-is-incomplete). Where that is a new attempt,
repeat the script with [`--resume`](#what---resume-replaces). The script prints how many
[dismissed reviews](feature-builder.md#dismissed-reviews) have an unknown original state or
review ID, if any do. A simulation report is not held-out validation. To validate, pass a repository's
dataset to [`merge-carlo prepare-validation`](validation.md#prepare-evidence-from-a-collected-dataset),
then run `merge-carlo validate --strict`. The runner's `experiment/` uses a
different model, so a combined report needs a simulation of the prepared model.
Neither step establishes intervention validity.

## What `--resume` replaces

`--resume` collects every repository you name again, into the dataset it already has. Use
the same `--repo`, `--start`, `--end`, `--out` and `--workspace` as before, and repeat your
other options. It works after an incomplete collection, after a run that stopped later, and
after a finished run.

Nothing changes while the script fetches the data of a repository. Just before it stores the
new dataset, the script:

- moves `model/` and `experiment/`, with everything in them, to `replaced-1/`, or to
  `replaced-2/` and so on if that name is taken;
- deletes `summary.json`, `summary.md`, the two files in `inspection/`, and
  `calibration-coverage.json` and `reviewer-candidates.json` in `inputs/`.

It then writes all of them again from the new dataset, as far as the run gets. The reviewer
roster and the assumptions in `inputs/` are overwritten with the values of the new run, so
keep your own versions under other names. The script never deletes a `replaced-` directory.
Its model and experiment belong to the earlier dataset; delete it when you no longer need
it.

**The earlier dataset is not kept.** An incomplete dataset replaces it too, for example when
a limit is reached or the connection breaks after the first answer. Copy `dataset/` first if
you may need it again.

If the run stops after the dataset changed, a missing `model/` or `experiment/` means that
there is no such result for the new dataset. If you interrupt it then, there is no summary
until the next run ends.

If GitHub does not return the repository at all, or you interrupt the script while it
fetches, the earlier dataset, model and experiment stay. In the first case, the summary says
that the dataset was not replaced if there is an earlier model or experiment. In the rare
case that the new dataset cannot be stored, the earlier one stays, and its model and
experiment are in the `replaced-` directory that the script printed.

Before it collects, the script stops for a repository if `inspection/` holds other files
than its own two, or if a path it would replace is a symbolic link. Move these elsewhere and
repeat. Your other repositories continue, unless the link is `summary.json` or `summary.md`,
which they share. If GitHub did not return the repository at all in its first run, it cannot
be resumed; start it again with a new `--out`.

## Authorization

The runner is intended for authorized local release testing. Do not publish the
dataset, private workspace, reviewer roster, or repository-specific model
artifacts without the repository owner's authorization.
