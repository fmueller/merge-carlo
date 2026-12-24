# Empirical model calibration

`merge_carlo.calibration.calibrate_model` combines a frozen `FeatureSet` with
explicit active-review-effort assumptions and de-identified dataset coverage.
It returns a versioned model, a calibration record, and the inputs needed to
render a deterministic model card. `write_calibration` publishes `model.json`,
`calibration.json`, and `model-card.md` together into an empty or absent
directory, or replaces an existing bundle with `overwrite=True`. The persisted
`simulate` command consumes the resulting `model.json`.

After `collect` and `inspect`, the exported projected dataset, a data-only
coverage record, explicit human-reviewer identifiers, and active-effort
assumptions are the calibration inputs. You prepare the coverage and assumption
files; calibration never derives them.

## Calibrate from the command line

`merge-carlo calibrate` runs these functions on one collected dataset. For the same
inputs it writes the same bytes as the Python API. It is offline and needs no
`GITHUB_TOKEN`, but it does need the private workspace key used for the collection.

```bash
uv run merge-carlo calibrate \
  --dataset data/cohort/dataset.sqlite --workspace /private/path/merge-carlo-key \
  --coverage data/cohort/calibration-coverage.json \
  --calibration-assumptions configs/calibration-assumptions.json \
  --human-reviewers configs/human-reviewers.json \
  --cutoff 2026-07-01T00:00:00Z --timezone Europe/Berlin \
  --outcome-horizon-days 7 --out models/repository
```

The coverage file is a `CalibrationCoverage` record. The
[live workflow script](live-workflow.md) writes one for each repository. Its
`dataset_content_hash` must match the exported extraction. The assumptions file is
JSON with the active review effort of every work origin, the same file that
`prepare-validation` takes. It is not the scenario assumptions YAML described in
[configuration](configuration.md). The reviewer file is a JSON array of dataset
pseudonyms that you declare human.

If the dataset holds several extractions, name one with `--extraction`; the error
lists their IDs. `--overwrite` replaces an existing bundle, but refuses a directory
that holds anything other than its three files.

The command prints the evidence status and one line per evidence flag. An
`exploratory_only` or `synthetic_demonstration` model still exits `0`. Invalid input
exits `2`; an unreadable dataset or key, or an incomplete pull-request collection,
exits `3`. A failed calibration writes no bundle. If only deleting the replaced
bundle fails, the command exits `2` with the new one in place. The command fits one
model and does not validate it; for held-out evidence use
[`prepare-validation`](validation.md#prepare-evidence-from-a-collected-dataset).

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
coverage_path = Path("data/cohort/calibration-coverage.json")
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

The output directory contains `model.json`, `calibration.json`, and
`model-card.md`. The model artifact is then consumed by the persisted
`simulate` command, and `report` reads only saved experiment and validation
artifacts:

```bash
uv run merge-carlo simulate --model models/repository/model.json \
  --scenarios configs/scenarios.yaml --out out/experiment
uv run merge-carlo report --results out/experiment \
  --validation out/validation/validation.json \
  --out out/experiment/report.md --overwrite
```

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
data coverage, and the derived parameters in `model.json` reference the rebuild.
The key is absent when plain calibration did not rebuild. It is also absent from
the `model/` directory of `prepare-validation`, which always rebuilds.

If no pull request is usable, and either the history was rebuilt or any pull
request was observed after the cutoff, `calibrate_model` raises a `ValueError`
that names the cause, and nothing is written. That includes a dataset whose pull
requests were all created at or after the cutoff, which needs no rebuild.

Every model parameter records its value specification, unit, provenance basis,
sample count, missingness treatment, grouping and fallback rule, evidence
references, and confidence-interval availability. Hand-entered assumptions have
no confidence interval unless a future contract explicitly declares one; the
current artifact records `null` with reason `not_declared`.

The default evidence safeguards are fewer than 30 usable pull requests, fewer
than 20 substantive decisions, fewer than eight complete local weeks, and more
than 20% unknown readiness. Thresholds are recorded in `calibration.json`. The
Python API can replace them through `thresholds`; the command uses the defaults.
Crossing any threshold adds its
specific flag and labels the model `exploratory_only`; equality passes. Empty
readiness coverage is excessive unknown evidence rather than a favorable zero.
Partial or unavailable pull-request, review, or lifecycle collection also keeps
the model exploratory; synthetic input is labeled `synthetic_demonstration`.

The readiness policy, basis counts, origin coverage, collection statuses, and
lifecycle exclusions are recorded in calibration outputs. Unsupported v0.1.0
quantities — defect escape, security-risk change, and policy safety — remain
`null` with reason `unsupported_in_v0_1`. Model construction does not perform
held-out or intervention validation and makes no causal or productivity claim.
