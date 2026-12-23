---
id: T-048-prepare-end-to-end-held-out-validation
title: Prepare end-to-end held-out validation from collected datasets
status: completed
priority: high
spec_ref: specs/v0.2.0.md#end-to-end-holdout-validation-preparation
dependencies:
    - T-024-held-out-validation
updated_at: "2026-12-23T20:26:49Z"
---

# T-048-prepare-end-to-end-held-out-validation Prepare end-to-end held-out validation from collected datasets

## Description

Complete the real-data path from a collected projected dataset to a
chronological holdout validation run. The preparation workflow freezes the
training cutoff, builds features and calibrates only from the fitting interval,
derives known-at-arrival replay inputs, and emits the versioned evidence
consumed by `merge-carlo validate`. Keep the in-sample diagnostic escape hatch
explicit and preserve content-hash lineage.

## Acceptance

- A collected dataset can be split at an explicit UTC training cutoff without
  holdout arrivals or outcomes entering feature construction or calibration.
- The preparation workflow emits a schema-validated replay-evidence artifact
  with non-overlapping fitting and validation intervals, mature-cohort
  follow-up checks, and dataset/model/arrival content hashes.
- A fresh Helm or equivalent public-repository run executes `merge-carlo
  validate --strict` with the emitted evidence and is labeled `held_out`, not
  `in_sample_diagnostic`; a failed declared gate remains a held-out failure,
  not a mislabeled success.
- Unknown readiness and work-origin attribution remain explicit; the workflow
  does not infer active effort from elapsed review delay.
- Documentation includes the workflow, split semantics, and the distinction
  between descriptive holdout validation and intervention validity.

## Verification Notes

- Unit tests cover temporal leakage, insufficient seven-day follow-up, malformed
  evidence, and content-hash lineage.
- An integration test exercises collected fixture data through evidence
  preparation and strict validation.

## Implementation Notes

`merge-carlo prepare-validation` rebuilds a dataset as known at the cutoff from
dated source events, calibrates on `[analysis start, cutoff)`, and writes `model/`,
`replay-evidence.json` and `preparation.json`. Design choices:

- Draft state, size and head are dropped from the as-of view in every case. A pull
  request that was never updated is identifiable only by its later inactivity.
- Reopened work and draft cycles stay in the arrivals, since dropping them would
  select by outcome. Fitted pull requests are dropped from the arrivals and counted.
- Pull requests that cannot be replayed (unknown readiness, no author, already
  fitted) are counted in the evidence. Above one fifth, the result is
  `insufficient_evidence`. Unknown open work withholds the backlog gate only.
- The replay samples the declared human effort distribution per pull request with
  the keyed streams `simulate` uses.
- Evidence declares source-model, replay-model and arrival hashes. `validate`
  recomputes the last two, and `report` compares the source model.
- `collect` dropped GitHub's `convert_to_draft` events, because it expected the
  webhook name. It now stores them as `converted_to_draft`.

### Live Helm evidence (2026-12-23)

Read-only collection of the public repository `helm/helm`, then offline steps:

```bash
merge-carlo collect --repo helm/helm --start 2026-01-01T00:00:00Z \
  --end 2026-12-14T00:00:00Z --max-pages 400 \
  --attribution-config attribution.yaml --out DATASET --workspace KEY
merge-carlo prepare-validation --dataset DATASET/dataset.sqlite --workspace KEY \
  --cutoff 2026-09-01T00:00:00Z --timezone UTC --human-reviewers roster.json \
  --assumptions assumptions.json --scenarios scenarios.yaml --out PREPARED
merge-carlo validate --input PREPARED/replay-evidence.json --out VALIDATION --strict
```

- Result: exit 4, protocol `held_out`, status `fail`, no evidence flags.
- Collection: 1,252 pull requests, 3,924 reviews, 1,903 lifecycle events. All
  pull-request, review and lifecycle collections were complete, within the limits
  of 400 pages, 1,000 requests and 100,000 records per collection. It ran from
  19:59 to 20:17 UTC, nine days after the interval ended.
- Fitting `[2026-01-01, 2026-09-01)`: 712 pull requests, 685 with seven-day
  follow-up. Validation `[2026-09-01, 2026-12-14)`: 378 arrivals, 366 mature at 48
  hours and 339 at seven days; none excluded.

| Gate | Observed | Simulated median | Passed |
| --- | ---: | ---: | --- |
| Reviewed within 48 hours | 35.5% | 89.6% | no |
| Merged within 7 days | 30.7% | 100% | no |
| Median first review | 14.3 h | 11.6 h | yes |
| Weekly merges | 8 | 27 | no |
| Initial backlog | 196 | 0 | no |

- Dataset hash `af36a39e33414c519f6ef5eb877533f0d856e862e33840ec6462d1fe5eac0ee9`;
  source model `3f5245d371905c2c1383d8143801b7fa03894f620090d6743ac7fcc01822850e`;
  replay model `842dc238a9e2d86428d6f9b4efb9b72bbeaae036dc7a31db71bb14a3159833aa`;
  arrivals `afe2bcba834c97f9bfd83ddbc2dc27899d3aed36295b606a717a1e0e85b230bc`.
- Declared inputs, not measurements: `created_at_proxy` readiness (14 of 378 arrivals
  had an observed ready event), 218 review accounts of GitHub type `User` declared
  human, lognormal effort with median 900 s and sigma 0.4, one reviewer on weekdays
  09:00 to 17:00 UTC, seed 42, 100 replications.
- Limits: work origin is unknown for every pull request, and CI was not requested.
  GitHub search reported 375 pull requests created in the validation interval and
  the dataset holds 378; the difference is unexplained.
- `simulate` and `report` accepted the prepared model. The dataset, key and roster
  are not committed.

### Review

A high-tier independent review used a coordinator, five specialists and a fresh
adversarial check. All confirmed defects in scope were fixed with failing tests
first: lost unknown backlog, arrivals moved by later draft cycles, outcome-dependent
row order, scenario interventions supplying duty, drafts counted as backlog, dropped
load hiding a failure, malformed stored rows, and the collector event name.
Not fixed: some malformed YAML tags escape the scenario loader with a traceback, as
they already do for `simulate`; a late failure can leave an empty parent directory,
as in the other writers.

Follow-ups: T-084 retains dismissed decisions; T-085 covers plain calibration of
datasets collected after the cutoff.
- 2026-12-23T20:26:49Z: verification pass
- 2026-12-23T20:26:49Z: Prepared chronological held-out evidence from collected datasets; reviewed, live-tested on helm/helm.
