# Empirical model calibration

`merge_carlo.calibration.calibrate_model` combines a frozen `FeatureSet` with
explicit active-review-effort assumptions and de-identified dataset coverage.
It returns a versioned model, a calibration record, and the inputs needed to
render a deterministic model card. `write_calibration` publishes `model.json`,
`calibration.json`, and `model-card.md` together into an empty or absent
directory, or replaces an existing bundle with `overwrite=True`. The persisted
`simulate` command consumes the resulting `model.json`.

## From a collected dataset to a report

These steps start from a dataset that [`collect`](cohort-collection.md) wrote to
`data/cohort`, and run in a checkout of this repository. Replace
`/private/path/merge-carlo-key` with the private key directory of that collection.
`inspect` works without the key; finding pseudonyms, `calibrate` and
`prepare-validation` need it. Of these commands, only `collect` contacts GitHub.

**With an installed merge-carlo, no checkout is needed.** Leave out `uv run` before `merge-carlo`, and download
[`examples/scenarios.yaml`](../examples/scenarios.yaml) instead of copying it. The one command that starts
Python is [explained below](#human-reviewers).

The dates fit a collection from 2026-04-01 to 2026-09-01, as in the README. Choose a
`--cutoff` inside your own analysis interval, with at least one complete week from
Monday to Sunday between the analysis start and the cutoff. Weeks that ended after the
pull requests were collected do not count, so do not choose a cutoff after the
collection. Choose your own `--timezone`, and change the timezone of the duty calendars
in the scenario file too.

1. Inspect the dataset. The command prints the dataset content hash and writes it to
   `inspection.json` and `report.md`:

   ```bash
   uv run merge-carlo inspect --dataset data/cohort/dataset.sqlite --out out/inspection
   ```

2. Prepare the [input files](#prepare-the-input-files) in `configs/`.
3. Choose one of two paths:

| You want | Model to simulate | Report |
| --- | --- | --- |
| A scenario comparison | `models/repository/model.json` from `calibrate` | Written by `simulate`, marked as not validated |
| The same comparison with held-out validation in one report | `out/prepared/model/model.json` from `prepare-validation` | Written again by `report --validation` |

**`report --validation` accepts only results of the model that the validation used.**
It rejects results of a separately calibrated model with `validation and results
lineage do not match`, even if both models come from the same dataset and cutoff.

### Without validation

[Calibrate](#calibrate-from-the-command-line), then simulate. `simulate` already writes
`out/experiment/report.md`, so you do not need `report`:

```bash
uv run merge-carlo calibrate \
  --dataset data/cohort/dataset.sqlite --workspace /private/path/merge-carlo-key \
  --coverage configs/calibration-coverage.json \
  --calibration-assumptions configs/calibration-assumptions.json \
  --human-reviewers configs/human-reviewers.json \
  --cutoff 2026-07-01T00:00:00Z --timezone Europe/Berlin \
  --outcome-horizon-days 7 --out models/repository
uv run merge-carlo simulate --model models/repository/model.json \
  --scenarios configs/scenarios.yaml --out out/experiment
```

### With held-out validation

`prepare-validation` calibrates its own model, so this path needs neither `calibrate`
nor a coverage file. It does need a complete collection that was made after the analysis
interval ended, at least one declared reviewer, and on both sides of the cutoff at least
one pull request with seven days of follow-up:

```bash
uv run merge-carlo prepare-validation \
  --dataset data/cohort/dataset.sqlite --workspace /private/path/merge-carlo-key \
  --cutoff 2026-07-01T00:00:00Z --timezone Europe/Berlin \
  --human-reviewers configs/human-reviewers.json \
  --assumptions configs/calibration-assumptions.json \
  --scenarios configs/scenarios.yaml --out out/prepared
uv run merge-carlo validate --input out/prepared/replay-evidence.json \
  --out out/validation
uv run merge-carlo simulate --model out/prepared/model/model.json \
  --scenarios configs/scenarios.yaml --out out/validated-experiment
uv run merge-carlo report --results out/validated-experiment \
  --validation out/validation/validation.json \
  --out out/validated-experiment/report.md --overwrite
```

`validate` exits 0 even if a gate fails, and the report shows the result. With
`--strict`, a failed gate exits 4. See [validation](validation.md) for the split and the
gates.

### Which pull requests each model fits

`calibrate` fits every usable pull request that became ready before the cutoff,
including older ones that became ready before the analysis start.
`prepare-validation` fits only those that became ready in its fitting interval, from the
analysis start to the cutoff. The older pull requests change the evidence counts, the
observed delays and the requested-change share. They do not change the weekly arrivals,
which come only from [complete weeks](feature-builder.md#complete-training-weeks) inside
the analysis interval.

A dataset is usually collected after the cutoff. Under the default `strict` readiness
policy, a pull request is then usable only with a `ready_for_review` event dated before
the cutoff. One that was opened ready has no such event. If that leaves too little,
run the same `collect` command again with `--resume` and an
[`--attribution-config`](cohort-collection.md) that sets the policy `created_at_proxy`. It
assumes that a pull request without a ready event from before the cutoff was ready when it
was created, even if it was a draft. Then:

- Inspect into a new directory, and update the hash, `retrieved_at`, the policy and the
  counts in the coverage file.
- Add `--overwrite` to `calibrate` and `simulate`. Give `prepare-validation` and `validate`
  new output directories, and use those in the later commands.
- Pass the same `--attribution-config` whenever you use `--resume`. Without it, the policy
  returns to `strict`.

## Prepare the input files

Create the directory and start from the shipped scenarios, whose numbers are invented:

```bash
mkdir -p configs
cp examples/scenarios.yaml configs/scenarios.yaml
```

Git ignores `configs/` in this repository. Keep the reviewer and coverage files private,
like the dataset.

The three JSON files below are checked before anything is written. **Set each key only once in
an object**, also if both values are equal: Python would otherwise keep only the last one, without
a message. A file that is not valid JSON, is larger than one megabyte, is nested too deeply or holds
a whole number of more than 4,300 digits is refused too. The commands then exit with code 2 and
name the file and the problem, but no value from it, and a key only if merge-carlo knows it:

```text
Cannot calibrate: invalid calibration assumptions calibration-assumptions.json: the key human is set twice in one object; delete one.
```

### Human reviewers

`configs/human-reviewers.json` is a JSON array with the dataset pseudonym of every
account that you declare to be a human reviewer:

```json
["0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"]
```

The dataset holds no logins, and no command turns a pseudonym into a name. You can go the
other way, from a person you know to the pseudonym, with the workspace key and the
numeric GitHub account ID. That ID is the `id` field of
`https://api.github.com/users/LOGIN`. Look it up in a browser and do not save the
response, which can contain a name and an email address. List the ID of each reviewer at
the end of this command, here with the invented ID `9000000001`:

```bash
uv run python -c 'import json, pathlib, sys; from merge_carlo.store import WorkspaceKey
key = WorkspaceKey(pathlib.Path(sys.argv[1]))
print(json.dumps(sorted(key.actor(int(account)) for account in sys.argv[2:])))' \
  /private/path/merge-carlo-key 9000000001 > configs/human-reviewers.json
```

Outside a checkout, start this command with `uv run --no-project --with merge-carlo==0.2.0 python -c`
instead of `uv run python -c`. uv may then download the package first.

The command works offline and writes only pseudonyms. **Pseudonyms are not anonymous.**
Pull-request numbers and review times can be matched with GitHub, and anyone with the key
can try out account IDs. Do not save a list that links people to pseudonyms. Your shell
history keeps the IDs you typed and so shows whom you declared; remove that entry.

If the command fails, it leaves the file empty, so correct it and run it again. Without
an ID it writes `[]`, which declares nobody.

`calibrate` and `prepare-validation` say how many of the declared reviewers submitted no
review in the dataset, if there are any. The message names nobody:

```text
Declared human reviewers who submitted no review in this dataset: 1 of 2. Their entries do not change the estimates. The usual cause is a wrong account ID or another workspace's key. Reviews by the person you meant are then left out. A reviewer who has not reviewed yet is fine.
```

It is not an error: the exit code and the estimates stay the same. **If all of them are
missing, first check that the command above used the same key directory as `--workspace`.**

The count covers every stored review, also those after the cutoff, so no message does not
mean that a reviewer affects the fit. Dismissed reviews and reviews that only comment count
as submitted; ordinary pull-request comments are not collected. A review whose author is
unknown counts for nobody, and a review that could not be collected is not counted, so a
correct ID can also be reported as missing.

### Active review effort

`configs/calibration-assumptions.json` gives the active review effort for every work
origin, in seconds per visit. All four origins are required. The numbers are invented:

```json
{
  "review_effort": {
    "human": {"kind": "lognormal", "median_seconds": 900, "sigma": 0.4},
    "ai": {"kind": "lognormal", "median_seconds": 900, "sigma": 0.4},
    "non_ai_automation": {"kind": "constant", "seconds": 300},
    "unknown": {"kind": "empirical", "seconds": [600, 900, 1500]}
  }
}
```

These values are your own assumption, for example from asking reviewers how long they
actively work on one review. **Never take them from the time a pull request waited**:
that time includes queueing, which the simulation adds itself. `simulate` uses the
`human` effort for every pull request unless you give it [named assumption
sets](configuration.md#simulate-named-assumption-sets). [Inputs and
evidence](#inputs-and-evidence) describes the three kinds.

This JSON file is the same for `calibrate` and `prepare-validation`. It is not the YAML
file of scenario assumptions described in [configuration](configuration.md).

### Coverage

`configs/calibration-coverage.json` states what the dataset covers. Only `calibrate`
needs it. The [live workflow script](live-workflow.md) writes one for each repository;
otherwise you write it by hand, because no command derives it:

```json
{
  "dataset_content_hash": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
  "repository": "OWNER/REPOSITORY",
  "analysis_start": "2026-04-01T00:00:00Z",
  "analysis_end": "2026-09-01T00:00:00Z",
  "retrieved_at": "2026-09-15T08:30:00Z",
  "collection_status": {
    "pull_requests": "complete",
    "reviews": "complete",
    "lifecycle_events": "complete",
    "ci_observations": "not_requested"
  },
  "readiness_policy": "strict",
  "readiness_basis_counts": {
    "observed_event": 310,
    "supported_reconstruction": 0,
    "created_at_proxy": 0,
    "unknown": 40
  },
  "origin_counts": {"human": 0, "ai": 0, "non_ai_automation": 0, "unknown": 350},
  "lifecycle_exclusion_counts": {"unknown_readiness": 40},
  "synthetic_data": false
}
```

Copy the values from `out/inspection/inspection.json`:

| Field | Where the value comes from |
| --- | --- |
| `dataset_content_hash` | `dataset_content_hash`, also printed by `inspect` |
| `repository` | The repository you collected. The model card repeats it; an email address is rejected. |
| `analysis_start`, `analysis_end`, `retrieved_at` | The same names in `dataset` |
| `collection_status` | For each of the four collections, `statuses` in `endpoint_coverage`: `partial` if any unit is partial, else `unavailable` if any is unavailable, else `not_requested` if every unit is, else `complete` |
| `readiness_policy` | `readiness_policy` in the file you passed to `collect --attribution-config`, or `strict` if you set none |
| `readiness_basis_counts` | `counts` in `readiness_basis`. List all four bases, with 0 for one that is missing there. |
| `origin_counts` | `counts` in `origin_attribution`. List all four origins, with 0 for one that is missing there. |
| `lifecycle_exclusion_counts` | `reasons` in `lifecycle_exclusions` |
| `synthetic_data` | Your declaration: `true` only for generated data |

`calibrate` compares only the hash and the readiness policy with the dataset. A wrong
but valid value in another field goes unnoticed into the model card, and can change the
evidence flags. Only the three groups of counts are replaced, when calibration [rebuilds
the history](#inputs-and-evidence). The hash changes when you collect again with
`--resume`, so inspect again too. Do not put these files in `data/cohort`: `--resume`
refuses a dataset directory that holds other files.

## Calibrate from the command line

`merge-carlo calibrate`, [shown above](#without-validation), runs the functions below on
one collected dataset. For the same inputs it writes the same bytes as the Python API. It
is offline and needs no `GITHUB_TOKEN`, but it does need the private workspace key used
for the collection.

If the dataset holds several extractions, name one with `--extraction`, for `inspect` and
for `calibrate`; the error lists their IDs. Each extraction has its own content hash.
`prepare-validation` accepts only a dataset with one extraction. `--overwrite` replaces an
existing bundle, but refuses a directory that holds anything other than its three files.

The command prints the evidence status and one line per evidence flag. If GitHub refused
reviews, lifecycle events or deployments, it says so. An `exploratory_only` or
`synthetic_demonstration` model still exits `0`. Invalid input exits `2`; an unreadable
dataset or key, or an incomplete pull-request collection, exits `3`. A failed calibration
writes no bundle. If only deleting the replaced bundle fails, the command exits `2` with
the new one in place. The command fits one model and does not validate it.

### Size limits of a model

`simulate` reads a model only up to these limits, so `calibrate`, `prepare-validation`, the live workflow
script and `write_calibration` refuse to write a larger one:

| Limit | Reached with |
| --- | --- |
| 100,000 values in one list | More than 100,000 fitted pull requests with a first review, or as many merged ones, or as many measured deployments |
| 16 MiB (16,777,216 bytes) for `model.json` | About 121,000 to 135,000 fitted pull requests of unknown origin. The fewer were reviewed and merged, the more fit. |
| 1,000 complete training weeks | An analysis interval of more than 19 years before the cutoff |

The commands exit with code 2 and the script blocks the repository in the calibration stage. No bundle is
written, and `--overwrite` keeps the existing one:

```text
Cannot calibrate: the model would hold 100,001 values in first_substantive_review_elapsed, but simulate reads at most 100,000; choose an earlier training cutoff or collect a shorter interval.
```

Both remedies leave out pull requests, so they change the estimates. If `prepare-validation` refuses a
model for its number of pull requests, prefer a shorter interval: after an earlier cutoff, the evidence is often
still too large.

`prepare-validation` also keeps `replay-evidence.json` within the 16 MiB that `validate` reads, which is enough for
about 90,000 pull requests. If the evidence would be larger, the command exits with code 2 and publishes neither
model nor evidence:

```text
Cannot prepare validation: the evidence would hold 19,052,009 bytes, but validate reads at most 16,777,216; collect a shorter interval.
```

An earlier cutoff saves little, because it moves pull requests from the fitting interval to the validation interval,
where they take almost as much space. The evidence also holds every duty window in the validation interval, for every
reviewer in the scenario file. If a very large number of windows fills the file, choose a later cutoff or let the
collected interval end earlier. An earlier cutoff adds windows, and a later start removes none.

## Calibrate from Python

```python
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from merge_carlo.calibration import (
    CalibrationCoverage,
    calibrate_model,
    load_assumptions,
    write_calibration,
)
from merge_carlo.features import build_features
from merge_carlo.store import ProjectedStore, WorkspaceKey

dataset_path = Path("data/cohort/dataset.sqlite")
workspace_path = Path("/private/path/merge-carlo-key")
coverage_path = Path("configs/calibration-coverage.json")
assumptions_path = Path("configs/calibration-assumptions.json")
reviewers_path = Path("configs/human-reviewers.json")

with ProjectedStore(dataset_path, WorkspaceKey(workspace_path), existing_only=True) as store:
    extraction = store.manifests()[0]
    dataset = store.export(extraction.id)
    dataset_hash = store.content_hash(extraction.id)

coverage = CalibrationCoverage.model_validate_json(coverage_path.read_bytes())
if coverage.dataset_content_hash != dataset_hash:
    raise ValueError("coverage does not match the exported dataset")
assumptions = load_assumptions(json.loads(assumptions_path.read_text(encoding="utf-8")))
features = build_features(
    dataset,
    dataset_content_hash=dataset_hash,
    readiness_policy=coverage.readiness_policy,
    cutoff=datetime(2026, 7, 1, tzinfo=UTC),
    timezone="Europe/Berlin",
    outcome_horizon=timedelta(days=7),
    declared_human_reviewers=frozenset(json.loads(reviewers_path.read_text(encoding="utf-8"))),
)
result = calibrate_model(features, assumptions, coverage)
write_calibration(result, Path("models/repository"))
```

The output directory contains `model.json`, `calibration.json`, and `model-card.md`.
If the command already wrote to that directory, use another one or pass `overwrite=True` to
`write_calibration`. [Simulate](#without-validation) the model as above.

The Python example above reads the JSON files itself, so it does not refuse a key that is set twice:
only the last value counts.

## Deployment pipeline

If the dataset holds [delivery history](cohort-collection.md#delivery-history), `calibrate` and
`prepare-validation` derive **one** input of a simulated
[deployment pipeline](configuration.md#add-a-deployment-pipeline) from it: how long an attempt takes.
Only events before the training cutoff count. A scenario uses the durations only if it asks for them:

```yaml
pipeline:
  trigger: per_integration
  duration_seconds: calibrated
  increment_failure_probability: 0.03
  flake_probability: 0.05
  max_run_attempts: 3
  fix_forward_seconds: 7200
```

The other values stay your declarations. `simulate` stops with exit code 2 if the model has no
durations. It never fills in a default, and it never replaces a duration that you declared.
`prepare-validation` ignores such a pipeline, like every intervention, so it does not warn about missing durations.
It only says so if their cause may be missing [access](cohort-collection.md#access).

| Value | From observations | Why not |
| --- | --- | --- |
| `duration_seconds` | Yes, from successful production deployments | [Reasons](#when-there-is-no-duration) if the history does not allow it |
| `increment_failure_probability` | No: `failures_reported_per_deployment` | A deployment can carry several increments, and the model draws a failure for each one. GitHub also reports a rejected or cancelled deployment as failed. |
| `flake_probability` | No: `flakes_not_identified` | A retry that succeeds on the same commit hints at a flake but does not prove one. |
| `max_run_attempts` | No: `retry_limit_not_stated` | The history shows attempts, not the limit. |
| `fix_forward_seconds` | No: `delay_includes_other_waiting` | The time after a failure also includes waiting for a fix, an approval or the next change. |
| `trigger`, `cadence_seconds`, `calendar` | No: `start_cause_not_stated` | GitHub states when a deployment was created, not what decided the time. |
| `max_deployment_attempts` | No: `safety_limit_of_the_model` | It is a limit of the simulation. |

### How a duration is measured

A deployment is measured from its `in_progress` status to its first `success`. Time in `waiting`,
`queued` or `pending` is left out, and so is the time since integration, because the model adds waiting itself.
Duration is elapsed time and never active effort. `model.json` holds each measured time once, and the
simulation draws them with equal chance.

`attempts` in `model.json` and the model card count each production deployment before the cutoff once:

| Count | Meaning |
| --- | --- |
| `measured` | It succeeded, and one `in_progress` status shows when it started |
| `unfinished` | No result or no status at all is known from before the cutoff. **Slow deployments are more likely to be among these, so the measured times can be too short.** |
| `failed` | It ended with `failure` or `error`. It may have been rejected or cancelled without running, so its time is not used. A failed deployment is not a defect. |
| `start_unknown` | It succeeded, but had no `in_progress` status, had several at different times, or waited again after it. Or `in_progress` came in the same second as `success` or later, which shows no real start. |
| `unclear_result` | It reports success and failure, or `inactive` without either, or a status for another environment |
| `incomplete_statuses` | Its statuses could not all be read, or GitHub may have deleted some after 90 days |

`retries`, `redeployments`, `rollbacks` and `unknown_repeats` count the same deployments by
[their relation to earlier ones](cohort-collection.md#retries-redeployments-and-rollbacks). Repeats are measured
like other attempts. As in `inspect`, redeployments, rollbacks and unknown repeats make the history `partial`, and
so does any gap in it before the cutoff, or a cutoff after the end of the collected interval or after the collection. A
gap in the list of deployments always counts, because nothing shows where it is. This status stays with the durations,
up to `model-card.json` of an experiment. It does not change the evidence status of the model, which is about reviews.

- **The time covers only what GitHub reports as in progress.** With GitHub Actions, that is the job that names
  the environment. Builds and tests before it are not included. If your pipeline has them after integration,
  declare the durations yourself.
- **Simulated attempts that fail or flake take these times too**, because the model draws one duration for every
  attempt. Real failures can stop earlier or run into a timeout, and their times are not measured.
- **Several services can look like one pipeline.** If they deploy to the same environment with the same task, the stored
  data does not tell them apart, and their times are mixed. Declare the durations yourself then.
- Some facts are as GitHub states them when you collect, even if they changed after the cutoff. If an earlier attempt
  succeeded only after it, its repeat counts as a redeployment here, which can make the history `partial`. A
  deployment that moved to another environment counts for the new one, and statuses that name the old one leave its
  result unclear, so a move usually removes a duration. If you declared both environments, one move leaves no duration
  at all, because two are never pooled. A later status that cannot be stored makes its deployment
  `incomplete_statuses`, and a workflow run repeated later and still unfinished makes the trunk checks `partial`. And if
  `--max-requests` is too low, the newest deployments are read first, so earlier ones can lack their statuses.
- **Collect after the cutoff.** If the cutoff falls into the time in which `collect` read the lists, a deployment from
  that time can be missing although the history says `complete`.

### When there is no duration

| Reason | What to do |
| --- | --- |
| `delivery_history_not_requested` | Collect with `--delivery-history` and `--production-environment` |
| `no_production_deployment` | No deployment to a declared environment is known before the cutoff, or the data was collected before the first one. This does not show that there is no pipeline. If the command also prints `Stopped early`, `collect` [left data out](cohort-collection.md#when-github-keeps-refusing), possibly the deployments: collect again later. |
| `deployment_history_token_rejected` | GitHub rejected the token when the deployments or their statuses were read, and without that there might be enough. Collect again with a valid one. |
| `deployment_history_access_denied` | GitHub denied access to them. Correct the [access](cohort-collection.md#access) and collect again. |
| `deployment_history_not_returned` | GitHub returned no deployment. There may be none, or the token may lack [access](cohort-collection.md#access). |
| `several_production_environments` | Each can have its own speed, and the model has one pipeline, so they are never pooled. Collect again and declare only the environment you want to simulate. |
| `several_deployment_tasks` | Deployments with different tasks, such as a migration, can also differ in speed. Declare the durations yourself. |
| `too_few_measured_attempts` | Fewer than 20 were measured. Collect a longer interval or choose a later cutoff. Deployments that were more than 90 days old when you collected cannot be measured, because GitHub deletes their earlier statuses; they count as `incomplete_statuses`. If that is not enough, declare the durations yourself. |

The minimum of 20 is the same as for [review decisions](#inputs-and-evidence), which are single observed events
too. With fewer, each measured attempt would stand for more than 5% of all simulated ones. The Python API can
change it with `min_pipeline_attempts` in `thresholds`.

### Trunk checks

[Trunk checks](cohort-collection.md#delivery-history) are a second source and never mix with the deployments. **They
feed no simulated value**: names are stored only as codes, so nothing shows which check belongs to a
deployment. `trunk_check_elapsed` in the model describes them, one entry per [check
code](projected-store.md#check-codes): the median time of the successful runs from start to end, the number of
successful and failed runs, and on how many commits one workflow run holds the check more than once. That is a rerun or
two jobs with the same name, so failed runs give no failure rate. A check needs at least 20 successful
runs, by the same threshold as the deployments. Checks of pull-request heads and merge groups are left out. A check
without a start and an end is not counted at all, because nothing shows whether it was known before the cutoff. Only
checks on commits that trunk had reached before the cutoff count. As for deployments, a gap in the list of trunk
updates always makes this source `partial`. If GitHub refused the updates or the checks, the model gives the reason
`trunk_checks_token_rejected` or `trunk_checks_access_denied` instead of a value. `trunk_checks_not_returned`
means that GitHub returned no update of trunk, possibly because of missing [access](cohort-collection.md#access).
With updates but no checks the reason stays `no_measured_trunk_check`, because trunk without a workflow run for its
pushes looks the same.

## Inputs and evidence

Active review effort is required for every declared work-origin cohort. It is
never inferred from first-review or ready-to-merge elapsed time. Supported
assumption distributions are a positive constant, a lognormal parameterized by
its median and log-space sigma, and a nonempty empirical sample of positive
seconds. Unknown keys and missing cohort assumptions are rejected. A mean and
sigma are not accepted as an alternative lognormal parameterization.

The two descriptive duration parameters `first_substantive_review_elapsed` and
`ready_to_merge_elapsed` may be serialized as an empty empirical sample when a
valid extraction has no qualifying observations, and may contain zero seconds.
They are descriptive outputs and are not consumed as simulation service times;
persisted model loading allows these shapes while still rejecting empty, zero or
malformed active effort distributions. This compatibility rule fixes the alpha-blocking case
where calibration succeeded on a small repository but persisted `simulate`
could not reload the resulting model.

When any pull request created before the cutoff, or any of its reviews, was
observed after it, calibration uses [history rebuilt at the
cutoff](feature-builder.md#datasets-collected-after-the-cutoff). The readiness,
origin and exclusion counts of the supplied coverage describe the final dataset,
so `calibrate_model` replaces them with the counts of the rebuilt view; every
other coverage field is kept as supplied. An incomplete collection of a later
pull request therefore still marks the model exploratory. `calibration.json`
then holds `"history_rebuilt_at_cutoff": true`, the model card says so under
data coverage, and the derived review parameters in `model.json` reference the rebuild. [Pipeline
parameters](#deployment-pipeline) do not, because delivery history is read as collected.
The key is absent when plain calibration did not rebuild. It is also absent from
the `model/` directory of `prepare-validation`, which always rebuilds.

If no pull request is usable, and either the history was rebuilt or any pull
request was observed after the cutoff, `calibrate_model` raises a `ValueError`
that names the cause, and nothing is written. That includes a dataset whose pull
requests were all created at or after the cutoff, which needs no rebuild.
`prepare-validation` refuses a [fitting interval without a usable pull
request](validation.md#split-semantics) in the same way.

`calibrate_model` also raises one, naming the cause and what to do, when no [complete training
week](feature-builder.md#complete-training-weeks) is left. A dataset without any pull
request always fails, because nothing shows when its list was observed.

Every model parameter records its value specification, unit, provenance basis,
sample count, missingness treatment, grouping and fallback rule, evidence
references, and confidence-interval availability. Hand-entered assumptions have
no confidence interval unless a future contract explicitly declares one; the
current artifact records `null` with reason `not_declared`.

These safeguards set an evidence flag by default:

| Flag | Set if |
| --- | --- |
| `too_few_usable_pull_requests` | Fewer than 30 usable pull requests |
| `too_few_substantive_decisions` | Fewer than 20 substantive decisions |
| `insufficient_complete_weeks` | Fewer than eight complete local weeks |
| `excessive_unknown_readiness` | More than 20% unknown readiness, or no readiness counts at all |
| `incomplete_source_collections` | A partial or unavailable pull-request, review or lifecycle collection |

Thresholds are recorded in `calibration.json`, with the minimum for
[pipeline durations](#when-there-is-no-duration), which sets no flag. The
Python API can replace them through `thresholds`; the command uses the defaults.
Any flag labels the model `exploratory_only`, and none labels it `empirically_informed`, which is
not a validation. Synthetic input is labeled `synthetic_demonstration`, with or without flags.

The readiness policy, basis counts, origin coverage, collection statuses, and
lifecycle exclusions are recorded in calibration outputs. Unsupported
quantities — defect escape, security-risk change, and policy safety — remain
`null` with reason `unsupported_in_v0_1`. Model construction does not perform
held-out or intervention validation and makes no causal or productivity claim.
