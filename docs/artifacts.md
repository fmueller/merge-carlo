# Experiment artifacts

The Python API publishes an existing `simulation.runner.Experiment`:

```python
from pathlib import Path
from merge_carlo.artifacts import Evidence, write_experiment
from merge_carlo.reporting import render_report

# experiment is a caller-constructed, validated Experiment.
write_experiment(
    experiment,
    Evidence(synthetic=True, training_cutoff=None),
    Path("out/experiment"),
)
text = render_report(Path("out/experiment"))
```

On the command line, `simulate` writes the same bundle from a saved model, and `report` renders it
again, for example with a validation. The [calibration
guide](calibration.md#from-a-collected-dataset-to-a-report) has the commands.

`simulate` validates the model and scenario contracts, resolves the immutable
runner inputs, and carries model/dataset hashes and parameter provenance into
the bundle. `report` reads only saved summaries, resolved scenarios, manifests, and
validation results; it never reruns a simulation or accesses the network. Evidence status
is caller-declared. `not_performed` is the validation default;
implementation tests do not imply historical or intervention validation.
The validation result's `model_content_hash` binds its frozen replay model and
reviewer duty; it is distinct from the calibrated source-model hash in the
experiment manifest. The report therefore requires a nonzero, well-formed
validation binding and matches the shared model version and dataset hash rather
than comparing hashes from those different contracts. When the validation also
declares `source_model_content_hash`, that hash must equal the manifest's.
For non-synthetic training templates, declare `template_basis` as `observed`,
`derived`, `proxy` or `assumed` (the conservative default). Synthetic experiments
always label their templates synthetic. Service, behavior, interventions and
availability in the current runner are declared assumptions.

Each JSON document or JSONL record carries `schema_version: 1`. JSON uses sorted
keys, ASCII escaping, compact separators, finite numbers, and a final newline.
No objects are pickled. Artifacts are:

| Artifact | Content |
| --- | --- |
| `manifest.json` | Application/model/schema versions, seed/keyed PCG64 scheme, timezone, dependency/Python versions, evidence status, SHA-256 hashes, and source model/dataset lineage |
| `resolved-scenarios.json` | Entire resolved experiment, including baseline inputs, UTC bounds and elapsed durations; `demand_kinds` distinguishes additive from replacement transforms |
| `model-card.json` | Parameter-group provenance, `parameter_provenance` of everything the source model holds, whether or not a run used it, distinct training-week count and unsupported risk/safety quantities; with an assumptions file, `assumption_provenance` marks every value of every set as declared or default and names the model parameters it replaced; with a merge queue, `merge_queue_provenance` gives the basis of each queue value per scenario; with bounded packaging, `packaging_provenance` gives the basis of each declared limit per scenario; with a pipeline, `pipeline_provenance` gives the basis of each of its values per scenario, and with [calibrated durations](calibration.md#deployment-pipeline), `calibrated_pipeline_values` names the model parameter, the number of observed attempts and the collection status behind them; with friction, `friction_provenance` gives the basis of each declared value of its `retries` and `conflicts` |
| `replications.jsonl` | Streamed baseline/scenario metric pairs, identities, truncation flags and limitations. `merge_queue` is `null` in a run without a queue. A run with an integration policy has its measures in `batch_metrics`, and `merges` and `metrics` are `null`; in every other run `batch_metrics` is `null`. Its `post_integration_review` is `null` without review after integration, its `pipeline` without a pipeline or if `deployment_limit_reached` is `true`, and its `merge_queue` without a merge queue. Its `friction` holds the [friction measures](limitations.md#friction-measures) of every such run |
| `paired-deltas.jsonl` | One row per comparison and replication: both runs, the all-work merge difference, the differences of the other compared measures and the merge difference per added arrival, each with a reason when undefined. The relative merge difference is also undefined, as `zero_baseline`, when the compared-with run merged nothing |
| `summary.json` | Requested/usable/engine-truncated replication counts and those at the deployment limit, separate assumption/scenario/population metric summaries, paired summaries of merges, the other compared measures and the merge difference per added arrival, overrides by origin, the main settings of each merge queue, the resolved settings of each integration policy, and event probabilities |
| `summary.csv` | Long-form metric summaries with total, defined, excluded, median, central-90% bounds and undefined reason |
| `report.md` | Deterministic six-section report, read from `summary.json` |
| `traces.jsonl` | Only explicitly requested sampled engine diagnostics; empty by default, not a full transition log. Each pull request includes its ready, first-review-start and end times and its time in the reported stages, so the ready-to-merge split can be checked. The time of the first decision is not saved. A run with a merge queue adds every queue entry and build in `merge_queue`. A run with an integration policy instead lists its batches, with the increments and drawn limits of each and whether it bypassed review. An increment's `bypass_eligible` is the operator's label, not the drawn eligibility; the batch's `review_bypassed` gives the outcome. With review after integration, it also lists every review item: when it was created, started and completed, its reviewer, its findings, and whether it was unfinished at the end. With a pipeline, `pipeline` lists every deployment run (trigger, start, batches, attempts, end, outcome, the increments that failed it, and whether it was unfinished at the end) and every integrated increment (when it was ready, integrated and deployed, its attempts, and whether it was censored). If the run reached the deployment limit, this log is unfinished and has its own `engine_truncated: true`, while that of the run is `false`. A run that was truncated before the pipeline has no such entry. With friction, `friction` lists every verification attempt (batch, number, start, end, outcome), every conflict (batch, time, the increments that conflicted, the end of the delay) and every value read from a response curve (batch, time, parameter, input, value, and whether it was `extrapolated`). With the gate `merge_queue`, the batches also have `merge_queue`, whose entries name a batch, and `friction` lists no attempts |

The manifest hashes every other file, including the report; it does not hash
itself. After `simulate`, `dataset_content_hash` and `source_dataset_content_hash` both hold the
content hash of the collected dataset, as `inspect` prints it, and `template_content_hash`
that of the serialized training templates. A bundle published from Python without a model, like that of
`demo`, has only `dataset_content_hash`, and there it is the hash of the templates. Such templates
must be normalized by the caller; template arrival order is part of proposal identity.
Resolved dataclass JSON is an audit record. To reproduce a run without manual
dataclass reconstruction, rerun `simulate` from the same persisted `model.json`,
scenario YAML and, if one was used, assumptions YAML; `demand_kinds` records whether each intervention was
additive or replacement and the bundle records exact UTC bounds.

Summaries retain scalar metric values for exact run-level quantiles; they do not
pool individual PR latencies or retain all replication/trace objects. Baselines
are counted once per assumption and replication. Both `all_work` and `new_ready`
are preserved, including fixed-horizon total/eligible/excluded counts, and
`review_service`, `merge_queue`, `integration`, `friction`, `post_integration_review` and `pipeline` cover all work. Undefined
replication reasons remain in paired rows.

`summary.json` carries `replication_counts`: requested, usable and
engine-truncated runs for every assumption/scenario, with the baseline counted
once per assumption and replication. An engine-truncated run contributes no
outcome value, including merges that happened before truncation; its
`replications.jsonl` row keeps `engine_truncated: true` with null metrics, and a
requested trace keeps its final PR states and consumed reviewer service. Any
truncated run in any assumption set or scenario marks the whole comparison
incomplete.

`deployment_limit_reached` in `replication_counts` gives the number of usable runs that reached
`max_deployment_attempts`. They keep every value except those of `pipeline.*`, whose rows have the reason
`deployment_limit_reached`. `usable` includes them, so `usable` plus `engine_truncated` is `requested`, and
for a scenario with a pipeline, `usable` minus `deployment_limit_reached` is the number of runs with pipeline
measures. Any run at the limit also marks the whole comparison incomplete, and the limitation
`deployment_limit_reached` marks the bundle.

The report shows the counts table in its first section and states
that policy ranking is disabled; zero usable runs leave outcomes null, never
zero. No report ranks policies. The reader rejects saved summaries whose counts
do not sum to the requested replications, that miss or duplicate a count, that
claim more defined outcomes than usable runs (paired rows are checked against
both sides), or that record truncation in a complete comparison. It also rejects a deployment limit in a complete
comparison or without a pipeline, and a count that differs from the runs that any `pipeline.*` row leaves
out for it. CSV rows keep per-metric total/defined/excluded counts and do not repeat this table.

Each saved comparison names both runs. `assumption` and `scenario` name the first,
`compared_with` the second, and every delta is the first minus the second.
`absolute`, `relative` and `more_merges` hold the measure that `measure` names,
which is always all-work merges. `other_measures` holds the paired deltas of
`all_work.arrivals`, `wip_end`, `queue_time_average`, `first_review_median`,
`ready_to_merge_median`, `review_utilization` and `verification_attempts_per_merge`, of
`demanded_seconds` and `consumed_seconds` in `review_service`, of
`enqueue_to_merge_median` and `builds_per_merge` in `merge_queue`, and of
`integrated_increments`, `open_increments_end`, `ready_to_integration_median` and
`branch_lifetime_median` in `integration`, of `attempts_per_integrated_increment` and
`conflict_delay_per_integrated_increment` in `friction`, and of `deployed_increments`, `undeployed_increments_end`,
`ready_to_deployment_median`, `integration_to_deployment_median` and `blocked_seconds` in
`pipeline`. `merges_per_added_arrival`
summarizes the
[merge difference per added
arrival](limitations.md#work-balance-and-reviewer-service), which the report shows
with both differences for every comparison of two pull-request runs.
`undefined_reasons` counts, per measure, why pairs have no value: `engine_truncated` when either run was
truncated, `deployment_limit_reached` for a `pipeline` measure when either run reached that limit,
`different_units` for every pair when a measure would mix units,
`no_merge_queue` when either run has no queue to measure, `not_a_pull_request_run` or
`no_integration_policy` when either run is of the other kind, `no_declared_conflicts` when either run does not model conflicts, `no_pipeline` when either run has no
pipeline, or the
reason of the run that has no value, such as `no_merges`. A relative delta that is
undefined where the merge delta is not has the reason `zero_baseline`. The merge
difference per added arrival can also have `no_added_arrivals` or `unmatched_runs`.
`unit` in `replication_counts` says what each run takes to trunk: `pull_request`, or `batch` with an
integration policy. The reader rejects a defined count difference between runs with different units, and a defined `merge_queue` difference
if either run has batches. It also rejects a defined `attempts_per_integrated_increment` difference between batches and
pull requests that both have a merge queue.
Differences in increments are allowed, because [every pull request is one
increment](limitations.md#what-compares-with-a-pull-request-run). [Declared
comparisons](configuration.md#compare-chosen-runs) replace the default ones; the
limitation `only_declared_comparisons` marks such a bundle, and its report shows
both runs, the other measures and the undefined reasons.

`origin_assumptions` lists each assumption set and origin whose effort factor or
requested-change probabilities differ from the shared values, with only the values
that differ. The report names them. When a bundle with an assumptions file lacks the
field, the report says `not_recorded`.

`merge_queues` lists the isolation rule, maximum group size, maximum concurrent builds and
whether build durations vary, for each scenario with a merge queue. The report then adds the
[merge queue measures](limitations.md#merge-queue-measures), and says beside every table that
mixes runs with and without a queue that trunk breakage is not modeled. The limitation
`trunk_breakage_not_modeled` marks such a bundle. In a bundle without any queue, the list is
empty and every `merge_queue.*` row has the reason `no_merge_queue`, or `engine_truncated` for
a truncated run.

A scenario whose `gate` in `integration_policies` is `merge_queue` is in this list too, and the reader rejects one without
the other. An entry of its queue is a batch. In its rows, `merge_queue.flaky_retry_builds` and
`retry_exhausted_ejections` can have the reason `no_flaky_verification`, `merge_queue.merge_conflict_ejections` the reason
`no_declared_conflicts`, and the five `friction` counts of attempts have `verified_in_merge_queue`. In
`resolved-scenarios.json`, its queue is in `integration.merge_queue`. The four parameters that [batches take from
elsewhere](configuration.md#put-batches-through-a-merge-queue) are left out there and in `merge_queue_provenance`.

`integration_policies` lists the policy, gate, review, packaging and review bypass of each scenario that
integrates in batches. `bypass` is `null` without one. For bounded packaging it holds the smallest and largest size and age a batch can draw,
after the maximums, with the maximums and the cadence. The report then adds the [integration
measures](limitations.md#integration-measures) and a table of the comparisons with such a run, leaves
these runs out of the tables about pull requests, and says beside them that trunk breakage is not
modeled. The limitation `trunk_breakage_not_modeled` marks such a bundle too. In a bundle without an
integration policy, the list is empty and the report does not change. The reader rejects settings
that do not match the scenarios whose `unit` is `batch`.

A scenario with review after integration adds the [measures of that
review](limitations.md#measures-of-review-after-integration) to the report, and the limitation
`post_integration_remediation_not_modeled` marks its bundle. Every other run that is not
truncated has the reason `no_post_integration_review` in each `post_integration_review.*` row.

The rows about blocking review, `integration.blocking_review_queue_*`, `integration.completed_blocking_reviews`
and `integration.blocking_reviews_requesting_changes`, have the reason `reviewed_after_integration` in a run
with review after integration, and `every_review_bypassed` in one whose bypass has an eligible fraction of one
and an audit fraction of zero, unless the run was truncated. The report leaves scenarios with these settings out
of its table of blocking reviews. `integration.bypassed_increments`
has the reason `no_review_bypass` in a batch run without a bypass, and
`integration.branch_lifetime_*` the reason `no_pull_request_branch` with `direct_to_trunk`. In
`resolved-scenarios.json`, the bypass of a scenario with an integration policy is in
`integration.bypass`, and its own `bypass` is `null`. Beside the comparisons, the report repeats the review
debt and the bypassed increments of the runs that have them. No paired delta of either is saved.

`pipeline` in `integration_policies` holds the resolved settings of a scenario's deployment pipeline: the
trigger, the cadence or the number of weekly times and their timezone, the shortest and longest attempt, both
probabilities, the attempts per run and the fix-forward delay. It is `null` without one, and the reader then rejects
`pipeline.*` rows with values for that scenario. The report then adds
the [pipeline measures](limitations.md#pipeline-measures), and the limitation
`rollback_runner_capacity_and_activation_not_modeled` marks the bundle. In a run without a pipeline, every
`pipeline.*` row has the reason `no_pipeline`, or `engine_truncated` for a truncated run. A run in which
an increment would need more attempts than `max_deployment_attempts` allows has the reason `deployment_limit_reached`
in these rows only. Beside the pipeline measures and their comparisons, the report names such runs with their number.

`friction` in `integration_policies` holds the declared settings of a scenario's
[friction](limitations.md#verification-retries-and-conflicts): the smallest and largest flake probability, conflict
probability and conflict delay, the attempts per verification, and for a curve its input, the range of its points and
whether it was fitted. It is `null` without friction. A conflict delay of `null` beside a conflict probability means the
rework delay. The report then adds the friction measures of every batch run. In a run that does not model flaky
verification, conflicts or curves, the rows about them have the reason `no_flaky_verification`, `no_declared_conflicts` or
`no_response_curve`. A run of pull requests has `no_integration_policy` in every `friction.*` row except
`attempts_per_integrated_increment`.

Some settings are only in `resolved-scenarios.json`: `max_deployment_attempts`, the points of a curve, the inputs of
each assumption set and the review bypass of a pull-request run. The report therefore reads that file too. It shows the
limit and whether a curve rises or falls, names the inputs that differ between sets that compare runs, and names the
scenarios whose [bypass has no eligible work](limitations.md#review-bypass). If the file is missing or larger than
16 MiB, the report names it in place of the limit, leaves out the direction of the curve, gives general advice on what to
measure and says nothing about the bypass of a pull-request run. The
reader rejects a file that it cannot read, that is not valid JSON, or that has an unknown schema version or a missing or
invalid value in these settings.

**Extrapolated curve values** are labeled in four places. `curve_uses` in `summary.json` lists each run with a curve: how
many values all its usable replications read, how many of them were extrapolated, and in how many replications. The
limitation `friction_curve_extrapolated` marks the bundle if there was any. `replications.jsonl` has the counts of each
replication, and a trace labels each value. The report shows the counts, and names the runs again beside their
comparisons.

With several assumption sets, every table keeps one row per set and the report
adds a [direction table](limitations.md#directions-of-pull-request-comparisons). It covers
comparisons of two pull-request runs within a set that at least two sets declare, in either
order, with one row per measure. A measure reverses when its median paired delta is positive under
one set and negative under another. The report names each reversal with its measure and the
inputs that differ between the sets. It derives this from saved values and does not test
whether a small median could be chance. Merges always have a row. A bundle that lacks the
deltas of another measure gives it no row, and the report names the measure with `not_recorded`.

Comparisons with an integration policy have [a direction table of their
own](limitations.md#directions-of-comparisons-with-an-integration-policy), with one row
per measure and the number of pairs behind each direction. In every report with an
integration policy, a table of [trade-offs](limitations.md#trade-offs-of-each-scenario)
shows the parts of each scenario's result together. Both use only saved values.

Each row in `summary.json` counts in `undefined_reasons` why runs have no value:
`engine_truncated`, `deployment_limit_reached`, or the metric's own reason such as `no_reviewed_merges`. The
report shows [review clocks and open work](limitations.md#review-clocks-and-open-work)
in their own tables, with the sample size and these reasons beside each clock, and the
[work balance and reviewer service](limitations.md#work-balance-and-reviewer-service)
in two more. There, a value that some usable runs lack also shows the number of undefined
runs and these reasons. In all of these tables, and beside the merge difference per added
arrival, the report shows `not_recorded` for a measure or a reason the bundle lacks.

Backlog exceedance and the share of paired runs with more merges use two-sided
95% Wilson intervals. These estimate conditional run-event probabilities, not
independent PR events. Central 90% summary ranges describe workflow variation;
Wilson intervals describe Monte Carlo error. Neither measures uncertainty about
the assumptions. The report does not pick a winning assumption or intervention.

CSV string cells beginning with `=`, `+`, `-`, `@`, tab, CR or LF are prefixed
with an apostrophe. Markdown metadata is escaped, including HTML and newlines.
JSON keeps original strings. Use only authorized, appropriately projected input:
resolved configurations and opt-in traces can retain actor identifiers. Reports
show aggregates, not individuals. The reader rejects unknown schema versions,
unknown contract fields, invalid counts/probability bounds/quantiles, and summary
files above the [size limit](#summary-size-limit). It does not authenticate who produced an artifact.

The message about a damaged `summary.json` names the file and repeats no value and no unknown key from it. It gives
the cause if the version is unknown, the file is not valid JSON, or saved values contradict each other. For a missing
or unknown field or a value of the wrong type, it usually says only `invalid summary.json`. If the file has several
problems, the message describes one of them. In Python, `render_report` raises a `ValueError` with the same message.

## Summary size limit

`report` reads a `summary.json` of at most 96 MiB. `simulate` therefore refuses a run before it starts when its
summary could be larger. **A baseline and 1,000 scenarios fit** with one assumption set, 10-character names and 1,000
replications.

Two other things can stop such a run first:

- **Simulation work.** `simulate` refuses more than 10,000,000 estimated arrivals. The estimate multiplies the arrivals
  of the busiest template week, plus added demand, by the weeks of warm-up and measurement, rounded up, plus one. It
  sums this over the scenarios and the baseline and multiplies it by sets and replications. With 1,001 pairs, 20 arrivals
  a week and four weeks in total, that allows 99 replications. 1,000 replications need fewer than five arrivals in the
  busiest week, even if the run lasts only one week.
- **Memory.** `simulate` keeps every measure of every replication until it writes the summary, about 2 KB per
  replication of each pair. Building the summary and the report needs memory that grows with the pairs: a run of
  1,001 pairs needed 1.1 GB with 2 replications and 1.2 GB with 20. Extrapolated from these runs, it would need about
  1.4 GB with the 99 replications above and 3 to 4 GB with 1,000. Nobody has run either; see
  [memory](performance.md#memory).

What counts for the size is the number of pairs of assumption set and scenario, with the baseline as a scenario. With
default comparisons and up to 1,000 replications, every even split into sets and scenarios fits up to these totals. A
file can declare at most 1,000 scenarios, so one set has at most 1,001 pairs.

| Length of all names | Pairs that fit |
| ---: | ---: |
| 10 characters | 1,030 |
| 30 characters | 950 |
| 100 characters | 750 |

The table assumes ASCII names without commas, brackets, quotation marks or backslashes. Quotation marks, backslashes
and characters outside ASCII are escaped and count several times. The check assumes the longest possible numbers and
reasons, so it also refuses some runs that would have fitted. Version 0.1.1 had no such check: it accepted 1,000
scenarios, but could finish a run and then fail without saving anything.

A summary above 16 MiB may also hold at most 6,000,000 values, because values cost more memory than bytes do. The
reader counts every comma and opening bracket, also those in names. A few of them in every name can lower the totals
above: with 5 commas in each 10-character name, about 900 pairs fit. `simulate` checks this limit before it starts too.

Reading grows in proportion to the size. Measured on a 2-CPU Linux machine with Python 3.13:

| Summary | Size | Time to read and render | Peak memory |
| --- | ---: | ---: | ---: |
| 173 pairs, longest values, near the earlier limit of 16 MiB | 15.8 MiB | 0.8 s | 196 MiB |
| 1,001 pairs from a run with 2 replications | 77.9 MiB | 4.8 s | 776 MiB |
| 1,001 pairs, longest values | 91.2 MiB | 5.8 s | 859 MiB |

If the medians of many sets point in different directions, the advice for each reversal compares these sets with each
other. With 500 sets that added 6 to 14 seconds.

A file that is valid JSON but not a summary could need more than ten gigabytes of memory, because the reader collects
about 1.5 KB for every error, and one invalid object can cause more than ten. Run `report` only on bundles that you
trust.

## Time-zone rules are not recorded

`dependency_versions` in `manifest.json` and `model.json` leaves out `tzdata`. On most
systems the rules come from the operating system, so the version of the package would
suggest a source that was not used. If you want to compare runs later, note the versions of
the system's database and of `tzdata` yourself. `resolved-scenarios.json` holds the bounds
of the run in UTC, but duty, absences and weekly deployment times as declared, so it does
not show every effect of different rules. The rules also decide where the training weeks in
`model.json` begin and end. See
[where time-zone rules come from](calendars.md#where-time-zone-rules-come-from).

## Reading older artifacts

This rule covers the files that a later command reads: `model.json`,
`validation.json`, `replay-evidence.json` and the experiment bundle. Scenario and
assumption YAML files are inputs, not artifacts; [their own
rule](configuration.md#when-a-file-version-changes) says when their version
changes.

1. merge-carlo reads every such file that a released version wrote, from v0.1.1
   on. The file `tests/unit/fixtures/bundle-v0.1.1.json` holds a model, results
   and a validation written by that release from synthetic data. Never regenerate
   it.
2. `schema_version: 1` stays when you add an optional field, a metric name, a
   limitation code or a reason code, or make a required field optional. Removing
   or renaming a field, adding a required one, or changing a meaning, type or unit
   needs the next version, and the reader then accepts both. Only the number at the
   top of the JSON document changes; objects nested in it keep theirs.
   `manifest.json` takes its number from the `Evidence` contract.
3. The reader must accept a file without the new field. What absence means depends
   on the field:
   - A measurement was not recorded. Show it as `null` with the reason
     `not_recorded`, never as zero, and never recompute it from other fields.
   - An input was not used. A set without `effort_multiplier` ran with a factor of
     one, and a set without `origin_overrides` ran every origin with its shared
     values.
   - A label has the only meaning it could have had. A saved comparison that does
     not name its other side or its measure compares a scenario with the baseline
     of its own set, by merge count. Such a label is an optional field under rule
     2, not a changed meaning, because every older file still reads the same.
4. A new input that the user did not declare is left out of
   `resolved-scenarios.json` and `model-card.json`. This includes anything
   missing from the scenario file, so a run without the new input keeps the
   bytes of both files. There is one exception: a run with an assumptions file
   saves every field of each set, including fields added later. Save an
   undeclared field as its resolved neutral value, such as a factor of one, not
   as `null`. Only `abandonment` keeps `null`, which means none. A field is
   `assumptions_file` only if the user wrote that field itself; a value it
   inherits is `default`.
5. New measurements and labels are saved in every run, whether or not the user
   declared anything new.

Eleven changes show how to apply this:

- Overrides by origin: without an assumptions file, save nothing. With one,
  `origin_overrides` in `resolved-scenarios.json` holds the resolved probabilities
  and factor of all four origins in every set, and `model-card.json` marks each of
  them as declared or default. `summary.json` repeats only the values that differ from
  the shared ones, for the report.
- Declared comparisons: leave the list out of `resolved-scenarios.json` when the
  scenario file has none. In `summary.json`, always name both sides and the measure.
  `assumption` and `scenario` keep naming the first side, and `absolute`, `relative`
  and `more_merges` keep holding merge counts. Save other measures in a new optional
  field. The document stays at version 1.
- Merge queues: leave `merge_queue` out of a scenario in `resolved-scenarios.json`, and its
  provenance out of `model-card.json`, when the scenario declares none. In `summary.json`,
  always save the queue measures, with the reason `no_merge_queue` for a run without one.
  Older files lack them because their runs had no queue, so their report leaves out the
  queue tables.
- Integration policies: leave `integration` out of a scenario in `resolved-scenarios.json`, and its
  provenance out of `model-card.json`, when the scenario declares none. In `summary.json`, always save
  the integration measures. A run of pull requests has those per increment, and the reason
  `no_integration_policy` for those per batch.
- Review after integration and bypass for batches: leave `bypass` out of `integration` in
  `resolved-scenarios.json` when the scenario declares none. In `summary.json`, always save the measures,
  with a reason in a run that they do not apply to. Older files lack them because their batches all had
  blocking review. A trace leaves out `review_items` when there is no review after integration.
- Deployment pipelines: leave `pipeline` out of `integration` in `resolved-scenarios.json`, its provenance out of
  `model-card.json` and its log out of a trace when the scenario declares none. In `summary.json`, always save
  the measures, with the reason `no_pipeline`. Older files lack them because their runs ended at integration.
- Friction: leave `friction` out of `integration` in `resolved-scenarios.json`, its provenance out of `model-card.json` and
  its log out of a trace when the scenario declares none. In `summary.json`, always save the measures. Verification
  attempts exist in every run, and the others have a reason. Older files lack `curve_uses` because no run had a curve.
- Merge queue for batches: leave `merge_queue` out of `integration` in `resolved-scenarios.json` and its log out of a
  trace when the scenario declares none. In `summary.json`, the measures and settings of queues already exist, so only
  reason codes are new. The `unit` and `gate` of a run say what an entry is.
- Blocking review of batches: this adds measurements and no input, so only the metric rows and
  `batch_metrics.integration` change. In `summary.json`, always save the measures, with a reason in a run
  whose settings rule out blocking review of batches. Older files with blocking review of batches had such a
  queue but did not measure it, so their report shows `not_recorded`.
- Results at the deployment limit: `deployment_limit_reached` in `replication_counts` is a new count, saved in every
  run. Older files lack it. They were written when such a run was `engine_truncated` as a whole, so their report
  shows `not_recorded` for the count and still says that such a run has no result. No release wrote files with a
  pipeline, so no meaning of a released file changes.
- Calibrated pipeline durations: `model.json` has the new optional field `pipeline`, and possibly the parameters
  `pipeline.duration_seconds` and `trunk_check_elapsed`. `calibrate` always saves the field, with the reason
  `delivery_history_not_requested` if there is no delivery history, and the minimum in `calibration.json`. So new models
  differ from earlier ones of the same dataset and have another content hash, but give the same simulated numbers. An
  older model lacks the field and still loads. Only a scenario that asks for calibrated durations then fails, and says
  to calibrate again. If GitHub refused the deployments or trunk checks, the reason says so. These are new reason
  codes, so the model stays at version 1.
  `duration_seconds: calibrated` is a new allowed value in the scenario file, which stays at version 1. Leave
  `calibrated_pipeline_values` out of `model-card.json` when no scenario asks for it.

The v0.1.1 test in `tests/unit/experiment_test.py` checks this for a run without new
inputs, and checks that every measurement v0.1.1 saved still has the same value. Its
file covers the structure, not every value that release could write. When you narrow
the values a reader accepts, check them against the v0.1.1 contracts yourself.

Older versions of merge-carlo are not expected to read newer artifacts. Their
strict readers reject fields they do not know.

## When the model version changes

`model_version` names the simulated behavior, not the file format. Change it when
the same model, inputs and seed would give any pull request a different history:
another event, time, reviewer or draw. Do not change it for a new measurement of
the same history, or for an optional input that reproduces the old history when it
is absent or neutral. Assumption sets, `effort_multiplier`, `origin_overrides`, a
merge queue policy, an integration policy, its gate, a pipeline and friction are such inputs, so the version stays
`fifo-v0.1`. Correcting an optional input that no release has shipped does not change it either. It is set once, as
`MODEL_VERSION` in `src/merge_carlo/artifacts.py`.

After a change, saved bundles keep the version they were written with and `report`
still renders them. `simulate` rejects a model from another version, so calibrate
again. `report` refuses to combine results and a validation from different versions.
`validate` does not check the version yet: it replays old evidence with the current
engine under the old name. The first change of `MODEL_VERSION` must make it reject
other versions.

## Publication

Publication is a single-writer local operation. A sibling temporary directory
holds the complete bundle before a rename exposes it. The destination must be
absent or empty; files and symlinks are rejected.

`simulate --overwrite`, or `overwrite=True` in Python, also replaces an existing
experiment bundle: a directory with exactly the nine files listed above, all
regular files. Their content is not checked, so a bundle from an earlier release,
one with a report rendered again and one with a damaged file can all be replaced.
Everything else is refused before the simulation, and the directory stays as it is:

| The directory holds | What to do |
| --- | --- |
| Anything else, such as your notes, a subdirectory or a link, with or without a bundle | Choose another directory, or move everything elsewhere that is not one of the nine files |
| Only some of the nine files | Choose another directory, or move these files elsewhere. merge-carlo never publishes part of a bundle, and a lone `report.md` can be your own or one that `report` wrote |

Overwrite first moves the old directory aside and checks it again, because files
can appear during a long simulation. If the check or the publication fails, the
old directory gets its name back, and the new results are discarded. After a
successful publication, the nine old files are deleted by name, and nothing else.
A complete bundle that another run published meanwhile is replaced too, and so is
a change to one of the nine files. If only deleting the old files fails, the command
exits 2 with the new bundle in place, and the rest of the old one stays under the
sibling `-previous` name.

Readers can see a brief missing-directory interval during overwrite, but never
partially written files. If the process crashes in that interval, or another program
takes the name in it, the old bundle stays under the sibling `-previous` name for
recovery. This is not a concurrent writer protocol or a power-loss durability
guarantee.

### Where `report` can write

`report` never writes the report over one of its input files, with or without `--overwrite`. It exits
with code 2 and changes nothing if `--out` is one of these:

- The `--validation` file.
- Any of the nine bundle files listed above except `report.md`, even if it is missing. A report
  under its name would look like damaged results.

It compares the files, so it also refuses another spelling of the path, a link and, where the file
system ignores case, different upper and lower case. The Python function `experiment.report` has
the same check. Any other name works, also inside the bundle, such as `<bundle>/second-report.md`.
`simulate --overwrite` then refuses the bundle until you move that file elsewhere.

### Rendering a report into its bundle

`report --out <bundle>/report.md --overwrite` replaces `report.md` and `manifest.json`,
which holds the hash of the report, and touches nothing else. Your own files,
subdirectories and links in the bundle stay as they are, also those that appear while
the command runs. If `report.md` or `manifest.json` is itself a link or a special file,
the command refuses, so it never writes to the target of a link.
A `report.md` that another program writes meanwhile is replaced too; without `--overwrite`,
it is kept and the command refuses. Without `--overwrite`, the filesystem must support hard
links; if it does not, use `--overwrite`.

Both new files are complete in a temporary directory beside the bundle before the first
rename, and the manifest is replaced last. What you find after the command stops early
depends on how it stopped:

| The command stops because of | The bundle holds |
| --- | --- |
| An error or Ctrl+C | The old report and the old manifest, or both new files if the manifest was already replaced. If restoring the old report fails too, or you interrupt it again, the next row applies |
| A killed process or a crash | Usually one of these pairs. In the instant between the renames, `report.md` can be missing, or new while the manifest is old. Run the command again with `--overwrite` to repair both. The old report is `previous-report.md` in the sibling directory whose name starts with `.<bundle>-report-` |

A killed process, or an interrupt at the wrong moment, can leave that sibling directory
behind; delete it when you no longer need it. Do not run another `report` or
`simulate --overwrite` on the same bundle at the same time, because the bundle could end
up with files of one run and the manifest of the other.
