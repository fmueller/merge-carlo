# Local authorized-repository workflow

Use [`scripts/run_live_workflow.py`](../scripts/run_live_workflow.py) on a
machine where a read-only `GITHUB_TOKEN` is available. The script runs the
same steps as `collect`, `inspect`, `calibrate` and `simulate` for up to five
repositories. It never accepts a token as a command
argument and never writes the token to an artifact.

```bash
export GITHUB_TOKEN='YOUR_TOKEN'
uv run python scripts/run_live_workflow.py \
  --repo markupsafe/markupsafe \
  --repo helm/helm \
  --repo fastapi/fastapi \
  --repo pandas-dev/pandas \
  --repo github/codeql \
  --out out/live
```

If `GITHUB_TOKEN` is not set or [holds a character that is not
allowed](cohort-collection.md#access), the script says so, exits 2 and creates nothing.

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
private key is `actor.key` in the directory `~/.local/share/merge-carlo/workspace`, or in the
one you pass as `--workspace`; keep it private because it stabilizes actor
pseudonyms across extractions.

**Pass pseudonyms, not GitHub logins or account IDs.** A pseudonym has 64 lowercase hexadecimal
characters. If an entry has another form, the script exits with code 2 before it sends a request or
creates anything. The error does not repeat the entry. If you know whom you want to declare, [make the
pseudonym from the account ID](calibration.md#human-reviewers) with the key directory of your runs. The
first run creates the key, so do one run without a roster first.

For each repository, the script prints how many declared reviewers submitted no review in its dataset, if
there are any:

```text
markupsafe/markupsafe: Declared human reviewers who submitted no review in this dataset: 1 of 2. Their entries do not change the estimates. The usual cause is a wrong account ID or another workspace's key. Reviews by the person you meant are then left out. A reviewer who has not reviewed yet is fine.
```

This is [the message of `calibrate`](calibration.md#human-reviewers), and it does not change the exit code.
One roster covers all repositories, so a reviewer may be missing from one and count in another. The script
does not print it for a repository whose pull requests, reviews or lifecycle events are incomplete,
because the missing reviews may be the ones that were not collected.

The script checks the files for `--assumptions` and `--human-reviewers` before it sends a request or
creates anything, with [the same rules as `calibrate`](calibration.md#prepare-the-input-files). If it
cannot use one, it exits with code 2. **An assumptions file from version 0.1.1 may need a change:** if
it sets a key twice in one object, such as `human`, delete one. Version 0.1.1 used only the last value,
without a message. If that was not the value you meant, repeat the run.

The dates that follow from your options must stay within the years 1 to 9999, in UTC and in `--timezone`.
If they are sure to leave them, the script exits with code 2 and names the options to change, before it
sends a request or creates anything. Without `--scenarios`, `--horizon-days` can be at most 1825: the
default simulation warms up for as long, and both together can last 3650 days. With `--scenarios`, a
longer horizon can fail because of the dates of the pull requests. The script then blocks that repository
in the calibration stage, says why in the summary, and goes on with the next one. It does the
same if a model would exceed the [size limits](calibration.md#size-limits-of-a-model) of `simulate`.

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
says if GitHub rejected the token, denied [access](cohort-collection.md#access), did not return the
data, or if the collection stopped early because of a rate limit. If GitHub asks for a wait of more than an
hour in the middle of a repository, only `inspection/report.md` names it, as `wait_limit`. The script does not
request CI checks, merge queue history or delivery history.
`inspection/report.md` then names what is missing and [what you can
do](cohort-collection.md#when-a-collection-is-incomplete). Where that is a new attempt,
repeat the script with [`--resume`](#what---resume-replaces). The script prints how many
[dismissed reviews](feature-builder.md#dismissed-reviews) have an unknown original state or
review ID, if any do. A simulation report is not held-out validation. To validate, pass a repository's
dataset to [`merge-carlo prepare-validation`](validation.md#prepare-evidence-from-a-collected-dataset),
then run `merge-carlo validate --strict`. The runner's `experiment/` uses a
different model, so a combined report needs a simulation of the prepared model.
Neither step establishes intervention validity.

If GitHub keeps refusing because of a rate limit, the collection of that repository [stops
early](cohort-collection.md#when-github-keeps-refusing). The script prints how many parts were left
out and goes on with the next repository. The limit belongs to your token, so the script first waits
until the time that GitHub named in its last answer, or a minute if it named none. Calibration and
simulation in between count toward this wait. The first request then shows if the limit has ended. If
it has not, that repository stops after this one request and its retries.

For each wait of 10 seconds or more, the script prints a line with the time in UTC when it goes on:

```text
Waiting until 14:32:10 UTC, because GitHub asked for a pause
```

**If GitHub asks for more than an hour, the script does not wait.** It sends nothing for the remaining
repositories while more than an hour is left. The summary lists each of them as blocked in the
collection stage, because GitHub asked for a wait of more than an hour. A wait without an end, such
as `Retry-After: inf`, counts as one too and lasts for the rest of the run.

### When GitHub never returned a repository

If GitHub does not return a repository in its first run, its dataset stays empty, and `--resume`
cannot continue it. This includes a repository for which nothing was sent. The summary names the cause
and says so for each such repository. Correct the cause or wait, then repeat the command:

- with a new `--out` and without `--resume`;
- with `--repo` only for these repositories, because the others would be collected a second time;
- with your other options as before. If you edited `default-scenarios.yaml`, pass it with `--scenarios`,
  because the new directory gets a new one.

The results of the other repositories stay in the first directory. To continue one of those with
`--resume`, leave out the repositories that GitHub never returned.

If you interrupted a first run, start the repositories that it had not reached in the same way. For
these, `--resume` stops with `resume requires an existing dataset`.

## What `--resume` replaces

`--resume` collects every repository you name again, into the dataset it already has. Use
the same `--repo`, `--start`, `--end`, `--out` and `--workspace` as before, and repeat your
other options. If they do not fit [the default scenario file](#the-default-scenario-file), the
script stops. `--resume` works after an incomplete collection, after a run that stopped later,
and after a finished run.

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

**`--resume` refuses a damaged dataset.** Before it sends a request for a repository, the script checks its
whole stored dataset, with [the same rules and limits as
`collect --resume`](cohort-collection.md#when-the-dataset-cannot-be-stored). If the file or a stored record is
damaged, the summary says so and lists the repository as blocked in the collection stage, and the script exits
with code 3. The dataset and earlier results stay as they are, and your other repositories continue.
merge-carlo cannot repair the dataset: restore a copy of `dataset/`, or collect this repository again with a
new `--out` and without `--resume`. Only the unfinished write of a killed run is undone first.

Before it collects, the script stops for a repository if `inspection/` holds other files
than its own two, or if a path it would replace is a symbolic link. Move these elsewhere and
repeat. Your other repositories continue, unless the link is `summary.json` or `summary.md`,
which they share. A repository that GitHub did not return at all in its first run cannot be
resumed; [start it again with a new `--out`](#when-github-never-returned-a-repository).

## The default scenario file

Without `--scenarios`, the first run writes `default-scenarios.yaml` into the output
directory. Its simulation starts one day after the cutoff, as a local time in `--timezone`,
and its horizon and warm-up are both `--horizon-days`. Later runs with `--resume` use this
file again. You can edit it: the script never overwrites or deletes it.

**The script stops with exit code 2 if the file was made for other dates.** It does so
before any request and changes nothing. It compares only these values of the file with the
options:

| Value in the file | Options |
| --- | --- |
| `observation_start` | `--cutoff`, or `--start` and `--end`, whose middle is the default cutoff; also `--timezone` |
| `timezone` of the calendars | `--timezone` |
| `horizon_days` and `warmup_days` | `--horizon-days` |

The error names what differs and, if the script finds options that match the file, which
ones to repeat. You can also move the file away, so that the script writes a new one, or
pass the file with `--scenarios`. A file that you pass must exist and is used as it is, also
if it is this one.

The spelling and order of the file do not matter, and a value you remove counts as its
default: 7 days for the horizon and the warm-up. A missing `observation_start` has no
default, so the script stops. If you add calendars for other time zones, one calendar must
keep the name of the zone in `--timezone`. If you remove all calendars, another `--timezone`
only shows in the start. If you remove `execution`, the simulation starts at midnight of the
cutoff's day and only the days are compared. Changes to scenarios, seeds, replications,
reviewers, duty windows and other values never stop a run, but the file must stay
[valid](configuration.md).

## Authorization

The runner is intended for authorized local testing. Its automated tests use synthetic GitHub
answers, and no run against live GitHub is recorded for this version. Do not publish the
dataset, private workspace, reviewer roster, or repository-specific model
artifacts without the repository owner's authorization.
