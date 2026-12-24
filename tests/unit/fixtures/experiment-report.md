# Experiment report — SYNTHETIC

## Question and evidence status — SYNTHETIC

How do declared workload and review-capacity scenarios change conditional review-system outcomes?

Validation: not_performed. Requested replications per assumption/scenario: 10. Comparison incomplete: true. Policy ranking disabled: 2 of 20 runs engine-truncated, which marks the whole comparison incomplete.

Replication counts per assumption/scenario. An engine-truncated run contributes no outcome values, including merges before truncation; zero usable runs leave outcomes undefined, never zero.

| Assumption | Scenario | Requested | Usable | Engine-truncated |
| --- | --- | --- | --- | --- |
| low | baseline | 10 | 10 | 0 |
| low | load | 10 | 8 | 2 |

## Scenario comparison — SYNTHETIC

Load-response metrics: run-level median [central 90% range], not pooled PR observations. Undefined runs are excluded explicitly; null is not zero. Review clocks, open work and reviewer service follow in their own tables.

| Assumption | Scenario | Population.metric | Median [5%, 95%]; defined/requested |
| --- | --- | --- | --- |
| low | load | all&#95;work&#46;merges | 3 [1, 9]; 8/10 defined |
| low | load | all&#95;work&#46;backlog&#95;exceeded | 0 [0, 1]; 8/10 defined |

### Review clocks and open work

Each run has its own median and p95 over pull requests. The cells give the median [5%, 95%] of these run values. Clocks marked (count) are counts; all others are in seconds. Active review is simulated reviewer service, based on assumed effort; the other times are elapsed time. The first two clocks cover first reviews decided in the window; a decision approves or requests changes. Reviewed merges are pull requests merged in the window after human review. For each of them, ready to first review start plus first review start to merge gives ready to merge, but medians and p95s need not add up. The time after the first review start also includes repeat queue waits, author response, off-duty time, rechecks and the coordination delay before merge, so it is not review effort. Initial verification covers all checks before the first review; author response covers fixes after failed checks and after requested changes. Fixes for checks that fail before the first review come before the first review start. Open work is every ready pull request until merge or closure. An arrival sees the open work just before any event at its time. all&#95;work includes pull requests already open when the window starts; new&#95;ready covers only those that became ready in it, so its arrivals do not see older ones.

| Assumption | Scenario | Population | Clock | Median | p95 | Sample size per run | Undefined runs |
| --- | --- | --- | --- | --- | --- | --- | --- |
| low | load | all&#95;work | Ready to first review start | null (not&#95;recorded) | null (not&#95;recorded) | null (not&#95;recorded) | 10 of 10 (not&#95;recorded: 10) |
| low | load | all&#95;work | Ready to first human decision | null (not&#95;recorded) | null (not&#95;recorded) | null (not&#95;recorded) | 10 of 10 (not&#95;recorded: 10) |
| low | load | all&#95;work | Ready to merge, with bypassed merges | null (not&#95;recorded) | null (not&#95;recorded) | 3 [1, 9] | 10 of 10 (not&#95;recorded: 10) |
| low | load | all&#95;work | Reviewed merges: ready to merge | null (not&#95;recorded) | null (not&#95;recorded) | null (not&#95;recorded) | 10 of 10 (not&#95;recorded: 10) |
| low | load | all&#95;work | Reviewed merges: ready to first review start | null (not&#95;recorded) | null (not&#95;recorded) | null (not&#95;recorded) | 10 of 10 (not&#95;recorded: 10) |
| low | load | all&#95;work | Reviewed merges: first review start to merge | null (not&#95;recorded) | null (not&#95;recorded) | null (not&#95;recorded) | 10 of 10 (not&#95;recorded: 10) |
| low | load | all&#95;work | Reviewed merges: initial verification | null (not&#95;recorded) | null (not&#95;recorded) | null (not&#95;recorded) | 10 of 10 (not&#95;recorded: 10) |
| low | load | all&#95;work | Reviewed merges: first queue wait | null (not&#95;recorded) | null (not&#95;recorded) | null (not&#95;recorded) | 10 of 10 (not&#95;recorded: 10) |
| low | load | all&#95;work | Reviewed merges: repeat queue waits | null (not&#95;recorded) | null (not&#95;recorded) | null (not&#95;recorded) | 10 of 10 (not&#95;recorded: 10) |
| low | load | all&#95;work | Reviewed merges: active review | null (not&#95;recorded) | null (not&#95;recorded) | null (not&#95;recorded) | 10 of 10 (not&#95;recorded: 10) |
| low | load | all&#95;work | Reviewed merges: completed visits (count) | null (not&#95;recorded) | null (not&#95;recorded) | null (not&#95;recorded) | 10 of 10 (not&#95;recorded: 10) |
| low | load | all&#95;work | Reviewed merges: author response | null (not&#95;recorded) | null (not&#95;recorded) | null (not&#95;recorded) | 10 of 10 (not&#95;recorded: 10) |
| low | load | all&#95;work | Open work seen by arrivals (count) | null (not&#95;recorded) | null (not&#95;recorded) | null (not&#95;recorded) | 10 of 10 (not&#95;recorded: 10) |
| low | load | new&#95;ready | Ready to first review start | null (not&#95;recorded) | null (not&#95;recorded) | null (not&#95;recorded) | 10 of 10 (not&#95;recorded: 10) |
| low | load | new&#95;ready | Ready to first human decision | null (not&#95;recorded) | null (not&#95;recorded) | null (not&#95;recorded) | 10 of 10 (not&#95;recorded: 10) |
| low | load | new&#95;ready | Ready to merge, with bypassed merges | null (not&#95;recorded) | null (not&#95;recorded) | null (not&#95;recorded) | 10 of 10 (not&#95;recorded: 10) |
| low | load | new&#95;ready | Reviewed merges: ready to merge | null (not&#95;recorded) | null (not&#95;recorded) | null (not&#95;recorded) | 10 of 10 (not&#95;recorded: 10) |
| low | load | new&#95;ready | Reviewed merges: ready to first review start | null (not&#95;recorded) | null (not&#95;recorded) | null (not&#95;recorded) | 10 of 10 (not&#95;recorded: 10) |
| low | load | new&#95;ready | Reviewed merges: first review start to merge | null (not&#95;recorded) | null (not&#95;recorded) | null (not&#95;recorded) | 10 of 10 (not&#95;recorded: 10) |
| low | load | new&#95;ready | Reviewed merges: initial verification | null (not&#95;recorded) | null (not&#95;recorded) | null (not&#95;recorded) | 10 of 10 (not&#95;recorded: 10) |
| low | load | new&#95;ready | Reviewed merges: first queue wait | null (not&#95;recorded) | null (not&#95;recorded) | null (not&#95;recorded) | 10 of 10 (not&#95;recorded: 10) |
| low | load | new&#95;ready | Reviewed merges: repeat queue waits | null (not&#95;recorded) | null (not&#95;recorded) | null (not&#95;recorded) | 10 of 10 (not&#95;recorded: 10) |
| low | load | new&#95;ready | Reviewed merges: active review | null (not&#95;recorded) | null (not&#95;recorded) | null (not&#95;recorded) | 10 of 10 (not&#95;recorded: 10) |
| low | load | new&#95;ready | Reviewed merges: completed visits (count) | null (not&#95;recorded) | null (not&#95;recorded) | null (not&#95;recorded) | 10 of 10 (not&#95;recorded: 10) |
| low | load | new&#95;ready | Reviewed merges: author response | null (not&#95;recorded) | null (not&#95;recorded) | null (not&#95;recorded) | 10 of 10 (not&#95;recorded: 10) |
| low | load | new&#95;ready | Open work seen by arrivals (count) | null (not&#95;recorded) | null (not&#95;recorded) | null (not&#95;recorded) | 10 of 10 (not&#95;recorded: 10) |

Bypassed merges have no review start, so the clocks of reviewed merges leave them out. Closed and unfinished pull requests have no merge.

| Assumption | Scenario | Population | Reviewed merges | Bypassed merges | Closed without merge | Open at the end | Open work, time average |
| --- | --- | --- | --- | --- | --- | --- | --- |
| low | load | all&#95;work | null (not&#95;recorded) | null (not&#95;recorded) | null (not&#95;recorded) | null (not&#95;recorded) | null (not&#95;recorded) |
| low | load | new&#95;ready | null (not&#95;recorded) | null (not&#95;recorded) | null (not&#95;recorded) | null (not&#95;recorded) | null (not&#95;recorded) |

### Work balance and reviewer service

Both tables cover all work in the measurement window, including pull requests already open when it starts. In every run, open at the start plus arrivals, less merges and closures without merge, gives open at the end. The cells give the median [5%, 95%] over usable runs, which need not add up; the first section counts these runs. Work left open describes this window only; it does not show what happens later or what limits the flow.

| Assumption | Scenario | Open at the start | Arrivals | Merges | Closed without merge | Open at the end |
| --- | --- | --- | --- | --- | --- | --- |
| low | load | null (not&#95;recorded) | null (not&#95;recorded) | 3 [1, 9] | null (not&#95;recorded) | null (not&#95;recorded) |

All columns except utilization are in seconds. Queue wait adds up the time pull requests spend in the review queue during the window. Demanded service is the full assumed effort of every visit that enters the queue in the window, even if it does not finish there. Consumed service is the review done in the window, also for visits that entered earlier, so either can be larger. Service on repeat visits is the part of consumed service after a pull request's first visit. Utilization is consumed service divided by duty. Without duty it is undefined, but work still waits.

| Assumption | Scenario | Queue wait | Duty | Utilization | Demanded service | Consumed service | Service on repeat visits |
| --- | --- | --- | --- | --- | --- | --- | --- |
| low | load | null (not&#95;recorded) | null (not&#95;recorded) | null (not&#95;recorded) | null (not&#95;recorded) | null (not&#95;recorded) | null (not&#95;recorded) |

## Uncertainty and robustness — SYNTHETIC

Monte Carlo estimation error is separate from run-to-run variation and assumption uncertainty. Named assumption sets are not a probability distribution. All probabilities below are conditional on the model and the named assumption set. More merges is a direction, not a policy recommendation.

| Assumption | Scenario | Paired merge delta | Relative delta | Runs with more merges |
| --- | --- | --- | --- | --- |
| low | load | null [null, null]; 0/10 defined | null [null, null]; 0/10 defined | 0/0; null [95% Wilson: null, null] |

Backlog threshold exceedance (strictly above the declared threshold):

- low / load / all&#95;work&#46;backlog&#95;exceeded: 3/8; 0.375 [95% Wilson: 0.14, 0.69]

### Merge difference per added arrival

Each difference is the named run minus the run it is compared with. In each replication, the difference in all-work merges is divided by the difference in arrivals. This needs more arrivals in the window of the named run, and two runs that differ only in additive demand: same assumption set, duty, review bypass and merge queue. Otherwise the pair is undefined. The value can be negative or above one, for example when work moves across the edges of the window. It is not a probability and does not count resolved issues. The cells give the median [5%, 95%] over the pairs defined for that column, so dividing the two differences need not give the last value.

| Assumption | Scenario | Compared with | Merge difference | Arrival difference | Merge difference per added arrival | Undefined pairs |
| --- | --- | --- | --- | --- | --- | --- |
| low | load | low / baseline | null [null, null]; 0/10 defined | null (not&#95;recorded) | null (not&#95;recorded) | not&#95;recorded: 10 |

## Assumptions and data coverage — SYNTHETIC

Training cutoff: not supplied. See model-card.json for provenance and resolved-scenarios.json for exact parameters, calendars, local timezone and UTC bounds. Effort is assumed active service, never observed elapsed delay.

- engine&#95;truncated
- exploratory&#95;only

## Interpretation — SYNTHETIC

The model covers CI-before-review, one-required-review, a central FIFO queue and declared duty. It does not emulate branch protection. Latencies are completion-conditioned; read them alongside unresolved work and fixed-horizon shares. Warm-up from empty does not guarantee steady state. Truncated runs are excluded, never converted to favorable zero outcomes. Assumption-sensitive differences call for measuring active effort and availability, not selecting a winner. Historical fit is not causal validation. Removing review also removes modeled requested changes; flow differences are not net engineering benefit. No real GitHub action is taken.

defect_escape_rate: null; security_risk_change: null; policy_safety: null (reason for each: unsupported_in_v0_1).

## Reproduction — SYNTHETIC

manifest.json records versions, SHA-256 content hashes, seed, RNG scheme and evidence status. replications.jsonl and paired-deltas.jsonl preserve run-level values and undefined reasons. traces.jsonl contains only requested sampled engine diagnostics, not a full transition log. Re-render with merge_carlo.reporting.render_report(Path(results_directory)); this only reads artifacts. Reconstruct an Experiment manually from resolved-scenarios.json, including demand_kinds, then call merge_carlo.artifacts.write_experiment; there is no automatic replay loader. Reproducibility is limited to the locked reference environment, not arbitrary library versions or hardware. Metadata may remain identifiable; share only authorized data.
