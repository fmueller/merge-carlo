# Held-out descriptive validation

`merge-carlo validate` applies configurable engineering gates to a prepared,
offline replay-evidence file. It does not fetch data, fit parameters, tune a
model, or rerun reporting artifacts. The producer fixes the model and
chronological split without using held-out outcomes, and supplies only attributes
known when each arrival occurred. `validate` then replays those arrivals.

The usual way to get the file is [`prepare-validation`](#prepare-evidence-from-a-collected-dataset). One
that you write yourself must follow the [evidence contract](#evidence-contract). With `--strict`, a failed
gate exits 4 instead of 0.

## Prepare evidence from a collected dataset

`merge-carlo prepare-validation` splits one dataset from `collect` at an explicit
cutoff, calibrates on the earlier part, and writes the replay evidence. It is
offline and needs no `GITHUB_TOKEN`, but it does need the private workspace key
used for the collection. The [calibration guide](calibration.md#with-held-out-validation) has the
commands, from the dataset to a report with the validation, and the
[input files](calibration.md#prepare-the-input-files).

The reviewer file is a JSON array of [dataset pseudonyms](calibration.md#human-reviewers)
that you declare human.
The assumptions file holds the [active review effort](calibration.md#active-review-effort) for every
work origin; the command never derives it from elapsed review delay. As in
`simulate`, only the `human` effort drives the replay, sampled once per pull
request and replication from the whole declared distribution. Reviewer duty, seed
and replications come from the `execution` section of the
[scenario file](configuration.md), which must declare calendars and reviewers;
its interventions and comparisons are ignored.

The scenario file must still be valid, including the parts that are ignored. The command
checks [local times that a clock change skips or repeats](calendars.md) only under
`execution`: the start and end of the run and its warm-up, reviewers' duty windows that
overlap the validation interval, and every dated absence. It accepts such a time in a
scenario's own calendar, absence or pipeline. Only `simulate` uses these: it refuses every
such absence, and such a duty or pipeline time on a date of its run.

The replay tests the simulator under those declared inputs: arrivals, human
effort and duty, with no change requests, verification or coordination time. No
fitted quantity, such as an arrival template or requested-change prevalence,
drives it. Declarations made today are made with hindsight, so fix them before
looking at held-out results.

The output directory contains:

- `replay-evidence.json`, the input for `validate`, with content hashes of the
  dataset, calibrated model, replay model with duty, and arrivals;
- `model/`, the calibrated `model.json`, `calibration.json` and `model-card.md`;
- `preparation.json`, the split, lineage, and per-interval counts of readiness
  basis, work origin and excluded pull requests.

`validate` rejects evidence whose replay model, duty or arrivals differ from the
hashes it declares. Observed outcomes, benchmark records, thresholds and seed have
no such binding. The hashes catch accidental drift, not deliberate edits.

To combine the validation with an experiment, simulate `out/prepared/model/model.json`.
`report` rejects results from any other model, including one calibrated separately
from the same dataset.

Treat the output like the dataset: it contains pull-request IDs, actor pseudonyms
and the reviewer names from your scenario file.

### Split semantics

The fitting interval is `[analysis start, cutoff)` and the validation interval is
`[cutoff, analysis end)`, both taken from the collection. An event exactly at the
cutoff belongs to validation. Collect datasets made with version 0.1.1 or earlier
again first: they lack conversions to draft and the original decisions of dismissed
reviews, which the command cannot detect.

A dataset is usually collected after both intervals. The command rebuilds what
source event times prove was known at the cutoff: creation, submission, merge,
closure and readiness times before it. It then drops what the dataset cannot date
or does not retain:

- Sizes, head commits and draft state never enter fitting. Draft state is dropped
  even for a pull request that was never updated, because remaining untouched is
  an outcome seen after the cutoff. Readiness is therefore an observed
  `ready_for_review` event, the declared `created_at_proxy`, or unknown.
- Coverage counts and evidence flags describe only the fitting interval.
- An approval or change request dismissed before the cutoff keeps its submission time
  as a completed review, but its withdrawn decision leaves requested-change prevalence.
  One dismissed at or after the cutoff keeps its decision, if the collection knows it. See
  [dismissed reviews](feature-builder.md#dismissed-reviews).

If the fitting interval holds no usable pull request, the command exits with code 2 and
writes nothing. The Python function `prepare_holdout` raises a `ValueError` instead. Usable means
what it means for `calibrate`: at the cutoff, readiness and author are known, and the pull
request was neither reopened nor taken through a repeated draft cycle. Work closed before
the analysis start and reopened only at or after the cutoff is neither usable nor counted.
The message counts
the pull requests that became ready in the interval, or were created in it with unknown
readiness, and their lifecycle exclusions. A missing author is not one of these. `calibrate`
also counts older pull requests, so its numbers can be higher, and it can still accept a
dataset whose only usable ones became ready before the analysis start. One usable pull
request passes this check, but the model is then `exploratory_only`. At least one pull
request in the interval must also have seven days of follow-up before the cutoff.

The command also exits with code 2 if the model would exceed the [size
limits](calibration.md#size-limits-of-a-model) of `simulate`, or if `replay-evidence.json` would exceed the 16 MiB
that `validate` reads. It then publishes neither model nor evidence. If the evidence is too large, the message gives
its size and the limit; collect a shorter interval, because an earlier cutoff saves little.

A later account deletion can still reach the fit, because a collection keeps only its
result. It can leave a pull request without an author, or a review without a reviewer,
which removes it from fitting, benchmark and arrivals.

Replay arrivals carry only ID, author, declared origin and readiness time.
Reopened pull requests and repeated draft cycles stay in the arrivals and the
delay benchmark, since excluding them would select arrivals by their future; the
calibrated arrival templates still exclude them. Some work that only a late
reopening brought into the dataset is an exception, described below. A pull request converted to draft
before its first ready event was opened ready, so its readiness falls back to the
declared policy instead of that later event. Pull requests with unknown readiness,
no author, or a completion before readiness are excluded and counted.

No fitted pull request is replayed. Under `created_at_proxy`, a draft created in
the fitting interval and first marked ready after the cutoff is already fitted
at its creation time, since nothing earlier shows otherwise. It is dropped from
the held-out arrivals and outcomes, and counted as `already_fitted` in
`preparation.json`. Under `strict`, such a draft has unknown readiness at the
cutoff, so it is not fitted and is a valid held-out arrival.

Under `strict`, every pull request opened ready has unknown readiness, so the
replay sees only part of the load. When more than a fifth of the validation
interval has unknown readiness, no author, or was already fitted, `validate`
reports `insufficient_evidence` with the flag `excessive_unplaced_arrivals`. The
report states the number at any share. The evidence threshold
`max_unplaced_fraction` sets that limit.

Two groups are not counted anywhere: work that was ready, or created with unknown
readiness, before the analysis start and completed before the cutoff; and work whose
latest close precedes the analysis start, which the collector does not keep. Some work
with a late reopening is not counted either.

The collector does keep work whose last close before the analysis start was followed by a
reopening. When that reopening came:

- At or after the cutoff, nothing known at the cutoff would have brought the work into the
  dataset. It is left out of the model, the delay benchmark, the fitting counts and the
  evidence flags, as in [`calibrate`](feature-builder.md#datasets-collected-after-the-cutoff).
  With an earlier reopening, work whose readiness falls in the fitting interval stays in
  its counts as a `reopened` exclusion.
- At or after the analysis end, the work is left out of the validation counts for the same
  reason. A missing author would otherwise make it an unplaced arrival.
- Within the validation interval, work first marked ready in that interval is treated like
  any other arrival, even if it was still closed at that moment. Such an arrival does depend
  on a later reopening, but leaving it out would select arrivals by their future. If the work
  was ready before the cutoff, it is neither an arrival nor initial backlog.

The initial backlog and the drafts at the cutoff do not depend on a later reopening. They
hold only work that was open at the cutoff, which the collector keeps whatever happens to
it afterwards.

Under `created_at_proxy`, a draft that was not marked ready before the analysis end
is replayed as if it were ready at creation. That lowers the observed shares, and
is part of what the proxy assumes.

Observed outcomes use the replay's population, deadlines and half-open horizon.
Reviews after merge or closure are not first reviews. Weekly merges count only
arrivals from the validation interval, because the replay starts empty; earlier
work still open and not in draft at the cutoff is the observed initial backlog.
Open drafts at that moment are counted as `drafts_at_cutoff` in
`preparation.json`. The simulated backlog is always zero, so more open work than
the tolerance (five by default) fails that gate. Open pull requests whose
readiness or author is unknown are reported beside it. If they could change the
backlog gate, that gate is not evaluated and the flag
`undetermined_initial_backlog` is set. The result is then
`insufficient_evidence`, unless another gate fails.

The command writes nothing and exits 3 if any pull-request, review or lifecycle
collection is incomplete, and says so if GitHub refused it; `merge-carlo inspect` [names what is
missing and what to do](cohort-collection.md#when-a-collection-is-incomplete). It exits 2 if either interval has no arrival with
seven days of follow-up, or if any stored pull request has an `observed_at`
before the validation interval ended. Choose an analysis end that is over before collection
starts: GitHub pages are read over time, not as one snapshot.

Preparation always writes `in_sample_diagnostic: false`. The in-sample diagnostic
remains an explicit choice in hand-prepared evidence and keeps its own label.

## Evidence contract

The input is JSON with `schema_version: 1`. It records dataset identity, fitting
start and frozen training cutoff, half-open validation bounds, observed outcomes,
the frozen FIFO parameters with either constant `service_seconds` or a
`review_effort` distribution, exact held-out arrivals, reviewer duty, seed,
replication count, thresholds, and joint historical review-delay and completion
observations for the elapsed-delay benchmark. The command runs the arrivals
through the existing FIFO engine; pre-aggregated simulated shares are not
accepted. The arrival contract contains only ID, author ID, declared work origin,
and readiness timestamp, so no future outcome attribute can enter the replay.
Each benchmark record includes its historical readiness and observed-through
timestamps. Its full observation interval must lie inside the fitting interval,
end no later than the frozen training cutoff, and provide at least seven days of
follow-up. Review and completion delays must fall inside that interval, and a
review cannot occur after the recorded merge or closure.

Unknown keys, scalar type coercions, naive timestamps, invalid counts, non-finite
values, and malformed probabilities are rejected. This includes a number in a time field, also a
quoted one such as `"1782864000"`: write a date and time with an offset. A validation interval starting
before the training cutoff is rejected unless `in_sample_diagnostic` is
explicitly true; such a result is labeled as an in-sample diagnostic rather than
held-out evidence. All times must be within the years 1 to 9999 in UTC, and at least one
day in the model's time zone must follow the validation interval. Otherwise `validate`
exits with code 2 and names the fields to check.

**Set each key only once in an object**, also if both values are equal. Otherwise `validate`
exits with code 2 and writes nothing. The message names the file, and the key if the contract
knows it. It shows no unknown key and no value, because evidence holds pseudonyms and
pull-request IDs:

```text
Cannot validate: --input: invalid validation evidence replay-evidence.json: the key thresholds is set twice in one object; delete one.
```

**Evidence that you wrote for version 0.1.1 may need a change.** That version used only the last
value, without a message. Delete the one you did not mean. If you meant an earlier one, the old
result used the wrong value, so use the new result instead. Files from `prepare-validation`
never set a key twice.

The four historical descriptive comparisons are:

- mature-cohort reviewed-within-48-hours share;
- mature-cohort merged-within-seven-days share;
- median first-review elapsed seconds among completed first reviews; and
- weekly merge counts.

The output also gates the absolute difference between observed and simulated
initial backlog. If that discrepancy exceeds its tolerance, absolute backlog
forecasting is not supported. `validation.json` and `report.md` retain the exact
observed and simulated point estimates, observed and per-replication cohort
sizes, variability intervals, absolute errors, tolerances, and gate decisions.
The frozen model/capacity content and exact arrival list have separate canonical
SHA-256 bindings in the result and report. The model binding is required for
experiment reports; the all-zero default is an unbound sentinel and is rejected.
It binds the frozen replay model and reviewer duty, not the calibrated source
model artifact. Report lineage therefore joins it to simulation results through
the shared model version and dataset content hash, and through the calibrated
source model's own hash when the evidence declares one, as prepared evidence does.

The same report also shows an elapsed-delay resampling benchmark beside the
mechanistic FIFO description for all four historical comparisons. Each
replication samples joint historical records onto the exact held-out arrivals,
then applies the same 48-hour and seven-day mature cohorts, completion-conditioned
first-review metric, validation horizon, and local-week accounting. The sampled
records retain `merged`, `closed_without_merge`, and `not_completed` outcomes;
the per-replication category counts and source content hash are persisted.
Those categories describe the sampled source records, not simulated in-window
completions. Review completions and merges at or beyond the half-open validation
end are censored: they supply neither review-latency samples nor service-level
successes. Service-level deadlines remain inclusive when strictly inside the
observation interval.

This benchmark adds no capacity queue and must not be used to model an
intervention: it reuses observed elapsed delays, which include queueing and other
wall-clock effects rather than active review effort. The report always names the
description with lower point-estimate absolute error for each metric, including
when the elapsed-delay reference describes the held-out baseline better than the
mechanistic model. Both replication intervals remain visible; the label is not an
inferential claim that the difference is statistically distinguishable.

## Fit diagnostics

Validation and combined experiment reports include one deterministic `Fit
diagnostics` section. It retains the `held_out` versus `in_sample_diagnostic`
protocol, evidence flags, observed and simulated gate estimates with cohort
sizes, the elapsed-delay benchmark comparison, and the observed/simulated
initialization discrepancy. A failed descriptive gate is shown as a fit
discrepancy, not as an engine diagnosis or a productivity, safety, defect, or
policy conclusion.

The section names workflow semantics that the replay does not model (multiple required
approvals, reviewer routing, merge queues, and full branch protection) as
structural-fit limitations to investigate. They are not measured causes, and
the report does not silently treat them as favorable zero behavior. This describes the
historical replay, which never uses a merge queue or an integration policy, even when a scenario
in the same report declares one.

Too few mature pull requests, too few replay replications, no simulated
first-review completions, or too many unplaced arrivals produces
`insufficient_evidence`, never pass or fail. An undetermined initial backlog rules
out a pass, but not a failure of another gate.
A failed exploratory run still writes its artifacts and exits zero with a
warning. `--strict` changes only a `fail` exit to code 4; insufficient evidence
remains an explicit non-verdict.

**`validate` can take long on a large file.** One measured replay of 85,000 pull requests took about 10 minutes with
one replication and 40 full-time reviewers. With one reviewer for eight hours a week, it had not ended after 14
minutes. Most repositories are much smaller. Try a large file with one replication first.

This result is historical descriptive validation only. It does not establish
causal or intervention validity, productivity gain, policy safety, or safe
auto-approval. No parameter is automatically tuned against the held-out set.
