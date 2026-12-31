# Limitations

merge-carlo produces conditional simulated outcomes. This file records what it
cannot establish. Keep it current as milestones land; every generated report
must be readable alongside it.

## GitHub ingestion

[`collect`](cohort-collection.md) does not read GitHub at one point in time, and later
snapshots cannot establish earlier draft, size or review state. The conservative
historical reader excludes such snapshots. [Optional CI checks](cohort-collection.md#ci-checks) cover only the last known
head commit. They show neither which attempt a result came from nor whether GitHub
deleted earlier checks, so they give no first-attempt failure rate. [Merge queue
history](cohort-collection.md#merge-queue-history) states few removal reasons and finds only
the last merge group of each queue attempt, and only if GitHub Actions checked it. Turning
its durations into a simulation assumption is unsupported. [Delivery
history](cohort-collection.md#delivery-history) covers only deployments reported to GitHub and
environments you declare. GitHub deletes all but the current status of a deployment after 90
days. A deployment counts as a retry only if the statuses show that the attempt before it failed. A
rollback is recognized only if an earlier commit is deployed again, and the commits of a
direct push are not counted. Only the present default branch is read. GitHub states neither
conflict work nor the review tool. The only simulation input that calibration derives from this
history is [how long an attempt takes](calibration.md#deployment-pipeline), and no failure or flake rate.
The store persists extraction manifests and allowlisted observations with
workspace-scoped actor pseudonyms and [check codes](projected-store.md#check-codes).
API-version metadata accompanies every transport result for the extraction writer. Raw
responses must not be stored as datasets. Conditional `304` results require a caller-held prior
representation. Collection limits and failures are explicit, not evidence of
complete history. Automated tests use synthetic responses, and some parts were [tested only with
these](cohort-collection.md#verification-status).

## Release evidence status

**No held-out validation has passed.** The one run with the current preparation, on the public repository
`helm/helm`, failed four of five gates. The model is therefore not validated for Helm or for any team;
the [case study](research/merge-carlo-helm-findings.md) has the numbers. No private repository or real
team has been collected or calibrated, and version 0.1.1 claims no live run at all; see
[implementation status](implementation-status.md#limited-or-unverified). The release mutation gate result is recorded in the mutation policy;
a passing floor is test-efficacy evidence for discovered functions only, not a
release readiness or model validity claim. Mutation scores cover only the
functions mutmut instruments. Decorated validators, CLI command bodies, and
`@property` methods remain omitted. Current scores include dataclass methods;
the historical mutmut 3.7.0 scores do not, so the two cannot be compared (see the
[mutation policy](mutation-policy.md)). The
[performance benchmark](performance.md) records one synthetic workload on one
machine and supports no universal runtime, memory, or scalability claim. Summary
statistics retain per-replication metric scalars, so memory grows with the
replication count even though rows stream.

## What the model is

The simulated system begins when a change is **ready for review**. A pull request
ends at merge, close-without-merge, or the observation horizon. In a scenario with
an [integration policy](configuration.md#compare-integration-policies), review can also
come after integration, and with a
[deployment pipeline](configuration.md#add-a-deployment-pipeline) the work is followed to
production. Task discovery and coding are outside the boundary, and so is what
happens in production. merge-carlo therefore tests what an assumed workload
means for review and delivery. It is not a simulator of the whole software
development life cycle. It does not estimate coding-time savings or the number
of valuable tasks a team completes.

## Identifiability

Observed elapsed review time decomposes into eligibility and coordination delay,
calendar delay, queue waiting, active review service, and other unobserved
delay. Nothing in GitHub metadata separates those components. The decomposition
is a modeling assumption, and active review effort is a **declared assumption**,
never an inference from elapsed latency.

Different combinations of effort, staffing, and coordination delay reproduce
similar latencies. merge-carlo deliberately has no optimizer that picks one of
them.

## Calibration

Calibration, from Python or the command line, constructs an empirically informed model from a
frozen feature set and explicitly supplied assumptions. It does not fit active
review effort to historical latency. Constant, median-and-log-sigma lognormal,
and empirical effort distributions remain operator assumptions, including when
an empirical list is hand-entered. Evidence flags and an `exploratory_only`
label qualify weak support; clearing those flags is not held-out validation or
intervention validation. Held-out descriptive validation consumes a prepared
offline replay-evidence contract; it does not fit or tune parameters, establish
intervention validity, or turn a historical gate into an auto-approval claim.

Preparing that evidence, or calibrating a dataset in which an earlier pull request
or its reviews were observed after the training cutoff, reconstructs the past from
dated events only. Size, head commit and draft state are then unavailable. Deleted
accounts cannot be restored. Without a usable pull request to fit, both refuse such a
dataset. One passes this check, and only the evidence flags then say how weak the
model is. The human-reviewer roster and
work-origin declarations are operator statements made with hindsight. See [datasets
collected after the cutoff](feature-builder.md#datasets-collected-after-the-cutoff)
and [split semantics](validation.md#split-semantics).

## Workflow class

The implemented deterministic `simulation.engine.run_fifo` slice accepts fresh
READY proposals and either a declared constant service duration or one sampled
duration per proposal (at least one second, rounded up). Readiness is elapsed
seconds from a supplied UTC span's start.
Reviewers supply sorted, disjoint UTC duty intervals, normally materialized by
`DutyCalendar`. Inputs are not mutated and output ordering is stable by ID.
`RevisionLoops` supplies assumed constant elapsed verification and author-response
delays, a verification-failure probability, and separate first/repeat review
requested-change probabilities. These are assumptions, not observed effort.
Verification runs concurrently without a runner queue and outside reviewer duty.
Failures and requested changes cause an author response, a new revision and a
new verification gate. Defaults preserve instant verification and approval;
an approved pull request merges, or enters a declared [merge queue](#merge-queue),
after the assumed `coordination_seconds` delay (zero by default), outside reviewer
duty and without holding a reviewer. This slice rejects prior state and
caller-supplied abandonment deadlines.

`Abandonment(probability, elapsed_seconds)` declares an assumed probability of
having a deadline and a nonempty empirical distribution of finite positive
elapsed seconds, sampled with equal weight (a singleton is constant). At entry,
each admitted proposal draws once using its ID and purposes
`abandonment-occurrence` and `abandonment-duration`, independent of revision and
review draws. Duration is added to readiness, not review start; revisions never
reset it. No configuration means no deadlines. These are exogenous assumptions,
not observed effort or a fitted behavioral response to congestion. A deadline
cancels queued, verification, author-response, and review work; it releases even
off-duty review occupancy and retains only consumed active service. A later
deadline cannot change an achieved merge.

Inclusive per-proposal limits bound review visits and verification attempts
across all revisions (both default to 100). Attempting further work stops the
whole replication with `engine_truncated`, retaining diagnostic state and
consumed service, without inventing abandonment or horizon censoring.
`summarize_replications` excludes the entire truncated run, including earlier
merges, exposes `engine_truncated_count`, marks the comparison incomplete and
disables policy ranking. With no usable replications its outcome counts are
`None`, not zero. Its pooled merge/closed-without-merge/unresolved counts are a Python API primitive.
Experiment artifacts carry the same gate comparison-wide: `summary.json` and the
report expose requested, usable and engine-truncated counts per
assumption/scenario, and any truncation marks the whole comparison incomplete. So does a replication at the
[deployment limit](#deployment-pipeline), which stays usable without its pipeline measures
(see [artifacts](artifacts.md)). Passing this truncation gate alone does not justify ranking.

The run is half-open: arrivals at or beyond the horizon are excluded and a
completion exactly at the horizon is censored, with all preceding active
service retained. Equal-time processing accounts service first, then censors
at the horizon, otherwise abandons due proposals before completing reviews,
admits arrivals, and dispatches
in reviewer-ID order after settling due verification and author-response events
(including zero-delay chains, in stable proposal order). Shift-end completions
before the horizon may merge.
Interrupted reviews remain assigned across off-duty gaps. A proposal with no
non-author reviewer having duty after its readiness carries a
`no_eligible_reviewer:<pr_id>` limitation; it is not silently self-reviewed.
Boundary records contain cumulative arrivals, merges, closed-without-merge,
in-progress and unresolved counts; closed outcomes balance the conservation
ledger rather than disappearing from reporting. Reviewer accounting separates
active seconds from clipped duty seconds.
Internal event arithmetic is exact; public times and durations remain floats.
If an event's time rounds to the horizon in the trace, the engine censors it.
Even the nearest representable time before the horizon remains in the run.
The runner remains a Python API, while the persisted `simulate` and `report`
commands resolve and render its versioned artifacts without network access.

To check the cutoff by hand, take three synthetic pull requests ready at 0.3 s.
After 0.7 s of concurrent verification, all three queue at 1 s. One reviewer
works continuously for 10 s per review, with immediate merges. The scheduled
completions are 11, 21 and 31 s. At a 21 s cutoff, the second review consumes
all 10 s but its completion falls outside the run. The third never starts.
At 22 s, the second has merged and the third has consumed 1 s. In both runs
the waits total 0 + 10 + 20 = 30 PR-seconds, so the time-average queue lengths
are 30/21 and 30/22. Reproduce both comparisons from a checkout with
`uv run pytest -q tests/unit/simulation/metrics_test.py::test_saturated_fifo_cutoff`.

A pull-request run models a **CI-before-review, one-required-review** workflow with a
single central FIFO queue and an optional [merge queue](#merge-queue). A scenario with an
[integration policy](#integration-policies) instead takes batches of work to trunk, with review before
integration, after it or not at all, and optionally [to production](#deployment-pipeline). Neither reproduces
repositories that review in parallel with CI, require several approvals, route by CODEOWNERS, or share
review capacity across repositories. The model is not an emulation of GitHub branch protection.

### What no run models

- **Trunk breakage.** The model leaves out the main benefit of a merge queue, and the risk of a gate
  without one.
- **Work after a finding.** A finding of a review after integration is counted, but its remediation costs
  nothing.
- **Runner capacity.** Checks, queue builds and deployments take time but never wait for a runner.
  Only the declared build slots limit the builds of a queue.
- **Rollback, staged rollouts and several deployment environments.** A failed deployment only waits for
  its fix-forward delay.
- **Feature activation.** Deployed work has reached production, which does not mean that users have it.
- **Batched, paired or mixed review policies**, and declared profiles of professional workflows.
- **Coding time, task selection and the work in progress of developers.**

Reopened pull requests and repeated draft/ready lifecycles are excluded from the
mechanistic-fit cohort unless their lifecycle is unambiguous; they remain in
dataset totals with the excluded fraction shown. Held-out replay arrivals and
their delay benchmark keep them, because dropping them would select by outcome. Both
still leave out work that closed before it became ready and was not reopened before the
end of its interval. See [split semantics](validation.md#split-semantics).

## Attribution

A bot account is not an AI coding agent, and a human account can submit
AI-assisted work. `unknown` origin is a valid result, not a value to guess from
pull-request size or writing style. There is no AI-authorship classifier and no
estimate of the fraction of AI-written code. A count of AI-authored pull
requests measures neither business value nor developer productivity.

## Quality signals

`inspect --quality-signals` [describes signals](quality-signals.md) in six separate evidence tiers. It
estimates no defect rate, escape rate, risk or safety, and `defect_escape_rate`, `security_risk_change` and
`policy_safety` stay `null`.

- merge-carlo cannot check your file. A wrong link, a missed signal or a finding that you list as a
  confirmed defect goes unnoticed.
- The counts are too low when signals have no link, are found after the window, or were missed.
- Failed checks come only from the last known head commit and may be flaky or caused by infrastructure. A success
  may follow failures that nobody recorded.
- Size, complexity, tests and task type are not taken into account. A difference between work origins therefore
  does not show that the origin caused it.
- No simulation, calibration or validation uses these signals.

## Censoring and selection

Pull requests still open at the horizon are right-censored. A
closed-without-merge pull request is a competing outcome, not a missing merge.
Latency summaries are completion-conditioned and are reported together with
fixed-horizon completion shares, unresolved work, abandonment, and queue
metrics — never a scenario ranking by median latency among the few pull requests
that finished.

## Uncertainty

`simulation.runner.run_experiment(Experiment(...))` returns a one-shot iterator
of paired rows. Each row identifies assumption set, replication, and scenario,
with its matching baseline and measurement-window merge delta. Named assumption
sets declare assumed effort and an optional effort multiplier, revision loops, overrides by origin,
abandonment and coordination;
scenario fields declare demand transforms, calendars, absences, bypass, a merge queue and
an integration policy.
Baseline is implicit. Immutable tuple inputs and stable IDs preserve common
random draws; draws are generated on demand rather than stored in a global RNG.
Warm-up and measurement run continuously from empty over the materialized UTC
bounds, and merges are counted in the half-open measurement window, including
carry-in work. Warm-up is not a steady-state guarantee.

Consume the stream to exhaustion before using its `summaries`, keyed separately
by `(assumption, scenario)`. These are valid-run merge totals and truncation
counts, not pooled latency distributions. A truncated side makes the paired
delta `None`; no valid runs gives a `None` total. `deployment_limit_count` counts the valid runs that
reached the deployment limit. `comparison_incomplete` remains true for partial consumption, any truncation
or any run at the deployment limit. There is no policy-ranking API.
Baseline-only experiments emit self-pairs. Default rows contain no PR-level
diagnostics; `trace_replications=(0,)` opts into baseline/scenario FIFO results
for replication zero, including final PR states and event-boundary accounting.
These diagnostics are not a full per-transition event log. The runner retains
only bounded current-run state and count summaries, unless the consumer chooses
to accumulate rows. Measurement dictionaries are included on each valid row.
A run with an [integration policy](#integration-measures) differs: it has `batch_metrics`
instead of `metrics`, no merges and so no merge delta or total, and its diagnostics are an
`IntegrationResult`.
The [artifact API](artifacts.md) streams rows and sampled diagnostics, retains
only scalar values for exact summary quantiles, and renders saved summaries
without simulation or network access. The persisted report command uses the same
artifact-only reader.

### Measurement dictionary

`simulation.metrics.MetricWindow(start, end, fixed_horizon_seconds,
backlog_threshold)` enables `run_fifo(..., measurement=...)` accounting.
Times are elapsed seconds; the end must equal the simulation horizon. The
runner enables it automatically using the run bounds, with configurable
`Experiment.fixed_horizon_seconds` (default 86400 elapsed seconds) and
`backlog_threshold` (default 0 queued PRs). These are declared analysis choices,
not learned service targets or safe thresholds.

`result.metrics` and each runner side's `.metrics` contain `all_work` and
`new_ready` dictionaries, and [`review_service`](#work-balance-and-reviewer-service).
A truncated run has none of them (`None`, explained by `engine_truncated`), even if it
merged earlier work. A run with an integration policy has `None` in `.metrics` too, and
`batch_metrics` instead. No full transition trace is needed. Definitions are:

- All-work covers carry-in plus arrivals in `[start, end)`; work resolved
  before start is excluded. New-ready covers only arrivals in that window.
  Boundary WIP is measured immediately before events at each boundary.
  Horizon censoring preserves end WIP, not a synthetic abandonment.
- Arrivals, merges, abandonments and requested changes count window events.
  End WIP = start WIP + arrivals − merges − abandonments at both levels.
- Queue peak uses settled queue occupancy (after same-time dispatch), excluding
  in-service and off-duty assigned reviews. Time-average queue length is the
  exact piecewise-constant occupancy integral divided by window duration, not
  a sample average. `queue_wait_seconds` is that integral in PR-seconds,
  including unfinished queue waits, clipped to the window. Backlog exceedance
  is a run-level 0/1 event: queue peak strictly exceeds the declared threshold.
- First-review latency is readiness to first human-review **start**, conditioned
  on that first review completing in the window. An interrupted, never-completed
  review supplies no latency sample. Ready-to-merge latency is readiness to merge
  for window merges. Both expose median and p95 with linear interpolation;
  absence gives `None` with `no_completed_reviews` or `no_merges`.
  Held-out validation instead compares readiness to the first completed human
  approval or changes-requested decision, matching observed submitted reviews.
  Unfinished visits supply no validation latency or completion; a completed
  requested-change decision counts even when the PR has not merged. Validation
  includes decisions at the 48-hour deadline, but excludes events at its
  half-open replay horizon.
- Fixed-horizon reviewed/merged shares use each selected PR's readiness plus
  the declared horizon. A deadline at or beyond end is excluded regardless of
  early success; success is completion at or before the deadline. Reviewed
  requires completed human review, never bypass. Total, eligible and excluded
  counts accompany each share. Operational carry-in can have pre-window review
  completion; the new-ready cohort avoids this survivor-conditioned population.
- Unresolved share divides end WIP by the selected population. Empty populations
  and empty horizon-eligible sets give `None` with `no_eligible_cohort`.
- Utilization divides window-clipped active service by window-clipped declared
  reviewer duty, excluding off-duty elapsed time. New-ready utilization uses
  only that cohort's service but the same system capacity denominator. No duty
  gives `None` with `no_declared_review_capacity`; idle declared capacity gives
  zero. Unreviewed merges have no human-review start.

### Review clocks and open work

Both populations also report these measures. Medians and p95s use linear
interpolation, and all times are elapsed seconds unless stated.

- `first_decision_*` is readiness to the first completed human decision, an approval
  or requested changes, for decisions in the window. It covers the same pull requests
  as `first_review_*`; `first_decisions` is the sample size of both. Neither is the
  time to a first human comment.
- `reviewed_merges` counts merges in the window after human review.
  `reviewed_merge_*` is their readiness to merge, split at the first review start
  into `ready_to_first_review_*` and `first_review_to_merge_*`. The two parts add up
  for each pull request, but their quantiles need not. Bypassed merges have no review
  start: `unreviewed_merges` counts them, and only `ready_to_merge_*` includes them.
- The same reviewed merges supply per-pull-request totals from readiness to merge,
  including any part before the window:
  - `initial_verification_*`: checks before the first review, including repeated ones.
  - `first_queue_wait_*` and `repeat_queue_wait_*`: waiting for the first visit, and
    for all later ones. One visit gives a repeat wait of zero, which counts.
  - `active_review_*`: reviewer service consumed, without off-duty time.
  - `review_visits_*`: completed visits, a count.
  - `author_response_*`: fixes after failed checks, requested changes, and merge queue
    failures and conflicts. Fixes for checks that fail before the first review come before the first
    review start.

  They need not add up to the time to merge. Rechecks after a review, off-duty time
  during a visit, the coordination delay and time in a merge queue make up the rest.
  Never use the time after the first review start as review effort.
- `wip_time_average` is open work averaged over the window. Open work is every ready
  pull request until merge or closure, whether or not it is in the review queue;
  reaching the horizon leaves it open.
- `arrival_wip_*` is the open work that arrivals in the window see, with `arrivals`
  as its sample size. Each arrival sees the count just before any event at its own
  time, so simultaneous arrivals see the same number and not each other. If two pull
  requests arrive while three are open, both see three, even if one of the three
  merges at that moment.
- All-work open work includes carry-in. New-ready open work counts only pull requests
  that became ready in the window.

Without a sample, the reason is `no_completed_reviews`, `no_reviewed_merges` or
`no_arrivals`. The clocks cover only completed first reviews or reviewed merges, so
read them beside bypassed merges, abandonments and `wip_end`.

### Work balance and reviewer service

`review_service` holds four reviewer times in seconds. They cover all work in the
window, including carry-in, and are saved once per run:

- `duty_seconds` is the declared duty of all reviewers in the window.
- `demanded_seconds` adds up the full effort of every visit that enters the review
  queue in the window. A repeat visit counts again. A visit also counts if it does not
  finish, or never starts because the pull request is abandoned. Bypassed reviews and
  visits that were already queued when the window starts do not count. Above 1e300
  seconds it is `None`, with the reason `exceeds_number_range`.
- `consumed_seconds` is the service given in the window, also to visits that entered
  the queue earlier. It can therefore be larger or smaller than demanded service.
  Utilization is this value divided by duty.
- `repeat_visit_seconds` is the part of consumed service given to the second and later
  visits of a pull request.

For example, one reviewer is on duty throughout a window from 50 to 140 seconds. A
enters at 0 and needs 100 seconds; B enters at 60 and needs 120. Demanded service is
120, and consumed service is 90. A run without duty consumes nothing and has no
utilization, but its work still waits.

The report shows these times beside the work balance. It describes one finite window.
Open work that rises within it is not evidence of unlimited growth, and the tables do
not identify what limits the flow.

`merges_per_added_arrival` divides the all-work merge difference of a pair by its
arrival difference, in each replication. Two extra merges for four extra arrivals give
0.5. It can be negative or above one, for example when work moves across the edges of
the window, or when added work delays other pull requests until they are abandoned. It
is not a probability that an added pull request merges, and not a count of
issues resolved. It has no value, with one of these reasons:

- `engine_truncated`, `different_units` or `not_a_pull_request_run`, when the merge difference has
  none.
- `no_added_arrivals`, when the named run has no more arrivals in the window than the
  run it is compared with, whatever else differs.
- `unmatched_runs`, when the runs differ in more than additive demand: another
  assumption set, duty, absences, review bypass or merge queue, or replacement demand on
  either side. Settings are compared as declared, so an absence or bypass that changes
  nothing also counts as a difference.

### Run summaries

`summarize_metrics` consumes one selected scalar per replication and returns its
median, 5th and 95th percentiles, plus total/defined/excluded run counts. Feed it
run medians or run p95s separately, never pooled PR delays, and keep assumption
sets, scenarios and population levels separate. An all-undefined selection gives
`no_defined_replications`. Exact quantiles retain these scalar values in the
consumer; the runner does not accumulate them or PR diagnostics. Persisted
reports use these summaries and add 95% Wilson intervals for run-level backlog
exceedance and paired runs with more merges. Zero observed events do not imply
certainty. Paired artifact deltas cover all-work merges, arrivals, open work at the
end of the window, queue length,
median first-review and ready-to-merge time, utilization, demanded and consumed
review service, verification attempts per merge, two [merge queue
measures](#merge-queue-measures), and four integration and five pipeline
[measures](#what-compares-with-a-pull-request-run). A difference between
two run medians is not the change for any one pull request.

Three kinds of uncertainty stay separate: random workflow variation under fixed
parameters, Monte Carlo estimation error from a finite replication count, and
assumption uncertainty across named assumption sets. Hand-picked low, base, and
high assumption sets are not a probability distribution and not a posterior.
More replications reduce numerical sampling error; they do not make an
unsupported assumption more valid. The report names each measure whose median paired
delta changes sign between sets, for [pull requests](#directions-of-pull-request-comparisons) and
for [batches](#directions-of-comparisons-with-an-integration-policy). No reversal among the tested sets does not
establish robustness to other assumptions.

### Directions of pull-request comparisons

If at least two assumption sets compare the same two pull-request runs, the report shows the sign of the median paired
delta per set, one row per measure:

| Measure | Higher means | Lower means |
| --- | --- | --- |
| `all_work.merges` | more merges | fewer merges |
| `all_work.wip_end` | more open work at the end | less open work at the end |
| `all_work.queue_time_average` | longer review queue on average | shorter review queue on average |
| `all_work.first_review_median` | longer wait for the first review | shorter wait for the first review |
| `all_work.ready_to_merge_median` | longer time to merge | shorter time to merge |
| `all_work.verification_attempts_per_merge` | more checks per merge | fewer checks per merge |
| `merge_queue.enqueue_to_merge_median` | longer time in the merge queue | shorter time in the merge queue |
| `merge_queue.builds_per_merge` | more builds per merge | fewer builds per merge |

The last two need a merge queue in both runs. These measures have saved paired deltas but no row:

- **Arrivals** are an input. The scenarios declare the demand, so the direction repeats it.
- **Demanded review service** is the review effort that work asks for, and **consumed service and utilization** describe
  the use of the declared duty. None of them shows the progress of work. They can reverse too, so compare their paired
  deltas yourself.
- **The `integration.*` measures and `friction.attempts_per_integrated_increment`** repeat merges, open work, time to
  merge and checks per merge, because a pull request is one increment. The other `friction.*` and `pipeline.*` measures
  and branch lifetime have no value for pull requests.

No direction is better, and the report never combines them. More merges or more open work can come from more arrivals
alone. The times cover only work that got that far, so a run that leaves more work open can look faster.
A set without a number had all its pairs; otherwise the report shows how many a direction rests on, such as `3 of 10
pairs, 7 lost to a limit`. An unchanged or undefined median is never a reversal.

A reversal names the inputs that differ between the sets, such as `active_service`, `coordination_seconds` or
`origin_overrides.ai.effort_factor`. How to act on it is the same as for
[batches](#directions-of-comparisons-with-an-integration-policy).

## Random streams

`simulation.arrivals.generate_proposals` resamples complete Monday-based local
weeks with replacement and emits FIFO-compatible proposals, retaining each
arrival's author and declared origin together. Callers must supply complete
training weeks in one declared timezone, including empty weeks. The feature
builder validates that upstream boundary, and leaves out [weeks that ended after the
collection](feature-builder.md#complete-training-weeks); the resampling primitive does not.
Fewer than eight distinct weeks adds
`exploratory_only`; no weeks is an error. This flag must travel with downstream
results and does not certify empirical model readiness when absent.

Offsets are wall-clock durations from Monday midnight, mapped to UTC before
half-open horizon clipping. Ambiguous or nonexistent arrival times in sampled
weeks are rejected, even outside the clipped portion of a sampled week. Source
weeks are sorted by date; arrival tuple positions must remain stable. Proposal
IDs use the target Monday and source tuple position, independent of scenario
ordering and horizon length. Readiness is elapsed seconds from the run start.
Latent service draws remain the downstream caller's responsibility using these
IDs and the keyed stream factory; no observed delay becomes effort.
Calibration's persisted `model.json` output is the validated input to `simulate`.

`generate_proposals(..., scenario=AdditiveAI(fraction))` adds assumed AI
demand: for each full sampled week, the count is floor(fraction × baseline
count + U), with one stable uniform draw per week and replication. Added
offset/author bundles are sampled from pooled training arrivals through a
separate keyed stream, with origin explicitly set to AI. Larger load fractions
reuse the same added-proposal prefix; partial weeks are clipped only afterward.
This pooled template choice is an assumption, not observed AI arrival behavior.
`ReplacementAI(fraction)` instead reassigns known-human origins below a stable
per-proposal threshold. It preserves IDs, authors, timestamps and latent keys;
unknown, existing AI and non-AI automation origins are unchanged. Origin is the
service-cohort selector, not a claim about an author's identity. The persisted
experiment bridge samples the declared human active-effort distribution once per
proposal and replication with a shared proposal-keyed draw across paired
scenarios. The same human distribution applies to every origin cohort.
A declared assumption set replaces it, again for every origin. A set can scale
effort per visit and replace the requested-change probabilities [for one declared
origin](configuration.md#override-assumptions-by-declared-origin). These are
assumptions about declared origins, not measured effects of AI use, and
firm-level or elapsed-delay figures do not supply them. Abandonment stays shared,
and overrides cover single pull requests only.
The returned `ProposalSchedule.cohort_mix` exposes realized counts for every
origin after clipping, including zeros, rather than equating the replacement
probability with the resulting AI share.

Purpose-keyed streams provide deterministic pseudorandom draws, not a proof of
statistical independence or cryptographic randomness. Reproducibility assumes
the same key encoding, PCG64, NumPy environment, and sampling calls; arbitrary
NumPy upgrades are not a promise of identical distribution samples. Reproducibility
also assumes the same time-zone rules, which come from the operating system or, if a zone is
missing there, from the package `tzdata`. Artifacts do not record them; see
[where time-zone rules come from](calendars.md#where-time-zone-rules-come-from). Callers
must use stable proposal/revision/purpose identities and omit scenario IDs for
shared latent variables. The factory cannot infer the semantic role of a string.
The FIFO engine keys verification decisions by proposal ID and revision with
purpose `verification`, and requested changes by proposal ID and review visit
with purpose `requested-change`, using the caller's root seed and replication.

## Review bypass

`run_fifo(..., bypass=ReviewBypass(eligible_fraction, audit_fraction))` enables
hypothetical bypass. Fractions are assumed probabilities, not exact quotas.
An eligibility fraction of `None` uses operator-supplied `bypass_eligible`
proposal labels; a numeric fraction replaces those labels. Audit flags are
resolved at entry using an independent `bypass-audit` draw, while fractional
eligibility uses `bypass-eligibility`. Both keys include proposal identity and
replication, never revision or scenario, so comparable scenarios share latent
draws. No bypass configuration means normal human review even for labeled work.
Only callers of `run_fifo` and `run_integration` can label work. The arrivals of a
saved experiment have no labels, so a scenario with a bypass but no eligible
fraction bypasses nothing. `simulate` and the report then name the scenario and
`eligible_fraction` as the missing setting. They do not when the fraction is set,
even if it is zero or happens to select nothing. The report takes the bypass of a
pull-request run from `resolved-scenarios.json`, so it cannot give this message for
such a run if that file is missing or larger than 16 MiB.
Audited eligible proposals follow the normal review path, including requested
changes. Non-audited eligible work bypasses only after successful verification,
then waits the same coordination delay as human-approved work. Abandonment and
the half-open horizon still win ties. Bypass sets no human approval, first-review
timestamp or review visit; downstream review service-level metrics must use
human-review evidence, never merge as a substitute.

`simulation.bypass.summarize_bypass(result)` reports admitted eligible and
audited counts, unreviewed merges and their fraction of all merges (`None` with
`no_merges` when undefined), and modeled active-review demand avoided. Avoided
effort counts one rounded-up assumed constant visit at each bypass transition,
including work later abandoned or censored during coordination or in a merge queue. It is not
paired baseline effort saved and does not invent counterfactual repeat visits.
Truncated runs are rejected. `render_bypass_report(summary)` renders these
aggregates and the qualifications below without rerunning the simulation.
These are whole-run diagnostics of the Python API. Saved reports measure the window instead.

The simulated bypass scenario reduces modeled human-review demand and increases
unreviewed merges. The model does not estimate escaped defects and does not
establish policy safety: `defect_escape_rate`, `security_risk_change`, and
`policy_safety` are `null` with an `unsupported_in_v0_1` reason. Removing review
also removes modeled review-requested changes, so an apparent flow gain is not
an estimate of net engineering benefit. No real GitHub action is ever taken; the
term refers only to the simulation.

## Merge queue

This section describes a queue of pull requests. [Merge queue for batches](#merge-queue-for-batches) says what differs
when the entries are integration batches.

`run_fifo(..., merge_queue=MergeQueuePolicy(build_seconds=(600,), max_group_size=3))`
puts a merge queue between approval and merge. A scenario file declares the same policy
under [`merge_queue`](configuration.md#add-a-merge-queue). The policy is a model input, not
an emulation of a hosting product. Without a policy, results do not change.

A pull request enters the queue after review or bypass and the coordination delay.

- **Groups.** Entries are ordered by enqueue time, pull request and revision. Up to
  `max_group_size` consecutive entries form a group once `min_group_size` are waiting, or
  once the oldest waiting entry was enqueued `max_wait_seconds` ago. That wait also runs
  while no build slot is free.
- **Builds.** Up to `max_concurrent_builds` groups build at once, each on trunk plus every
  earlier unmerged group. A group that passed holds no slot while it waits. Members
  that passed in one build merge together, once every earlier entry has merged or left. If an
  entry of an earlier group leaves, they build again first.
  Durations are equally weighted samples of `build_seconds`. Each build draws anew, keyed
  by replication, its first entry, how many builds that entry has headed, and purpose
  (`queue-build`). Never use observed enqueue-to-merge delay as a build duration.
- **Failures.** `member_failure_probability` makes every build with the entry fail. The
  isolation rule decides when the entry is ejected. Later groups then build again without
  it, even if they had already passed, as slots allow. A failing member in an earlier
  group does not make a later group fail.
- **Isolation.** Under `oracle_isolation`, all failing members of a group leave when its
  build ends, and the others build again at once as one group. Under `bisect`, the failed
  group splits into halves, the first one larger if the size is odd. They build one after
  the other in the group's own slot. A half that fails splits again before the next half
  starts, and an entry is ejected only after it has failed alone.
- **Flaky builds.** `flake_probability` makes a build without a failing member fail for no
  reason. The same members build again at once in the same slot. `max_build_attempts`
  (3 by default) counts these builds, the first included. When the last one flakes too,
  its members return to the queue at that moment as `retry_exhausted`. They keep their
  revision, approval and checks, wait for no coordination delay, and get a new attempt
  and a new minimum-size wait. The new attempt draws failure and conflict again, so an
  unchanged revision can fail later.
- **Abandonment.** A deadline removes a queued pull request, also when it would merge at
  that moment. `MergeQueue.withdraw` removes an entry with a new revision the same way, as
  `superseded`; in `run_fifo`, a queued pull request never gets a new revision. If the
  entry is in the running build, the rest of that group or half builds again at once.
- **Conflicts.** `merge_conflict_probability` ejects an entry when its group starts,
  before the build. The rest of the group builds at once. No waiting entry fills the gap.
- **After a failure or conflict.** The author responds, and the new revision needs new
  checks and a new review or bypass. The next review is a repeat visit, but an ejection is
  not a requested change.

Failure and conflict draws are keyed by replication, pull request, revision, attempt of
that revision, and purpose (`queue-failure`, `queue-conflict`). Attempts count from one
for each revision. Group size, concurrency and isolation therefore do not change the draws
of an attempt, but they can change which failures happen before the horizon. Each build
also draws whether it flakes, keyed like its duration with purpose `queue-flake`. Flakes
therefore depend on the grouping, and exhausted retries can add attempts whose failures
another scenario does not have. A failing member takes precedence, and such a build uses
up no flaky attempt. Abandonment deadlines are drawn at readiness and do not depend on the
queue.

The spec does not settle these cases in full. The model resolves them as follows:

- While an earlier group is in `bisect`, later groups keep building and may pass, but
  wait. They restart only when an entry of the earlier group is ejected or withdrawn.
- A later group that restarts builds as a whole, even if it was already split.
- When an entry is withdrawn from a group or half that has passed and waits, the other
  members keep their pass, although nothing was built without that entry. If another half
  of the group is building, it continues. Later groups restart.
- When the attempts of a half run out, only that half returns to the queue, not the whole
  group. An earlier half may already have merged.
- Flaky attempts are counted anew when the members of a build change or an earlier group
  loses an entry. They are not when another half of the same group loses one.

At one time, deadlines come first. A build has no result, so it neither fails nor flakes,
if one of its members or an entry of an earlier group is abandoned at the moment it would
end. All other due events follow, so that a pull request approved at that time can join a
group. Due builds then finish in group order: an earlier ejection invalidates a later
build that ends at the same moment. Next, passed groups and halves merge. A pull request
whose retries ran out, or whose delays after an ejection are all zero, re-enters now. Then
builds start, first the groups that must build again or have another half to build, and
then new groups. A pull request ejected for a conflict leaves as its group starts, so with
zero delays it can only join a later group. Reviews are assigned last. Work that ends
exactly at the horizon is censored, like every queued or building entry.

`max_queue_attempts` limits how often a pull request enters the queue. `max_builds` limits
the builds that include it, also flaky retries, halves and those repeated because another
entry left. Both count across all its revisions, default to 100 and
can be at most [10,000](configuration.md#limits-on-attempts-and-aliases). One more entry or
build stops the replication with `engine_truncated`. Work due at that moment may then stay
unfinished.

`result.merge_queue` lists every entry with its outcome and every build with its members,
outcome and cause. The outcomes of a build are `passed`, `failed`, `flaked` and
`invalidated`, which means that it stopped without a result. The cause is `new_group`,
`bisect` for the first build of a half, `flaky_retry`, `member_left` for the rest of a
build that lost members, or `earlier_ejection` when an entry of an earlier group left.

An entry without an outcome was still in the queue at the end: waiting, building, or
passed behind an earlier group. Open work includes queued pull requests, and the time in
the queue is part of `first_review_to_merge_*`.

`oracle_isolation` finds every failing member at once, without extra builds to locate it.
It is an optimistic bound. Both rules also know whether a build failed by chance (a flake)
or because of a failing member. A flaky build is never split, and a failing one is never
retried first. A real queue cannot tell, so `bisect` too can understate the time and builds
that isolation takes.

Neither side of a comparison with a run without a queue models trunk breakage, which a
queue exists to prevent. Do not read the added latency or builds as a net loss.

### Merge queue measures

Each run saves these measures once, as `merge_queue.*`, over all work in the measurement
window, including pull requests that were already queued when it starts. An entry is one stay
in the queue. A pull request that returns after an ejection is a new entry, so it can count
more than once. In a run with an integration policy, read [batch for pull
request](#queue-and-friction-measures-of-batches). An event counts in the window if it happens at or after its start and before
its end, which is also the horizon.

| Measure | What it covers | Undefined |
| --- | --- | --- |
| `enqueue_to_merge_*` | Seconds from enqueue to merge of each entry that merges in the window, also if it was enqueued earlier. Only the entry that merged counts, not earlier attempts. The sample size is `all_work.merges`. | `no_merges` |
| `enqueue_to_start_*` | Seconds from enqueue to the start of its group, for each of the `started_entries`: the entries whose group starts in the window, whatever happens to them later. An entry ejected for a conflict counts, because its group starts when it leaves. | `no_started_entries` |
| `builds` | Builds that start in the window, whatever their outcome. A build that starts earlier does not count, even if it ends in the window. | - |
| `*_builds` | The same builds by cause. The five causes add up to `builds`. | - |
| `builds_per_merge` | `builds` divided by `all_work.merges`. It includes builds for entries that never merge. | `no_merges` |
| `group_size_*` | Members of the first build of each group that starts in the window, without those that left for a conflict. A group whose entries all left for a conflict has no build and does not count. The sample size is `new_group_builds`. | `no_started_groups` |
| `*_ejections` | Entries that leave in the window without merging, by reason. With `all_work.merges`, they add up to all entries that leave. | - |
| `length_time_average`, `length_peak` | Entries in the queue: waiting, building, or passed behind an earlier group. The average weights each number by how long it lasts. The peak leaves out entries that enter and leave at the same moment. | - |
| `build_concurrency_utilization` | Build time in the window divided by `max_concurrent_builds` times the length of the window. A build that crosses an edge counts with its part inside. | - |
| `censored_entries` | Entries still in the queue at the horizon, whenever they were enqueued. With the entries that leave in the window, they add up to all entries seen in it. | - |

`all_work` and `new_ready` also have `verification_attempts_per_merge`, with or without a
queue. It is the mean number of checks of the pull requests that merge in the window,
including checks before it. An ejection that needs a new revision adds a check; group builds
do not count. Without merges it is undefined, as `no_merges`.

A run without a queue has none of the `merge_queue.*` measures, and each gives the reason
`no_merge_queue`. A truncated run gives `engine_truncated`. With a queue, a zero means that
nothing of that kind happened in the window. For failures, conflicts and flaky retries, that
is certain when the scenario leaves the probability at its default of zero.
`superseded_ejections` is always zero, because no queued pull request gets a new revision in
this model.

Read the measures with these limits in mind:

- Entries that are still queued have no time to merge, and those still waiting have no time
  to start. A growing queue can therefore show short times; read them beside
  `censored_entries` and the queue length. Ready-to-merge time stays end to end and includes
  earlier attempts.
- A build and the merges it leads to can fall on different sides of either edge of the
  window. `builds_per_merge` is therefore a ratio of two counts in one window, not a cost of
  each pull request. Builds for entries left at the horizon raise it, so a growing queue can
  look like repeated builds; the causes tell them apart.
- `earlier_ejection_builds` counts restarts of later groups after an entry of an earlier
  group left for any reason, also abandonment. Several departures at one moment can cause one
  restart. If a restarted group fails under `bisect`, its halves count as `bisect_builds`.
  A build that had passed before the restart keeps the outcome `passed` in the trace.
- Utilization describes the declared build slots. Runner capacity is not modeled, so it is
  not runner utilization.

Three compared measures cover the queue: the median enqueue-to-merge time, builds per merge
and verification attempts per merge. The first two have no value when either run has no queue, or when both
have one and the entries of either are batches.

## Work increments and batches

`simulation.packaging.package_increments` groups latent work increments into integration
batches. A scenario declares the rule in its [`integration`
key](configuration.md#compare-integration-policies).
[Integration policies](#integration-policies) simulate what happens to a batch after it closes.
Pull-request runs do not change.

`WorkIncrement.from_arrival` turns each pull-request arrival into one increment with the same
identifier, author, origin, readiness and abandonment deadline. Generated arrivals have no
deadline, because `run_fifo` draws it when a pull request enters a run. Without deadlines, no
increment leaves, so use `simulation.integration.draw_increments`, which draws them with the
same keys. Every increment ends up in exactly one batch, either in
`increments` or, if it was abandoned while the batch was open, in `abandoned`. A batch holds
one author's increments, and each author has at most one open batch. The batch takes the
identifier of the increment that opened it.

`OneIncrementPerBatch()` closes each batch at once. `BoundedPackaging` closes it at an
increment count, an age or a cadence boundary, whichever comes first:

- **Count and age.** `batch_sizes` and `batch_age_seconds` are equally weighted samples,
  and `max_batch_size` and `max_batch_age_seconds` cap the drawn value. A maximum below every
  sample therefore makes that limit constant. Both limits are
  drawn once per batch, keyed by replication, the increment that opened it, and purpose
  (`batch-size`, `batch-age`). Scenarios in which the same increment opens a batch share both
  random draws, and so both limits if their samples and maximums are the same. Age counts
  from the readiness of that increment. Times are floating-point numbers, so with
  fractional seconds an increment can miss an age limit that it meets on paper.
- **Cadence.** Boundaries fall at whole multiples of `cadence_seconds` after the run start,
  for all authors. The run start itself is no boundary. `None` means no cadence.
- **Provenance.** `basis` names the basis of every value and never affects packaging. In
  Python no value has a default; a scenario file defaults to no cadence and the basis `assumed`. The values are
  declared inputs; the time a batch stays open is a result.

At one time, events apply in this order:

1. Increments whose deadline is due leave their open batch. A batch without increments
   closes by `abandonment`, with nothing to integrate, even if a limit is due at that
   moment. The next increment opens a new batch with its own limits, even if it is ready at
   that same moment.
2. Ready increments join in identifier order. A batch closes as soon as it reaches its
   count, and further increments of that author open the next one.
3. Age and cadence limits close what is still open, including a batch that opened on this
   cadence boundary. If several limits are reached together, `closed_by` names count before
   age and age before cadence.

If the increment that opened a batch leaves while others remain, the batch keeps its
identifier, age and limits. Whether a batch closes never depends on later increments or
deadlines. An increment in a closed batch can still have a later deadline.

Nothing happens at the horizon itself. A batch that is open there, or due exactly then,
keeps its increments and has no closing time. An increment that is ready at or after the
horizon raises `ValueError`, so that no work disappears unnoticed. `run_fifo` leaves out such
arrivals instead.

## Integration policies

`simulation.integration.run_integration` takes packaged batches through verification and
integration into trunk, with human review before, after or not at all. It is a separate model beside `run_fifo`. Scenario files
[choose it with `integration`](configuration.md#compare-integration-policies), and a run without
that key stays a pull-request run. Integration is neither deployment nor release. An optional
[pipeline](#deployment-pipeline) deploys what has integrated.

An `IntegrationWorkflow` names an integration policy, a packaging rule, a gate and a review
policy, and optionally a review bypass, a pipeline and friction. Each is chosen separately:

- **Valid.** `short_lived_pull_request` and `long_lived_pull_request` run with `blocking_review`, with or without a
  review bypass, and all three policies run with [`continuous_post_integration_review`](#review-after-integration).
  `direct_to_trunk` also runs with a [bypass](#review-bypass-for-batches) that removes every review. Each of these runs
  with the gate `direct_verification` and with the gate `merge_queue`, which sends batches through a [merge
  queue](#merge-queue-for-batches).
- **Invalid.** `direct_to_trunk` with blocking review, unless a bypass with eligible fraction one
  and audit fraction zero removes every review; review bypass with continuous review; the gate `merge_queue`
  without a queue, or a queue with the other gate; and a queue that sets an outcome which batches take from elsewhere.
  A [friction curve](#response-curves) over the age of the branch is invalid with `direct_to_trunk`.
  Creating the workflow fails.

**The two pull-request policies differ only in their name and the packaging you declare for
them.** With the same packaging, gate, merge queue, review, bypass, pipeline and friction they give the same result. The model neither checks that a
"short-lived" batch is small nor adds a duration or risk for a long-lived branch.
`direct_to_trunk` is also only a name for declared choices, except that it has no pull-request
branch and therefore no branch lifetime. With the same packaging, gate, merge queue, review, bypass and friction, its work
integrates at the same times as that of a pull-request policy.

### What happens to a batch

This section describes the gate `direct_verification`. [Merge queue for batches](#merge-queue-for-batches) says what
differs with the other gate.

With blocking review, a batch is verified, reviewed and then integrates at once. If verification
fails, it is verified again after the rework delay (`author_response_seconds`). If a review requests
changes, it is verified and reviewed again after the same delay. Verification, rework and packaging
work the same way with the other review policies.

- **Verification.** Each increment draws whether it fails, and one failure fails the batch.
  Only the increments that failed draw again. The others keep their result, also after requested
  changes, when verification takes its time again but cannot fail.
  **One verification attempt takes the same time for one increment as for ten**, and so does one
  rework. Real checks can take longer for larger batches, so this can favor them. Larger
  batches do fail more often, because one failing increment is enough. Declared
  [friction](#verification-retries-and-conflicts) can add flakes and conflicts that depend on size.
- **Review.** Active effort is the sum over the increments, each rounded up to whole seconds, at
  every visit. A review requests changes if any increment draws them. Only those increments
  draw again, with the repeat probability. The author of a batch never reviews it. Batches are
  reviewed in the order in which they passed their latest verification, then by identifier, so a
  reworked batch goes to the back of the queue. Anyone else can take the next visit.
- **Random draws.** Keys hold the increment, the number of its draw and the purpose
  (`verification`, `requested-change`), never the batch or the policy. The first draw of an
  increment therefore has the same result in every packaging, and so has each later one.
- **Limits.** `max_verification_attempts`, which also counts [flaky
  retries](#verification-retries-and-conflicts), and `max_review_visits` apply per batch. A batch that
  would exceed one sets `engine_truncated`, and the whole run has no usable outcome, including
  batches that integrated before. If the horizon comes first, the batch is censored instead.

An increment whose deadline arrives leaves its batch, and the batch closes when none is left:

- During verification, the verification starts again without it and takes its full time. A
  restart is not an attempt.
- While the batch waits for review, it keeps its place and its verification result, and the
  review takes less effort.
- During review, its effort is removed and the time already spent counts. If that covers the
  remaining effort, the review ends at that moment, even if the reviewer is off duty.
- During rework, the delay continues, and the batch then goes on as usual, even if the increment
  that caused the rework is the one that left.

At one time, events apply in this order: abandoned increments leave, reviews finish, batches
that packaging closed start verification, verification and rework end, reviews start. An
increment that leaves exactly when a verification would end therefore restarts it. One that
leaves when a review ends is not integrated, and its result does not count. If the last one
leaves, the batch closes and does not integrate. Nothing happens at the horizon itself: what is
due then is censored, including a batch that packaging still holds open. A batch that integrated,
was abandoned completely or was censored never changes again.

### Review after integration

With `continuous_post_integration_review`, a batch integrates at the moment its verification
passes, or at the moment it merges from the queue. At that moment it creates one review item, which waits for a reviewer. **Nothing that
happens to the item changes the integration.**

- **Capacity.** Reviewers work as they do before integration: only on duty, never on their own
  batch, on one item at a time, and they keep an interrupted review until they are on duty again.
  The first item created comes first, then the smaller batch identifier. The effort is the sum over
  the increments that integrated.
- **Findings.** When a review completes, each increment draws once whether it has a finding, with
  `first_change_probability`. The key is the one of its first requested change under blocking
  review. The same increment therefore gets the same first answer under both policies, in every
  packaging. `repeat_change_probability` has no effect.
- **After a finding.** The review is complete and the finding is counted. It creates no rework and no
  second visit. **Remediation after a finding is not modeled**, so the results leave out its cost and
  its time.
- **Deadlines.** An abandonment deadline is the time at which an author gives up on work that has not
  integrated. After integration it has no effect: the increment stays integrated, and its effort
  stays in the review item.
- **The horizon.** An item that is unfinished at the horizon is **review debt**, whether it waits or
  is in review. It is neither a completed review nor a failed integration.
- **Limits.** An item gets one visit, so `max_review_visits` never applies to it.

Simultaneous events keep the order above, and the new item comes into existence when verification
ends:

- An increment whose deadline is the moment its verification would end leaves first, and the
  verification starts again.
- A review that ends when another batch integrates ends first. Its reviewer then takes the oldest
  waiting item, which can be the new one if no older one waits.
- Duty that starts when a batch integrates can start its review at that moment, and the time from
  integration to review start is zero. Duty that ends then cannot.
- A review that would end exactly at the horizon stays unfinished, although all its effort was spent.
  A batch whose verification would end there does not integrate and creates no item.

### Review bypass for batches

A [bypass](#review-bypass) beside `blocking_review` means that no human review is scheduled for some
batches, before or after integration. It cannot be combined with continuous review.

- **Draws.** Every increment draws eligibility and audit with the keys that `run_fifo` uses, so a pull
  request and its increment get the same answers. With an eligible fraction of `None`, eligibility is the
  operator's label, which `WorkIncrement.from_arrival` keeps. Generated arrivals have no label, so a
  scenario file that leaves out `eligible_fraction` bypasses nothing. `simulate` and the report
  [then say so](#review-bypass).
- **Decision.** A batch bypasses review if every increment is eligible and none is audited. This is
  decided once, when the batch first passes verification, for the increments it holds then. With a merge queue, no
  verification comes first, so it is decided when packaging closes the batch. An
  ineligible or audited increment that leaves earlier does not count. One that leaves later, while the
  batch waits, is in review or is in rework, changes nothing: the batch still needs its reviews. Larger
  batches therefore bypass less often at the same fractions.
- **Result.** A batch that bypasses integrates at the moment its verification passes, or merges from the queue. It is recorded as
  `review_bypassed`, with no visit and no review item. It is **neither reviewed nor review debt**.
- **`direct_to_trunk`** accepts a bypass only with an eligible fraction of one and an audit fraction of
  zero.

### Verification retries and conflicts

A scenario with an integration policy can declare [friction](configuration.md#add-verification-retries-and-conflicts):
flaky verification with bounded retries, conflicts with a delay, or both. merge-carlo has no default value for
either and assumes no relationship between them and the size or age of a batch. Without the key, a run has no
flakes and no conflicts, and all its events, draws and results stay as they are. **A verification failure, a flake
or a conflict is a workflow event. It is not evidence of a defect or a measure of developer productivity.**

A *verification* starts when packaging closes a batch and again after each rework or conflict delay. With flakes,
it can take several *attempts*.

- **Failure and flake.** When an attempt ends, the increments without a passed verification draw first. If any
  fails, the attempt fails and the batch goes to rework, whether or not the attempt would also have flaked. Only an
  attempt without a failing increment can flake. No retry hides a failing increment.
- **Retry.** After a flake, the next attempt starts at once and takes the full verification time again. No
  increment draws its failure again, because each has already passed.
- **Exhausted retries.** `max_attempts` counts the first attempt of a verification and its retries. If the last
  one flakes, the batch returns after the rework delay (`author_response_seconds`) and starts a new verification
  with a full number of attempts. No increment draws its failure again.
- **When a conflict is checked.** At the moment a batch would otherwise integrate: with blocking review when the
  review approves it, and with review afterwards or a bypass when its verification passes. Each increment draws
  whether it conflicts, and one conflict stops the batch. If none conflicts, the batch integrates at that moment.
  A declared probability applies to every batch, even if nothing else has integrated since it opened.
- **Conflict delay.** After a conflict, the batch waits once, however many of its increments conflict.
  `delay_seconds` is the time from the conflict until the rebased batch can be verified. **It takes the place of the
  rework delay and is not added to it.** Without `delay_seconds`, the wait is the rework delay.
- **After a conflict.** The rebased batch is verified again for the full time. An increment that has passed cannot
  fail, but the attempt can flake. With blocking review, the batch is then reviewed again. That review costs the
  effort of all its increments and cannot request changes from an increment that was already approved. A batch that
  bypassed review still does. With review after integration, the one review item is created when the batch finally
  integrates. Only the increments that conflicted draw a conflict again.
- **Which reworks need another blocking review.** Requested changes and conflicts, because both follow a review.
  A failed attempt and exhausted retries come before the review of that revision, so they add none.
- **Limits.** `max_verification_attempts` counts every attempt of a batch, flaky retries included, over all its
  verifications. An attempt beyond it sets `engine_truncated`. It therefore also bounds how often a batch can
  conflict. The reviews after conflicts count towards `max_review_visits`.
- **Abandonment.** An increment that leaves during a retry restarts that retry without it, for the full time. The
  restart is neither a new attempt nor a new retry. During a conflict delay, the delay continues, and the batch
  is then verified again even if the increment that conflicted has left. If the last increment leaves, the batch
  closes and its attempt or delay ends there without a result.
- **Time.** All durations are elapsed time. They use no review capacity, and none of them is active effort for
  verification or for solving a conflict. Never declare an observed branch, CI or pull-request duration as effort.

Simultaneous events keep the [order above](#what-happens-to-a-batch). A flake, a conflict and the wait that follows
belong to the moment in which the attempt or the review ends. An increment whose deadline is that moment leaves
first and draws nothing. A delay that would end at the horizon stays unfinished.

**Random draws.** No key holds a scenario, a policy or a curve:

| Draw | Key, after the seed and the replication | Shared by paired scenarios |
| --- | --- | --- |
| Verification failure | increment, number of its draw, `verification` | Always, as without friction. Flakes and conflicts never advance it. |
| Conflict | increment, number of its conflict draw, `integration-conflict` | Always. The number grows only when that increment conflicts. With the same probability, an increment conflicts equally often in every packaging. A higher probability keeps every conflict of a lower one and can add more. |
| Conflict delay, from a list | first conflicting increment of the batch, number of its conflict draw, `conflict-delay` | Only for a conflict with the same first increment and the same number. |
| Flake | increment that opened the batch, attempts of the batch so far, `verification-flake` | Only for batches that the same increment opened, at the same attempt. An attempt belongs to a whole batch, so batches of other sizes cannot share it. |

With a [merge queue](#merge-queue-for-batches), failures, conflicts and conflict delays use the same draws. Flakes and
build times belong to builds, and have keys of their own.

#### Response curves

`flake_probability`, `probability` and `delay_seconds` can each be a curve over one input instead of a fixed value.
A curve is a list of at least two points. Between two points it is a straight line, and at a point it has exactly
the declared value. **Outside its points a curve keeps the value of the nearest one, and that value counts as
extrapolated.** The first and last point themselves are inside the range. A curve can rise, fall or do both.

The input is read at the moment the value is needed: for a flake when an attempt ends without a failing increment,
for a conflict at the check, and for a delay when the conflict occurs. With a [merge queue](#merge-queue-for-batches),
these are the end of a build and the start of a group.

| Input | Definition |
| --- | --- |
| `branch_age_seconds` | Seconds since the batch opened, when its first increment was ready. A failure, a retry or a rebase does not reset it, and neither does the departure of that increment. It is the branch lifetime so far. |
| `batch_size` | Increments that the batch holds at that moment. Those that left do not count. |
| `intervening_integrations` | Batches of the same run, by any author, that integrated after the base of this batch and before the moment of reading. The base is the moment the batch opened or, after a conflict, the end of its latest conflict delay, because the batch is then rebased. Failures and retries do not move it. Integrations at the moment of the base are part of it. Integrations at the moment of reading do not count, so the order of events within one moment never matters. Two times are one moment if they are saved as the same number. The count includes warm-up. |

**Decimal seconds can still separate one moment into two.** The model adds times exactly, but a decimal such as 600.3
has no exact binary value, so two paths to the same time on paper can differ in their last digits. For
`intervening_integrations`, times that round to the same saved number are one moment. If they round to two neighboring
numbers, such as 0.30000000000000004 for 0.1 + 0.2 and 0.3 for 0.3, the earlier integration counts. Every other rule
about one moment, such as which batches are waiting when a queue forms a group, uses the exact sums. Use whole seconds if
that matters.

`direct_to_trunk` has no branch, so a curve over `branch_age_seconds` is rejected there. The count of integrations is a
count of batches. Under a policy with smaller batches the same work therefore counts more often.

A curve is a declared assumption. If its basis is `observed`, `derived` or `proxy`, it claims to come from history, and
it is rejected as unsupported unless `fit` supplies its evidence and a temporal holdout that it passed. merge-carlo does
not fit curves and does not check what `fit` says. The report repeats that.

### Merge queue for batches

With `gate: merge_queue`, a batch enters a [merge queue](#merge-queue) instead of being verified on its own. An entry is
a batch, a revision and an attempt, also for `direct_to_trunk`, which has no pull request. **The builds of the queue are
the only automated verification of a batch.** With a review of 300 seconds and a build of 600, a batch integrates 900
seconds after it closes. Groups, builds, slots, both isolation rules and restarts work as they do for pull requests. This
is what differs:

- **Order.** Blocking review comes first, and the approved batch enters the queue at that moment. With review
  afterwards or a bypass, the batch enters when packaging closes it. Entries are ordered by enqueue time, batch
  identifier and attempt.
- **Failure.** A batch fails its builds if any of its increments fails. The increments draw with the keys of
  `direct_verification`, from `verification_failure_probability`. A draw is used up only when the batch is ejected as
  `member_failure`, so no split, retry or restart of a build draws again. Only the increments that failed draw again in
  the next revision. With the same probability, an increment therefore fails equally often with both gates, in every
  packaging and under both isolation rules, unless the horizon or an abandonment cuts its work off.
- **Conflict.** Each increment without a favorable draw draws when the group of its batch starts, once per entry, from
  `friction.conflicts`. One conflict ejects the batch before the build. If every increment has already passed this
  check, the batch cannot conflict and no curve is read.
- **Flake.** A build without a failing batch can flake, from `friction.retries`. With a curve, each batch of the build
  gives a probability, and **the build takes the highest one**. `max_attempts` counts such builds in a row. The keys are
  those of the queue: its first entry, how many builds that entry has headed, and `queue-build` or `queue-flake`. An entry
  is named after its batch, so other packaging mostly draws other values.
- **After a failure or conflict.** The batch waits for the rework delay, or for the declared conflict delay in its place,
  and becomes a new revision. Under blocking review it is reviewed again, at the cost of its full effort, before it enters
  the queue again. Increments that were approved request no more changes. A conflict also gives the batch a new base for
  `intervening_integrations`.
- **After `retry_exhausted`.** The batch enters the end of the queue at once, as the same revision with the next
  attempt. It needs no review, and no increment draws its failure again. Increments that passed the conflict check keep
  that result too.
- **An increment that leaves.** While the batch waits in the queue, only its size changes. If the batch is in a running build,
  that build ends without a result and starts again for the full time as `member_left`, and its flaky builds are counted
  anew. If the batch has already passed and waits for an earlier entry, or its half has not started, it keeps what it
  has. In each of these cases after its group started, later groups build again as `earlier_ejection`, because they were
  built on what left. When the last increment leaves, the entry ends as `abandoned` and the batch closes.
- **During rework** the delay continues. A review in progress loses the effort of what leaves, as before.
- **Limits.** `max_queue_attempts` limits how often a batch enters the queue and `max_builds` the builds that include it,
  over all its revisions. One more entry or build stops the whole replication with `engine_truncated`. Invalidated builds
  count. `max_review_visits` still applies. `verification_seconds` and `max_verification_attempts` have no effect.

At one time, increments leave first. Then reviews end, packaging closes batches, and rework and conflict delays end. All of
these batches can join a group that starts at that moment. Then the queue finishes builds, merges and starts builds, as
[above](#merge-queue). Reviews start last. **Batches whose last build is the same reach trunk together, in queue order.** That order
changes nothing afterwards: review items and deployment runs take batches of the same moment by identifier, and
`intervening_integrations` does not count integrations at the moment of reading. A deployment run that starts then
carries all of them. Nothing happens at the horizon itself: a build, delay or wait that would end there is unfinished,
and its batch is censored.

`result.merge_queue` lists the entries and builds, with a revision that counts the reworks of a batch from one.
`verification_count` of a batch is the number of builds with it that passed, failed or flaked. The two gates are not
models of the same process with and without protection: trunk breakage is modeled with neither.

### Deployment pipeline

A scenario with an integration policy can add a [deployment
pipeline](configuration.md#add-a-deployment-pipeline). `simulation.pipeline.run_pipeline` reads the
batches that integrated and decides when each reaches production. It runs after the integration model
has finished, so **no deployment changes an integration, a review or any of their draws.** A run of
pull requests cannot have a pipeline. To deploy single pull requests, use an integration policy with
one increment per batch.

- **Start.** One run is in progress at a time. With `per_integration`, a run starts when a batch
  integrates and the pipeline is free, or when the pipeline becomes free while work waits. The pipeline
  is free when no run is in progress and no fix-forward delay is running. With `scheduled`, a run can
  start only at a declared time. A time that falls in a run or a delay is skipped, and so is one at
  which nothing waits.
- **Content.** A run carries every batch that has integrated and is not deployed when the run starts.
  Batches that integrate later wait for the next run, also while the run retries. Batches are ordered by
  integration time, then by identifier.
- **Duration.** Each attempt of a run draws an equally likely value from `duration_seconds`. This is
  elapsed time. It uses no reviewer, and there is no limit on runner capacity.
- **Increment failure.** Each increment draws whether it fails when a run first carries it. One failure
  fails the run at the end of its first attempt, after the full duration and without a retry, even if
  that attempt also flakes. Only the increments that failed draw again, in the next run. The others keep
  their result.
- **Flake.** An attempt without a failing increment can flake. The run then retries at once with the same
  batches and a new duration, up to `max_run_attempts` attempts, which include the first. A run whose last
  attempt flakes ends as `retry_exhausted`. No increment draws its failure again because of a flake.
- **Fix-forward.** A failed run deploys nothing. The pipeline then waits `fix_forward_seconds`, and the
  next run carries everything that waits. The delay is elapsed time. It is **not modeled coding effort**
  and uses no review capacity.
- **Limit.** `max_deployment_attempts` limits how many attempts can carry one increment. Failed attempts
  and flaky retries count. When the next attempt would exceed it, the pipeline stops, and the replication has
  no pipeline measures. The integration was finished before, so its integration, review and friction
  measures stay, and equal those of the same scenario without a pipeline. A requested trace keeps the
  finished integration and the unfinished log of the pipeline. If the horizon comes first, the work is
  censored instead. A replication that reaches a limit of the integration itself is `engine_truncated` as a
  whole, and its pipeline never runs, so no replication reaches both.

At one time, everything that integrates then is settled first, a run or a delay that ends then ends
next, and a run starts last. A run that starts at 600 therefore carries a batch that integrates at 600.
A declared time that falls exactly on the end of a run or a delay starts a run, but each declared time starts
at most one, also if a failed run and its delay take no time. Decimal seconds that add up to a declared
time can miss it by rounding. The next run then waits for the declared time after it, so use whole seconds
if that matters. As in the rest of the model, nothing happens at the horizon itself: a run that would end
there is unfinished, and what it carries is not deployed.

Declared calendar times are local times on a weekday. Like the [duty
calendars](calendars.md), they follow the timezone across a daylight-saving change, and a time
that does not exist or occurs twice on a date in the run is rejected before anything runs. A cadence
counts elapsed seconds from the start of the run, warm-up included. The start itself is not a boundary.

**Random draws.** No key holds a run, a batch, a policy or a scenario:

| Draw | Key, after the seed and the replication | Shared by paired scenarios |
| --- | --- | --- |
| Increment failure | increment, number of its draw, `deployment-failure` | Always. The number grows by one each time the increment fails a run. With the same probability, an increment therefore fails the same number of runs before it passes, whatever the packaging, trigger, durations or flakes. |
| Duration | leading increment, attempts that have carried it, `deployment-duration` | Only for an attempt that has the same leading increment with the same count. |
| Flake | leading increment, attempts that have carried it, `deployment-flake` | As for the duration. |

The leading increment of a run is the first increment of its first batch. Scenarios that group the work
differently, start runs at other times or fail differently can have other leading increments, and then draw
other durations and flakes. **How many draws two scenarios share depends on the load.** When little work
arrives, most runs carry one batch and nearly all draws can be the same. When much work waits, few are. With
varying durations or flakes, compare scenarios over many replications.

**Calibrated durations.** A scenario can take `duration_seconds` from [observed
deployments](calibration.md#deployment-pipeline). They cover successful attempts only, so unfinished slow ones are
missing, and only the time that GitHub reports as in progress, so an earlier build is missing too. A `partial` history has
gaps, or redeployments and rollbacks that the model does not have. Simulated attempts that fail or flake take the times of
successful ones, although real failures can be shorter or longer. Failure, flakes, retries, the trigger and fix-forward
always remain declared. Observed durations do not show what made a team faster or slower.

**Not modeled:** rollback, runner capacity, staged rollouts, several environments and feature
activation. Reaching production does not mean that users received the change. A failed run is a
workflow event, not evidence of a defect.

### Differences from pull-request runs

With blocking review, with or without a bypass, a batch of one increment behaves like a pull request in
`run_fifo` with the same seed, except:

- After requested changes, a pull request draws its verification again and can fail. A batch
  cannot, which favors it. Results differ only if both failures and requested changes occur.
- There is no coordination delay between approval and integration. An experiment rejects an
  assumption set that declares one together with an integration policy.
- Probabilities and effort factors for a declared origin do not apply, because a batch can mix
  origins. An experiment rejects sets that use them, unless they repeat the shared values.
- An increment stores its deadline as a rounded floating-point number, while `run_fifo` compares
  exact sums. With fractional seconds, when a verification, review or rework ends at almost the same
  moment as the deadline, either model can count the deadline first. One can then integrate or reach a
  limit while the other abandons the work. After a verification, only one of them may demand the review,
  so demanded service can differ too.
- A pull request that arrives with a revision above one uses that number in its verification
  draws. An increment always starts with its first draw. Generated arrivals have revision one.
- An arrival at or after the horizon raises `ValueError` instead of being left out.
- The measures are those [below](#integration-measures), not the dictionaries of a pull-request
  run.

`no_eligible_reviewer` names each increment that nobody but its author could review after it was
ready, by the same rule as for pull requests. It leaves out increments that are eligible for a bypass
and not audited, even if another increment makes their batch need a review. Trunk breakage is not modeled: a batch verified
against an old base always integrates cleanly, unless a declared [conflict](#verification-retries-and-conflicts) stops it
before it integrates.

### Integration measures

Each run saves these measures once, as `integration.*`, over all work in the measurement window,
including work that was ready before it starts. An event counts in the window if it happens at or
after its start and before its end, which is also the horizon.

The first group accounts for every work increment. A pull-request run has these measures too,
because each pull request is one increment and its merge is its integration.

| Measure | What it covers | Undefined |
| --- | --- | --- |
| `open_increments_start` | Increments that were ready before the window and had neither integrated nor been abandoned before it. An increment that integrates exactly when the window starts is still open here. | - |
| `ready_increments` | Increments that become ready in the window. | - |
| `integrated_increments` | Increments whose batch integrates in the window, whenever they were ready. | - |
| `abandoned_increments` | Increments that leave in the window without integrating, before or after their batch closes. | - |
| `open_increments_end` | Increments that are still open at the horizon, also in a batch that packaging holds open. They are unfinished, neither integrated nor failed. | - |
| `ready_to_integration_*` | Seconds from the readiness of an increment to the integration of its batch, for each of the `integrated_increments`. It includes the wait until the batch closes. | `no_integrated_increments` |

In every run, `open_increments_start` + `ready_increments` = `integrated_increments` +
`abandoned_increments` + `open_increments_end`. `replications.jsonl` has the five numbers of every
run that was not truncated, so you can check this: in `batch_metrics.integration`, or for a
pull-request run in `metrics.all_work` as `wip_start`, `arrivals`, `merges`, `abandonments` and
`wip_end`. Runs with the same demand and replication have the same `ready_increments`. A trace lists
each batch with its increments.

The second group exists only with an integration policy. Its sample is the
`integrated_batches`: the batches that integrate in the window. Each counts with its whole
history, also the part before the window. A batch that integrated before the window, closed without
integrating or is still open gives no sample.

| Measure | What it covers | Undefined |
| --- | --- | --- |
| `integrated_batches` | The sample size of this group. | - |
| `bypassed_increments` | Those of the `integrated_increments` whose batch bypassed review. No human review is scheduled for them. | `no_review_bypass`, if the scenario declares no bypass |
| `batch_size_*` | Increments that the batch integrates. Those that left before do not count. | `no_integrated_batches` |
| `batch_age_*` | Seconds from the opening of the batch, when its first increment is ready, until packaging closes it. | `no_integrated_batches` |
| `branch_lifetime_*` | Seconds from the opening of the batch until it integrates: its age, plus verification, rework, blocking review and all waiting. | `no_integrated_batches`; with `direct_to_trunk`, always `no_pull_request_branch` |
| `open_batches_end` | Batches that are still open at the horizon, in packaging, verification, rework, review or a merge queue. | - |

The third group describes blocking review, and also exists only with an integration policy. It counts
batches and their reviews, not increments.

| Measure | What it covers |
| --- | --- |
| `blocking_review_queue_peak` | The most batches that wait for a blocking review at one time in the window, settled after all events at that time. A wait that takes no time does not count. |
| `blocking_review_queue_time_average` | The number of waiting batches averaged over the whole window. A wait that crosses an edge of the window counts with its part inside. |
| `completed_blocking_reviews` | Blocking reviews that complete in the window with an approval or requested changes, whenever the batch became ready. First and repeat reviews each count once, whatever the size of the batch. |
| `blocking_reviews_requesting_changes` | Those of the `completed_blocking_reviews` in which at least one increment requests changes. |

- **When a batch waits.** It waits from the moment it needs a blocking review until a reviewer starts it.
  With `direct_verification`, that moment is a passed verification. With `merge_queue`, it is the closing of the
  batch, or the end of a rework or conflict delay. Each repeat review is a new wait: after requested changes, a
  conflict, or an ejection from the merge queue for a failing increment. A batch that nobody can review waits
  until the horizon, unless all its increments leave.
- **When it does not wait.** A batch in packaging, verification, a retry, rework, a conflict delay or the merge
  queue does not count, nor does one that bypasses its review. A review that pauses because its reviewer is off
  duty has started, so its batch does not count either.
- **Increments that leave.** While others remain, the batch keeps its place and still counts as one. When the
  last one leaves, the wait ends at that moment. If the last one leaves during a review, the review ends without
  a result: it is not completed, and the batch was not waiting. An increment whose deadline is the moment its
  review would end leaves first.
- **Unfinished work.** A wait at the horizon counts up to it. A review that is unfinished at the horizon, or
  would end exactly there, is not completed.
- **Undefined.** All four have the reason `reviewed_after_integration` with `continuous_post_integration_review`,
  and `every_review_bypassed` with a bypass whose eligible fraction is one and audit fraction zero. Every other
  bypass allows a blocking review, so a run in which no batch happened to need one has zeros. Without
  any reviewer on duty, zero blocking reviews complete, while the batches that need one wait.

With the packaging `one_increment_per_batch`, `direct_verification`, no friction and no bypass that removes every
review, the first two and the last equal `all_work.queue_peak`, `all_work.queue_time_average` and
`all_work.requested_changes` of the same pull requests without a merge queue, apart from the
[documented differences](#differences-from-pull-request-runs). The batches in this
queue have not integrated yet. [`post_integration_review.waiting_items_*`](#measures-of-review-after-integration)
counts batches that have.

If the increment that opened a batch leaves while others remain, age and lifetime still count from
its readiness. A pull-request run gives the reason `no_integration_policy` for the second and third
group, and a truncated run gives `engine_truncated` for every measure. A count of zero means that
nothing of that kind happened in the window. A time of zero is a measured value, such as the age of a
batch that closes with its first increment.

`review_service` and `all_work.review_utilization` have the [same definitions as for pull
requests](#work-balance-and-reviewer-service). A visit of a batch demands the effort of the
increments it has when it enters the review queue, also if one leaves later. The other measures of
`all_work` and `new_ready` describe single pull requests. A run with an integration policy does
not have them, and gives the reason `not_a_pull_request_run`.

Read the measures with these limits in mind:

- Unfinished work has no time to integration and no lifetime. A growing backlog, or long batches in
  a short window, can therefore show short times. Read them beside `open_increments_end`.
- The time from ready to integration weighs every increment equally, and branch lifetime every
  batch. Of these two, use the first to compare policies.
- Lifetime ends at integration. It includes conflict delays before it, if the scenario declares
  [conflicts](#verification-retries-and-conflicts), and says nothing about deployment or release. [Pipeline measures](#pipeline-measures) cover the time after it.

### Measures of review after integration

Each run with `continuous_post_integration_review` saves these measures once, as
`post_integration_review.*`, over all review items in the measurement window, including items created
before it starts. An item is created when its batch integrates, so an item is one batch. The window
rule is the one above. Every other run gives the reason `no_post_integration_review`, never a zero, and a
truncated run gives `engine_truncated`.

| Measure | What it covers | Undefined |
| --- | --- | --- |
| `review_debt_start` | Items created before the window whose review had not completed before it. A review that completes exactly when the window starts still counts. | - |
| `created_items` | Items created in the window. It equals `integrated_batches`. | - |
| `completed_items` | Items whose review completes in the window, whenever they were created. It is the sample of `integration_to_review_completion_*` and the denominator of `reviews_with_findings`. | - |
| `review_debt_end` | Items that are unfinished at the horizon, waiting or in review. It is the sample of `review_debt_age_*`. | - |
| `unreviewed_increments_end` | The integrated increments in those items: integrated work that still awaits a completed review. | - |
| `review_debt_age_*` | Seconds from integration to the horizon for each item of `review_debt_end`, also for the part before the window. | `no_review_debt` |
| `started_reviews` | Items whose review starts in the window, whenever they were created and whether or not they complete. | - |
| `integration_to_review_start_*` | Seconds from integration to the start of the review, for each of the `started_reviews`. | `no_started_reviews` |
| `integration_to_review_completion_*` | Seconds from integration to the end of the review, for each of the `completed_items`. | `no_completed_reviews` |
| `reviews_with_findings` | Those of the `completed_items` in which at least one increment has a finding. | - |
| `waiting_items_peak` | The most items that wait for their review to start at one time, settled after all events at that time. Items in review do not count, nor does one whose review starts as it is created. | - |
| `waiting_items_time_average` | The number of waiting items averaged over the window. | - |

In every run, `review_debt_start` + `created_items` = `completed_items` + `review_debt_end`.
Reviewer time is in `review_service` and `all_work.review_utilization`, as for every run. An item
demands its effort when it is created.

- **Read the times beside the debt.** Items that no reviewer has started have no time to review start,
  and debt has no time to completion. When review falls behind, these times can therefore stay short or
  have no value while the debt grows. Without any review capacity they are undefined, never zero.
- **Faster integration here does not remove the review.** Each batch still needs its one review. Rework
  and repeat reviews after a finding are left out, so the demanded effort can be lower than with blocking
  review. Read `ready_to_integration_*` beside `review_debt_end`.
- **`waiting_items_*` count items after integration.** They are not the queue of batches that wait for a
  blocking review, which is `integration.blocking_review_queue_*`, nor one of pull requests, and are never
  compared with either.
- The measures do not show that unreviewed work is safe, or that a finding is a defect.

### Friction measures

Each run with an integration policy saves these measures once, as `friction.*`, with or without declared friction,
because verification can also fail without it. The window rule is the one [above](#integration-measures). A pull-request
run gives the reason `no_integration_policy` for all but the first, and a truncated run gives `engine_truncated`. A
measure of something that the scenario does not declare gives a reason, never a zero. A zero means that it did not
happen, which includes a declared probability of zero. With a merge queue, [some definitions differ](#queue-and-friction-measures-of-batches).

| Measure | What it covers | Undefined |
| --- | --- | --- |
| `attempts_per_integrated_increment` | Mean number of verification attempts of the batch that an increment integrated in, over the `integrated_increments`. All attempts of that batch count, with retries and also before the window. Work that has not integrated gives no sample. For a pull-request run it is `verification_attempts_per_merge`. | `no_integrated_increments` |
| `finished_attempts` | Attempts that end in the window with a result, whenever they started: passed, failed or flaked. It is the denominator of the next three. An attempt whose batch closed has no result. A restart after an increment left is the same attempt. | - |
| `failed_attempts` | Those of the `finished_attempts` with at least one failing increment. | - |
| `flaky_retries` | Those of the `finished_attempts` that flaked and were retried. Each retry starts in the same moment. | `no_flaky_verification`, if the scenario declares no `retries` |
| `exhausted_verifications` | Those of the `finished_attempts` that flaked as the last allowed attempt of a verification. | `no_flaky_verification` |
| `unfinished_attempts_end` | Attempts in progress at the horizon. They have no result, neither passed nor failed. | - |
| `conflicts` | Conflict checks in the window that stop a batch. All checks in the window are `conflicts` plus `integrated_batches`, so a conflict rate is `conflicts` divided by that sum. | `no_declared_conflicts`, if the scenario declares no `conflicts` |
| `conflict_delay_seconds` | Seconds of the window that batches spend in a conflict delay, added up over all batches, also those that never integrate. A delay that crosses an edge of the window counts with its part inside. | `no_declared_conflicts` |
| `conflict_delay_per_integrated_increment` | Mean seconds of conflict delay of the batch that an increment integrated in, over the `integrated_increments`. All delays of that batch count in full, also before the window. An increment without any counts as zero. | `no_declared_conflicts`, `no_integrated_increments` |
| `conflict_delays_unfinished_end` | Batches in a conflict delay at the horizon. | `no_declared_conflicts` |
| `curve_values` | Values read from response curves in the whole run. Unlike the other measures, this and the next one include warm-up, because what happens there shapes the window too. | `no_response_curve`, if the scenario declares no curve |
| `extrapolated_values` | Those of the `curve_values` whose input was outside the range of the curve. | `no_response_curve` |

- **Read the two means beside the open work.** They cover only work that integrated. A batch that keeps failing or
  conflicting is not in them, so high friction can show low means. `unfinished_attempts_end`,
  `conflict_delays_unfinished_end` and `integration.open_increments_end` show what is missing.
- **The means weigh increments, not batches.** Six increments in one batch that took two attempts give six samples of
  two. The mean is what an increment went through, not the number of checks that ran. For that, read
  `finished_attempts`.

### Queue and friction measures of batches

A run with `gate: merge_queue` saves the [merge queue measures](#merge-queue-measures) and the friction measures above.
The window rule and the treatment of unfinished work do not change. These definitions do:

| Measure | With this gate | Undefined |
| --- | --- | --- |
| `merge_queue.*` | An entry is one stay of a batch, and a merge is its integration. The sample of `enqueue_to_merge_*` and the denominator of `builds_per_merge` are the `integrated_batches`. Entries at the horizon are in `censored_entries`, with no time to merge. | As for pull requests |
| `merge_queue.member_left_builds`, `earlier_ejection_builds` | They also count builds that start again because one increment left a batch, although no entry left. | - |
| `merge_queue.flaky_retry_builds`, `retry_exhausted_ejections` | As for pull requests. | `no_flaky_verification`, if the scenario declares no `retries` |
| `merge_queue.merge_conflict_ejections` | As for pull requests. It equals `friction.conflicts`. | `no_declared_conflicts`, if the scenario declares no `conflicts` |
| `friction.finished_attempts`, `failed_attempts`, `flaky_retries`, `exhausted_verifications`, `unfinished_attempts_end` | They count attempts of one batch, and a build can hold several. Read the builds and ejections of the queue instead. | `verified_in_merge_queue`, in every run that is not truncated |
| `friction.attempts_per_integrated_increment` | Mean number of builds with a result that included the batch an increment integrated in, over the `integrated_increments`. Passed, failed and flaked builds count, also those before the window and those that repeat because of another batch. Invalidated builds do not. | `no_integrated_increments` |
| `friction.conflicts` | Entries that the conflict check ejects in the window. `merge_queue.started_entries` is not the number of checks: it also counts batches that passed the check before and returned, and cannot conflict anymore. Nor are `conflicts` plus `integrated_batches`, because a batch that passed the check can still be open at the horizon or be abandoned. | `no_declared_conflicts` |
| `friction.conflict_delay_*` | Unchanged. | Unchanged |

What the scenario does not declare has a reason instead of a zero. A zero can also mean that the settings rule an event
out: `bisect_builds` is always zero with `oracle_isolation`, and `superseded_ejections` in every run. A run without a queue keeps the reason
`no_merge_queue`.

### Pipeline measures

Each run with a pipeline saves these measures once, as `pipeline.*`, over all work in the measurement
window, including work that integrated and runs that started before it. The window rule is the one
[above](#integration-measures). A run without a pipeline gives the reason `no_pipeline`, never a zero,
and a truncated run gives `engine_truncated`. A run that reached the
[deployment limit](#deployment-pipeline) gives `deployment_limit_reached` for every one of them, also for
counts that were complete when it stopped.

| Measure | What it covers | Undefined |
| --- | --- | --- |
| `undeployed_increments_start` | Increments that integrated before the window and were not deployed before it. One that is deployed exactly when the window starts still counts. | - |
| `deployed_increments` | Increments deployed in the window, whenever they integrated. It is the sample of the two times and of the attempts below. | - |
| `undeployed_increments_end` | Increments that have integrated and are not deployed at the horizon, waiting or in a run. They are censored: neither deployed nor failed. | - |
| `ready_to_deployment_*` | Seconds from the readiness of an increment to its deployment, for each of the `deployed_increments`. | `no_deployed_increments` |
| `integration_to_deployment_*` | Seconds from the integration of an increment to its deployment, for each of the `deployed_increments`. | `no_deployed_increments` |
| `attempts_per_deployed_increment` | Mean number of attempts that carried an increment until it was deployed, over the `deployed_increments`. Failed runs and flaky retries count, also those before the window. | `no_deployed_increments` |
| `finished_runs` | Runs that end in the window, successful or failed, whenever they started. A run that is unfinished at the horizon has no result and does not count. | - |
| `increment_failure_runs`, `retry_exhausted_runs` | Those of the `finished_runs` that failed, by reason. | - |
| `run_failure_rate` | `increment_failure_runs` + `retry_exhausted_runs`, divided by `finished_runs`. | `no_finished_runs` |
| `increments_per_successful_run` | `deployed_increments` divided by the `finished_runs` that did not fail. | `no_successful_runs` |
| `blocked_seconds` | Seconds of the window that fall in a fix-forward delay, also if the delay began before the window. A delay that is still running at the horizon counts up to it. | - |

In every run that has these measures, `undeployed_increments_start` + `integration.integrated_increments` =
`deployed_increments` + `undeployed_increments_end`.

- **Replications at the deployment limit are missing, and they had the most failed or flaky attempts for one
  increment.** The values that remain come from replications with fewer failures, so they can look better than
  they are. Replications with more work reach the limit more often. If work differs between replications, counts of
  deployed increments can therefore look lower than they are, and times to deployment can err either way. The report
  gives the number of such replications in every pipeline table and marks the comparison incomplete.
- **Read the times beside the undeployed work.** Work that is not deployed has no time to deployment. When
  the pipeline is blocked or slow, these times can stay short or have no value while undeployed work grows.
- **The failure rate depends on what a run carries.** A run fails if any of its increments fails, so runs
  that carry more fail more often at the same probability per increment.
- **Blocked time is not all waiting time.** Work also waits for a run in progress and, with `scheduled`,
  for the next declared time. A run blocks once, however many of its increments fail, so larger runs can
  block for less time in total.

### What compares with a pull-request run

Each comparison saves paired deltas. A run with an integration policy, on either side, has these:

- **Increments** (`integrated_increments`, `open_increments_end`). They compare with any other run,
  because every run starts from increments and none is dropped or split.
- **Time from ready to integration** (`ready_to_integration_median`). It compares with any other
  run, because both sides have one sample per increment. For a pull request it is the
  ready-to-merge time.
- **Reviewer time** (`all_work.review_utilization`, and demanded and consumed `review_service`). It
  compares with any other run, because it describes the reviewers and not the items they review.
- **Branch lifetime** (`branch_lifetime_median`). It compares only two runs with an integration
  policy other than `direct_to_trunk`. A pull-request run and `direct_to_trunk` do not have it.

The four measures of blocking review (`blocking_review_queue_*`, `completed_blocking_reviews` and
`blocking_reviews_requesting_changes`) have no paired deltas. They count batches or reviews of batches, so
their unit changes with the packaging: a queue of four batches can hold more work than one of eight. A
pull-request run has its own queue and gives `no_integration_policy`. Compare reviewer time and the time
from ready to integration instead.

The [measures of review after integration](#measures-of-review-after-integration) have no paired
deltas either. The report shows them for each run, and lists the review debt of the runs again beside the
comparisons.

Two runs that both have a [pipeline](#pipeline-measures) also compare these. If either has none, the pair
is undefined with the reason `no_pipeline`. A pair in which either run reached the deployment limit has the
reason `deployment_limit_reached`, also if the other has no pipeline, but `engine_truncated` if the other run was
truncated. The deployment limit removes no pair from the other deltas. What is left of a run with many failures had
fewer of them, and can have had less work, so the pipeline deltas can favor either run:

- **Increments** (`deployed_increments`, `undeployed_increments_end`) and **times to deployment**
  (`ready_to_deployment_median`, `integration_to_deployment_median`). Each increment is the same unit in
  every run. A run that deploys less has a smaller sample of times, so read both together.
- **Blocked time** (`blocked_seconds`). Every run has one pipeline and the same window.

Two of the [friction measures](#friction-measures) compare, because both have one sample per integrated increment,
and an increment is the same unit in every run:

- **Attempts per integrated increment** (`attempts_per_integrated_increment`). It compares with any other run, also one
  of pull requests or without friction. In a pull-request run with a merge queue, attempts are the checks of a
  pull request outside the queue, including those after an ejection. Group builds and their flaky retries do not count,
  so the measure leaves out part of the verification of such a run. In a batch run with a merge queue, it counts
  those builds, because they are the only verification. **The two kinds of run therefore do not compare with each
  other**, and give `different_units`. A batch run with a queue does compare with batches under `direct_verification`:
  both sides say how often work was verified until it integrated, but a build can also repeat because of another batch.
  `direct_verification` verifies a batch again after every requested change and every conflict, while with a queue both
  come before the next build and add none. **Fewer attempts with a queue therefore do not mean fewer failures.** Pull
  requests without a queue are also verified again after every requested change.
- **Conflict delay per integrated increment** (`conflict_delay_per_integrated_increment`). It compares only two runs that
  declare conflicts. For any other pair, compare the time from ready to integration, which includes the delay.

The other friction measures have no paired delta. An attempt, a conflict and a second of conflict delay belong to a whole
batch, so with batches of different size they are different units. Fewer attempts with larger batches do not mean
less friction.

The other pipeline measures have no paired delta. A deployment run can carry any number of increments, so
`finished_runs`, the failed runs, `run_failure_rate` and `increments_per_successful_run` count different
units, like batches do. `attempts_per_deployed_increment` counts attempts, which are such units too.

No measure of a [merge queue](#merge-queue-measures) compares if an entry of either run is a batch. The time from enqueue
to merge has one sample per batch and `builds_per_merge` divides by batches, so larger batches would look slower or
costlier without being so. If both runs have a queue, the pair gives `different_units`, also with the same packaging. If
one has none, it gives `no_merge_queue`, or `different_units` for `builds_per_merge` of a batch run and a pull-request
run. Compare the time from ready to integration instead.

Counts of pull requests and batches are different units. Between a pull-request run and a batch run, these
differences are always undefined with the reason `different_units`:

- merges (`all_work.merges`), arrivals (`all_work.arrivals`) and the merge difference per added arrival
  (`merges_per_added_arrival`)
- open pull requests at the end (`all_work.wip_end`) and the average queue length (`all_work.queue_time_average`)
- checks per merge (`all_work.verification_attempts_per_merge`) and builds per merge
  (`merge_queue.builds_per_merge`), also if neither run has a queue

If both runs have a merge queue, `merge_queue.enqueue_to_merge_median` and
`friction.attempts_per_integrated_increment` join them. Two runs with an integration policy have no merges to compare
either, and give `not_a_pull_request_run`. Batch counts are not compared at all: batches of
different size are different units, and smaller batches would look like more output.

### Trade-offs of each scenario

A report with an integration policy puts the parts of the trade-off into one table per assumption set, with one
column for each scenario, also for runs of pull requests. It repeats saved values and computes nothing new:

| Part | Measures |
| --- | --- |
| Integration speed | `ready_to_integration_median` and `open_increments_end` |
| Deployment speed | `ready_to_deployment_median` and `undeployed_increments_end` |
| Deployment failure and fix-forward | `run_failure_rate` and `blocked_seconds` |
| Review debt | `review_debt_end`, `unreviewed_increments_end` and `review_debt_age_median` |
| Review bypass, if a scenario declares one or pull requests merge without one in more than about 5% of the runs | `bypassed_increments`, or `unreviewed_merges` for pull requests |
| Verification rework | `attempts_per_integrated_increment` |
| Queue builds | `merge_queue.builds` |
| Conflicts | `conflict_delay_per_integrated_increment` |

- **The table names no winner.** Scenarios are in alphabetical order, and nothing adds the rows up. A scenario
  that integrates sooner can leave more work without a review.
- **A missing value has its reason.** Measures that no scenario has are listed below the table.
- **Reviews and builds are counts of a whole run.** Batches differ in size, so compare unreviewed increments, not
  unfinished reviews, between runs that package differently. A build also takes as long for a large batch as for a
  small one.
- **Trunk breakage is missing from every column.** The table shows the builds of a queue as a cost, but not what
  they prevent.

### Directions of comparisons with an integration policy

If at least two assumption sets compare the same two scenarios, the report shows the sign of the median paired delta
per set for these measures: integrated increments, time from ready to integration, attempts and conflict delay per
integrated increment, deployed increments, time from ready to deployment and blocked time. They are the parts of the
trade-off that have a paired delta. Attempts need declared friction in one of the two runs, conflict delay needs
declared conflicts in both, and the last three need a pipeline in both.

- **Left out because another measure covers them:** open and undeployed increments at the end mostly mirror the
  integrated and deployed ones, and branch lifetime and the time from integration to deployment are parts of the times
  above. Demanded review service is the review effort that work asks for, and consumed service and utilization describe
  the use of the declared duty. None of them is a side of the trade-off.
- **Left out because no paired delta is saved:** review debt, bypassed increments, queue builds and
  the run failure rate.
- **More is not better.** Each measure keeps its own direction, and the report never combines them.
- **Each set shows its pairs**, such as `3 of 10 pairs, 7 lost to a limit`. A direction can rest on few pairs. Pairs
  lost to a limit had a run that was engine-truncated or, for deployment measures, reached the deployment limit. Such
  runs tend to have the most repeated work, so the other pairs can point another way.

If a measure is higher under one set and lower under another, the report calls it a reversal and names the inputs
that differ between those sets, such as `active_service` or `loops.verification_seconds`. Measure these before you rely
on either direction. If the sets differ only in safety limits, such as `loops.max_review_visits`, the report says to
raise the limits instead. If several inputs differ, the report cannot tell which one caused the reversal; add a set that
changes one of them alone. A reversal ranks no policy, and no reversal does not mean that a result is robust.

## Validation

Implementation verification, historical descriptive validation, and intervention
validation are separate gates. Passing a baseline fit is not causal validation.
Nothing here establishes that simulated policy effects match the outcomes of
actual changes.

## Initialization

Warm-up starts from empty. A warm-up length is a configuration choice, not a
guarantee of steady state, especially under overload. merge-carlo does not claim a
faithful forecast initialized from a team's exact partially completed reviews.

## Duty calendars

Duty windows are declared availability, not measured active review effort.
The calendar primitive materializes weekly windows and explicit dated absences;
it does not infer working hours or automatically apply regional holidays.
Capacity scenarios replace named calendars completely and append individual
reviewer absences without changing arrivals. These are declared assumptions;
more capacity is not a claim of productivity gain. Naive ambiguous and
nonexistent local boundaries are rejected before simulation; offset-aware
absence boundaries explicitly select UTC instants.
UTC intervals depend on the time-zone rules in use. See
[calendar semantics](calendars.md) for the exact boundary and warm-up rules.

## Congestion

A load sweep is a set of explicit scenarios. Any threshold crossing is
conditional on the model, horizon, chosen backlog threshold, calendars, and
service assumptions. There is no universal saturation point and no proven phase
transition.

## Offline demo

The demo uses two invented weekly datasets and one base assumption set, with
constant assumed active service. Full sensitivity has not been run; the demo
cannot establish robustness across assumptions. Its baseline, additive demand,
replacement, duty extension, reviewer absence and hypothetical bypass scenarios
illustrate the model, not measured team behavior. Replacement changes origin
without an assumed effort difference. The example inputs live inside
`resolved-scenarios.json`, not a collected SQLite dataset or fitted model.

## Privacy

This tool handles potentially sensitive employee and repository metadata even
without source code. Use it only on data you are authorized to analyze.
Pseudonymized data is not necessarily anonymous: small teams and distinctive
activity can still be identifiable. Reports default to repository and cohort
aggregates and provide no individual ranking.
