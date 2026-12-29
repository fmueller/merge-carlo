# Configuration contracts

`merge-carlo schema --out out/schemas` writes versioned Draft 2020-12 JSON
Schemas for assumption and scenario YAML, and for [quality signals](quality-signals.md). The destination must be empty or
absent; publication is staged so a failure does not leave a partial schema set.
Repeated exports from the same application version are byte-identical.

The matching data-only examples are [`examples/assumptions.yaml`](../examples/assumptions.yaml),
[`examples/scenarios.yaml`](../examples/scenarios.yaml),
[`examples/merge-queue.yaml`](../examples/merge-queue.yaml),
[`examples/integration-policies.yaml`](../examples/integration-policies.yaml),
[`examples/deployment-pipeline.yaml`](../examples/deployment-pipeline.yaml),
[`examples/review-policies.yaml`](../examples/review-policies.yaml) with
[its assumptions](../examples/review-policies-assumptions.yaml),
[`examples/verification-friction.yaml`](../examples/verification-friction.yaml) with
[its assumptions](../examples/verification-friction-assumptions.yaml),
[`examples/batch-merge-queue.yaml`](../examples/batch-merge-queue.yaml) with
[its assumptions](../examples/batch-merge-queue-assumptions.yaml), and
[`examples/quality-signals.yaml`](../examples/quality-signals.yaml). Configuration is
limited to one megabyte, loaded with PyYAML's safe loader, and validated by
strict Pydantic models. Unknown keys, Python object tags, invalid schema
versions, non-finite numbers, and values outside their declared domains are
rejected. Configuration values are never evaluated and cannot name a Python
class or shell command to invoke.

## How a file is checked

An invalid file exits with code 2 before anything is simulated or written. The message names the
file, the key or line, and the problem. These rules catch mistakes that plain YAML hides:

- **Write each key once.** YAML would keep only the last value, so a second `assumptions:` block
  would drop every set of the first. This applies at every level.
- **A key beside `<<` replaces the merged value.** To merge several blocks, write one list, as in
  `<<: [*first, *second]`. If several of them set the same key, the first one wins, as YAML defines.
  Some other YAML tools let the last one win. A key beside `<<` avoids the question.
- **Leave a section out if you do not use it.** An empty `merge_queue:`, `integration:`, `pipeline:`
  or `friction:` is rejected, and so is an empty `retries:` or `conflicts:` in `friction`.
- **Write numbers without quotes**, and write `1` or `0` instead of `yes` or `no`.
- **Write an exponent with a point and a sign**, as in `1.0e+2`. YAML reads `1e2` as text.
- **Quote local times**, as in `"15:00:00"`. YAML reads `15:00` as a number. Pipeline times have at
  most six decimals. Duty windows accept more, as version 0.1.1 did, but ignore the rest.
- **Write absences as dates, not numbers.** A number would count as seconds since 1970.

The first two rules also cover the [attribution file](cohort-collection.md#the-attribution-file) of `collect`,
and so do the limits on file size and aliases and the refusal of the rare forms listed
[below](#when-a-file-version-changes). That file has no `schema_version`. Because it lists accounts of people,
messages about it show no value from it, and a key only if merge-carlo knows it.

Some problems show only when `simulate` combines the files with the model, such as two different calendars
with one name. The message then starts with the name of the file that declares the cause, or of both files.
Problems in the model name no file. Neither do the limits on the work and the summary of a whole run, which
depend on several inputs.

Messages show a control character in a name as an escape, such as `\x1b`. They leave out the middle of a name
of more than 80 characters, so search the file for its first characters. Saved files and reports keep the
full name.

### Limits on attempts and aliases

`max_review_visits`, `max_verification_attempts`, `max_build_attempts`, `max_queue_attempts`,
`max_builds` and `max_deployment_attempts` can be **at most 10,000**. These are safety limits: a run
that reaches one stops and gives no result. The exception is `max_deployment_attempts`: such a run keeps
everything except its [pipeline measures](limitations.md#pipeline-measures). The default is 100 where
there is one. With a failure probability of 0.99, 10,000 attempts in a row have a chance of about 10⁻⁴⁴, so a higher limit changes
no realistic result. If your file has one, write `10000`.

The time grows with the limit. When every attempt fails and takes no time, one replication reached
10,000 in 0.4 to 4.3 seconds on a 2-CPU Linux machine, for pull requests, batches and both queue
gates. Twenty pull requests that failed at the same moment took 19 seconds. With a limit of 100,000,
one pull request needed 24 seconds for its review visits. At that pace, 1,000,000,000 takes days.

`friction.retries.max_attempts` and `max_run_attempts` have no upper bound, because the limits above
also stop those attempts.

Aliases such as `*effort` can repeat a block as often as you like, but the file may have **at most
3,000,000 keys, values and entries** when each alias and merge is written out. A text of up to 100
characters counts as one, and in a longer text every four further characters count as one more. A
character outside ASCII counts as 6 or 12, which is its length in the saved JSON. Each character of a
`!!binary` text counts as 5. A valid file without aliases stays below the limit because it has at most
one megabyte. A list of 10,000 values can serve 299 assumption sets. A [saved
summary](artifacts.md#summary-size-limit) holds about 1,000 pairs of set and scenario, so with four or
more scenarios, counting the baseline, it is the tighter limit for such sets.

Near the limit of 3,000,000 entries, files of 22 to 401 KB took 2 to 3 seconds and at most 391 MiB in
total. With names of 100 characters, one needed 465 MiB and saved a `resolved-scenarios.json` of 53 MB.
Before the limit, a 422 KB file needed 2.3 GiB, and one name of 500,000 characters that 990 calendars shared
made that saved file 495 MB. To stay below the limit, shorten the repeated list or text, or split the sets
over several files.

**A name can have at most 1,000 characters.** `paired-deltas.jsonl` and other saved files repeat names for
each replication, so before the limit a 285 KB file with long names wrote 2.7 GB.

**The times and sizes in this section are examples, not upper bounds.** Files of almost one megabyte without
aliases took 11 to 19 seconds and up to 636 MiB. Twenty pull requests that reached 10,000 review
visits took 53 seconds.

The exported schemas hold the limits of single keys and lists, such as 100,000 values in
`active_service.seconds`, except these:

- A file has at most one megabyte, and at most 3,000,000 keys, values and entries, counted as
  described above.
- A block has at most 100 keys, more than any block can use.
- A whole number has at most 4,300 digits. Python writes no longer one, so a run with a longer `root_seed`
  could not be saved.
- A base-60 number has at most 10,000 characters. YAML reads `1:30` as such a number, here 90. The time
  to read one grows with the square of its length: 400 KB took 11 seconds.
- Blocks and lists inside each other can be some hundred levels deep.
- A whole number is written without a decimal point. The schemas also accept `5.0`, but merge-carlo accepts it
  only in `trace_replications`.
- A number that may have decimals must be finite, so `.inf`, `.nan` and numbers above about 1.8 × 10³⁰⁸ are refused.
- A `timezone` must be in the time-zone database, such as `Europe/Berlin`.
- A date must exist, so `2026-02-30` is refused. For `observation_start` and absences, the schemas check only that
  the text starts like a date, such as `2026-09-07`, and that `observation_start` has no UTC offset. They leave out
  `format: date-time`, which needs an offset and would refuse valid files.
- In the `fit` of a curve and in quality signals, a time and an offset are required. The schemas say so with
  `format: date-time`, which some tools ignore. Others accept only the full form, such as `2026-01-31T09:00:00Z`,
  although merge-carlo also reads shorter ones, such as `2026-01-31 09:00Z`. The times of quality signals must also be
  in the years 1 to 9999 in UTC.
- The `evidence` of a fitted curve must be more than blank space.
- Text must be valid Unicode. Escapes such as `"\ud83d\ude00"`, which some JSON tools write for an emoji, are
  refused. Write the character itself.

The schemas also do not hold rules that relate several values. Examples are unique names and numbers, the
increasing `at` of curve points, `min_group_size` with `max_group_size`, and a reviewer's `calendar`, which must be
declared. So a file that fits the schema can still be refused.

## Durations and effort sensitivity

Active review service uses only positive constant, lognormal, or empirical
duration distributions. Lognormal `median_seconds` is the median and `sigma` is
the log-space standard deviation; it is not a mean-and-sigma parameterization.

Each named assumption set may apply a finite positive `effort_multiplier`.
Composition is explicit:

```text
effective active-service seconds =
    max(1, ceil(sampled active-service seconds × effort_multiplier × effort_factor))
```

`effort_factor` is one unless the set [overrides it for the pull request's
origin](#override-assumptions-by-declared-origin).

The product is rounded once. Constant and empirical effort use the decimal values
as written: 2.4 seconds times 1.5 gives 4, and 900 seconds times 1.1 gives 990. A
lognormal sample is computed, so rounding up can add a second even when `sigma` is
zero.

Both factors are assumed sensitivity parameters, not observed
productivity effects. Zero is not valid active review service. Zero delays are
permitted only for coordination phases such as verification, author response,
and post-approval merge coordination.

## Simulate named assumption sets

```bash
merge-carlo simulate --model models/repository/model.json \
  --scenarios configs/scenarios.yaml --assumptions examples/assumptions.yaml \
  --out out/sensitivity
```

Each named set runs every scenario on the same pull requests and random draws, so
differences between sets come from the assumptions. The order of sets in the file
changes nothing. Without `--assumptions`, `simulate` runs one set named `base`
with the model's `review_effort.human` distribution and no revisions, abandonment
or coordination delay.

With `--assumptions`, a set's `active_service` replaces the model's review effort
for pull requests of every origin. Fields you leave out use their defaults, not
values from the model. The validation status in a later report still describes the
model with its own effort, not these sets; the report says so.

This YAML file is not the JSON file of calibration assumptions that `calibrate`
and `prepare-validation` take. An invalid file exits with code 2, names the first
problem and writes nothing. Some extreme values, such as a very large `sigma`,
pass this check and fail during the run instead. The command still exits with code
2 and names the file and the set. It leaves no bundle, but a newly created parent directory of
`--out` can remain.

## Override assumptions by declared origin

A set can give pull requests of one origin their own requested-change
probabilities and scale their active effort per visit. Pass this file to
`simulate --assumptions` to separate more effort per visit from extra review
rounds at the same demand. The numbers are invented:

```yaml
schema_version: 1
assumptions:
  - name: neutral
    active_service: &effort {kind: lognormal, median_seconds: 900, sigma: 0.4}
    loops: &loops {author_response_seconds: 3600, first_change_probability: 0.3, repeat_change_probability: 0.1}
  - name: effort-only
    active_service: *effort
    loops: *loops
    origin_overrides:
      - {origin: ai, effort_factor: 1.5}
  - name: extra-rounds-only
    active_service: *effort
    loops: *loops
    origin_overrides:
      - {origin: ai, repeat_change_probability: 0.4}
  - name: combined
    active_service: *effort
    loops: *loops
    origin_overrides:
      - {origin: ai, repeat_change_probability: 0.4, effort_factor: 1.5}
```

To compare the sets with each other at one demand, copy
[`examples/scenarios.yaml`](../examples/scenarios.yaml) and [declare the
comparisons](#compare-chosen-runs) in the copy:

```yaml
comparisons:
  - run: {assumption: effort-only, scenario: additive-ai}
    compared_with: {assumption: neutral, scenario: additive-ai}
  - run: {assumption: extra-rounds-only, scenario: additive-ai}
    compared_with: {assumption: neutral, scenario: additive-ai}
  - run: {assumption: combined, scenario: additive-ai}
    compared_with: {assumption: neutral, scenario: additive-ai}
```

Save the sets as `configs/origin-sets.yaml` and the scenarios as
`configs/origin-scenarios.yaml`. You also need a `model.json`; [these
steps](calibration.md#from-a-collected-dataset-to-a-report) produce one from a collected
dataset. Then run:

```bash
merge-carlo simulate --model models/repository/model.json \
  --scenarios configs/origin-scenarios.yaml --assumptions configs/origin-sets.yaml \
  --out out/origin-overrides
```

**Extra review rounds can show a median change of zero here.** The shipped example measures
one week and has one duty day a week. Only a few repeat visits happen in it, and the
override changes only those of `ai` pull requests. More duty days alone may not change
the zero, and more added demand alone can leave even less time for repeat visits. A longer
`horizon_days`, or more demand together with more duty days, gives more of them.

The report names each set whose values differ from the shared ones, with the origin
and those values. It leaves out a neutral override.

`origin` is `human`, `ai`, `non_ai_automation` or `unknown`. An origin may appear
once per set; a second entry is rejected. `first_change_probability` and
`repeat_change_probability` replace the values in `loops`, and a field you leave
out keeps the shared value. `effort_factor` multiplies the sampled effort together
with `effort_multiplier`, before the one rounding step. All other assumptions,
including abandonment, stay shared.

The origin is the one the calibrated model or the demand scenario declares.
merge-carlo never infers it, and `unknown` is its own origin. Collected work stays
`unknown` unless you [declare origins](cohort-collection.md), and an override has no
effect when no pull request has its origin. Pull requests that `additive_ai` adds,
or that `replacement_ai` reassigns, use the `ai` override. Replacement can then
change effort and rework, not only the label.

`model-card.json` marks each override field as `assumptions_file` if you wrote it in the
override, and as `default` otherwise. `default` therefore does not mean a built-in number:
a probability you left out has the value of your `loops`.

Overrides keep the random draws. Changing only `repeat_change_probability` keeps the
draw and the probability of each first visit, so a first visit that finishes in both
sets has the same outcome. Extra visits take review time. A first visit can
therefore start at another time, go to another reviewer, miss the end of the window,
or never finish because the pull request is abandoned first. If a pull request needs
more than `max_review_visits`, that replication stops and gives no result.

## Scenario semantics

The baseline is implicit and cannot be named as a scenario. Additive AI demand
adds an assumed fraction of a sampled baseline week; replacement AI demand
reassigns an assumed fraction of known-human arrivals without changing unknown
or non-AI automation origins. Scenarios may also replace named duty calendars,
declare reviewer absences, or configure hypothetical review bypass. These are
inputs to the model, not measured team behavior or policy recommendations. A scenario can
also [add a merge queue](#add-a-merge-queue) or [integrate work in
batches](#compare-integration-policies).
Additive demand fractions are finite and bounded at `1000`; the runner also
accounts for their amplified proposal counts in its estimated-work limit before
constructing a schedule.

## Compare chosen runs

Each scenario is compared with the baseline of its own assumption set. To compare
other runs, add a `comparisons` list to the scenario file. Added to
[`examples/scenarios.yaml`](../examples/scenarios.yaml) and run with
`--assumptions examples/assumptions.yaml`, this asks what shorter duty changes when
demand has already grown, and what higher review effort changes at that demand:

```yaml
scenarios:  # add to the existing ones
  - name: additive-short-duty
    demand: {kind: additive_ai, fraction: 0.25}
    calendars:
      - name: review-duty
        timezone: Europe/Berlin
        windows:
          - {name: weekday-morning, weekday: 0, start: "09:00:00", end: "12:00:00"}
comparisons:
  - run: {assumption: base, scenario: additive-short-duty}
    compared_with: {assumption: base, scenario: additive-ai}
  - run: {assumption: higher-effort, scenario: additive-ai}
    compared_with: {assumption: base, scenario: additive-ai}
```

Each side names an assumption set and a scenario, and `baseline` is allowed on
either side. Without `--assumptions`, the only set is `base`. Every delta is `run`
minus `compared_with` in the same replication. Pull requests that both runs have
share their random draws; added demand gives one side extra ones. The list
replaces the default comparisons, so also list each comparison with a baseline
that you still want. All scenarios run and keep their own metrics either way. The
order of the list changes nothing, and it holds at most 1,000 comparisons, or
fewer above 1,000 replications: comparisons times replications may not exceed
1,000,000. `prepare-validation` ignores the list.

An unknown name, a run compared with itself, a repeated comparison or an empty list
exits with code 2 before anything runs or is written.

Besides merges, each comparison saves paired deltas for arrivals, open work at the
end of the window, time-average queue length, the medians of first-review and
ready-to-merge time, review utilization, demanded and consumed review service,
verification attempts per merge, with a merge queue the median time from enqueue to
merge and the builds per merge, four [integration
measures](limitations.md#what-compares-with-a-pull-request-run), and five measures of a
[pipeline](limitations.md#what-compares-with-a-pull-request-run).
The report shows them when the file has a list. For two pull-request runs it always shows
the arrival difference beside the merge difference per added arrival, and for a run with an
integration policy it always shows the measures that compare. A pair is undefined, with
a reason, when either run has no usable value. Runs that count different units, here
pull requests and batches, are never compared by count; [comparing integration
policies](#compare-integration-policies) says what does compare. A comparison between
two assumption sets shows sensitivity to the assumptions, not the effect of a change. If
the scenarios differ too, the delta mixes both.

## Cross added demand with changed effort

To separate more pull requests from less effort per visit, run two assumption sets
that differ only in effort. The 20% reduction is invented; replace it with your own
assumption:

```yaml
schema_version: 1
assumptions:
  - name: current-effort
    active_service: &effort {kind: lognormal, median_seconds: 900, sigma: 0.4}
  - name: reduced-effort
    active_service: *effort
    effort_multiplier: 0.8
```

Then replace `scenarios` in [`examples/scenarios.yaml`](../examples/scenarios.yaml)
and add `comparisons`. They compare each change and the combination with the unchanged
run, and added demand with its own baseline at reduced effort. `replacement-ai` is a
control with a fixed number of pull requests. Its differences are zero unless a set
overrides assumptions for `ai` or `human` work:

```yaml
scenarios:
  - name: additive-ai
    demand: {kind: additive_ai, fraction: 0.25}
  - name: replacement-ai
    demand: {kind: replacement_ai, fraction: 0.25}
comparisons:
  - run: {assumption: current-effort, scenario: additive-ai}
    compared_with: {assumption: current-effort, scenario: baseline}
  - run: {assumption: reduced-effort, scenario: baseline}
    compared_with: {assumption: current-effort, scenario: baseline}
  - run: {assumption: reduced-effort, scenario: additive-ai}
    compared_with: {assumption: current-effort, scenario: baseline}
  - run: {assumption: reduced-effort, scenario: additive-ai}
    compared_with: {assumption: reduced-effort, scenario: baseline}
  - run: {assumption: current-effort, scenario: replacement-ai}
    compared_with: {assumption: current-effort, scenario: baseline}
```

Save the sets as `configs/effort-sets.yaml` and the scenarios as
`configs/effort-scenarios.yaml`. With a `model.json` from [these
steps](calibration.md#from-a-collected-dataset-to-a-report), run:

```bash
merge-carlo simulate --model models/repository/model.json \
  --scenarios configs/effort-scenarios.yaml --assumptions configs/effort-sets.yaml \
  --out out/demand-and-effort
```

These sets declare no requested changes, so there are no repeat visits. If you add them,
only a few happen in the shipped example, which measures one week and has one duty day a
week. Extra review rounds [can then show a median change of
zero](#override-assumptions-by-declared-origin).

The report shows the [work balance, reviewer service and merge difference per added
arrival](limitations.md#work-balance-and-reviewer-service). That last value exists
only for pairs that differ in additive demand alone, here the first and the fourth.

## Add a merge queue

A scenario can put a [merge queue](limitations.md#merge-queue) between approval and merge.
[`examples/merge-queue.yaml`](../examples/merge-queue.yaml) covers a queue with group size
one, larger groups, parallel builds, both isolation rules, and a queue combined with added
demand, shorter duty, an absence and review bypass. All of its numbers are invented:

```bash
merge-carlo simulate --model models/repository/model.json \
  --scenarios examples/merge-queue.yaml --out out/merge-queue
```

This part of it shows the pattern:

```yaml
scenarios:
  - name: queue-size-1
    merge_queue: &one
      build_seconds: [900]
      member_failure_probability: 0.05
      merge_conflict_probability: 0.02
      basis:
        build_seconds: synthetic
        member_failure_probability: synthetic
        merge_conflict_probability: synthetic
  - name: queue-size-4
    merge_queue: &four {<<: *one, max_group_size: 4}
  - name: added-demand
    demand: &demand {kind: additive_ai, fraction: 0.25}
  - name: added-demand-queue
    demand: *demand
    merge_queue: *four
comparisons:
  - run: {assumption: base, scenario: queue-size-1}
    compared_with: {assumption: base, scenario: baseline}
  - run: {assumption: base, scenario: queue-size-4}
    compared_with: {assumption: base, scenario: queue-size-1}
  - run: {assumption: base, scenario: added-demand-queue}
    compared_with: {assumption: base, scenario: added-demand}
```

`merge_queue` declares the whole policy of its scenario. A scenario without it, and the
baseline, merge without a queue. With an integration policy, [batches enter the
queue](#put-batches-through-a-merge-queue) instead of pull requests. `<<: *one` is plain YAML: it copies the values of another
queue, and the keys beside it replace some of them. It copies `basis` too, and a new `basis`
replaces the whole copied one, so declare it again when a new value has another source.

| Key | Allowed | Default |
| --- | --- | --- |
| `build_seconds` | List of build times of zero or more seconds, all equally likely. One value is constant. | required |
| `max_group_size` | Whole number from 1 | 1 |
| `min_group_size` | Whole number from 1 to `max_group_size` | 1 |
| `max_wait_seconds` | Zero or more seconds | 0 |
| `max_concurrent_builds` | Whole number from 1 | 1 |
| `member_failure_probability`, `merge_conflict_probability`, `flake_probability` | 0 to 1. Rejected with `integration`. | 0 |
| `isolation` | `oracle_isolation` or `bisect` | `oracle_isolation` |
| `max_build_attempts` | Whole number from 1 to 10,000; counts the first build and its flaky retries. Rejected with `integration`. | 3 |
| `max_queue_attempts`, `max_builds` | Whole number from 1 to 10,000; safety limits per pull request or batch | 100 |
| `basis` | For any key above that you set: `observed`, `derived`, `proxy`, `assumed` or `synthetic` | `assumed` |

`basis` records where a value comes from and changes no result. `model-card.json` lists the
basis of every queue value and whether you declared the value.

Before you compare queues:

- **Compare like with like.** By default each scenario is compared with the baseline, so a
  queue with added demand would mix both changes. Declare a comparison with the same demand,
  duty, absence and bypass without a queue, as above.
- **Keep the failure and conflict probabilities equal.** Scenarios then share the same
  failing changes, whatever their group size, concurrency or isolation. With flaky builds,
  different groups can still lead to different failures.
- **Use a constant build time, or many replications.** When build times vary, runs with
  different group sizes mostly draw different ones, so a single paired run can favor either
  size by chance. In a check with invented build times of 300 or 900 seconds, groups of five
  were faster than groups of four on average, but slower in 8.5% of the runs.
- **Set a wait with a minimum group size.** `min_group_size` has no effect with the default
  `max_wait_seconds` of zero, because a smaller group then starts at once.
- **Read `oracle_isolation` as an optimistic bound.** It finds every failing member at once.
- **Do not read a queue's added time or builds as a net loss.** Trunk breakage, which a queue
  exists to prevent, is not modeled with or without one. The report repeats this beside the
  numbers.

[Merge queue measures](limitations.md#merge-queue-measures) defines what the report shows.

## Compare integration policies

A scenario can package the arriving work into batches and take each batch through
verification into trunk, with human review [before, after or not at
all](#choose-when-work-is-reviewed). Every arrival is one work increment. The policies
therefore share the same work and random draws, and differ only in what you declare.
[`examples/integration-policies.yaml`](../examples/integration-policies.yaml) compares
short-lived with long-lived pull requests, alone and with added demand, shorter duty and an
absence. All of its numbers are invented:

```bash
merge-carlo simulate --model models/repository/model.json \
  --scenarios examples/integration-policies.yaml --out out/integration-policies
```

This part of it shows the pattern:

```yaml
scenarios:
  - name: short-lived
    integration: &short
      policy: short_lived_pull_request
      packaging:
        rule: bounded
        batch_sizes: [1, 2, 3]
        max_batch_size: 2
        batch_age_seconds: [14400, 28800]
        max_batch_age_seconds: 28800
        cadence_seconds: 86400
        basis: &invented
          batch_sizes: synthetic
          max_batch_size: synthetic
          batch_age_seconds: synthetic
          max_batch_age_seconds: synthetic
          cadence_seconds: synthetic
      gate: direct_verification
      review: blocking_review
  - name: long-lived
    integration:
      <<: *short
      policy: long_lived_pull_request
      packaging:
        rule: bounded
        batch_sizes: [4, 6, 8]
        max_batch_size: 8
        batch_age_seconds: [259200, 604800]
        max_batch_age_seconds: 604800
        cadence_seconds: 1209600
        basis: *invented
comparisons:
  - run: {assumption: base, scenario: short-lived}
    compared_with: {assumption: base, scenario: long-lived}
```

`policy`, `packaging`, `gate` and `review` are separate choices, and all four are required.
**`short_lived_pull_request` and `long_lived_pull_request` are only names.** The packaging you
declare makes the difference; with the same packaging, gate, merge queue, review, bypass, pipeline and friction they give the same
results. The third policy,
`direct_to_trunk`, has no pull-request branch and needs a [review that does not block
integration](#choose-when-work-is-reviewed).

`gate` is `direct_verification`, which verifies each batch on its own, or `merge_queue`, which sends it
through a [merge queue](#put-batches-through-a-merge-queue).

`packaging` has one of two rules. `{rule: one_increment_per_batch}` closes every batch with its
first increment and takes no other key. `rule: bounded` closes a batch at its size, its age or
the next cadence boundary, whichever comes first:

| Key | Allowed | Default |
| --- | --- | --- |
| `batch_sizes` | List of increment counts from 1, all equally likely. One value is constant. | required |
| `max_batch_size` | Whole number from 1 | required |
| `batch_age_seconds` | List of positive times that a batch may stay open, all equally likely | required |
| `max_batch_age_seconds` | Positive seconds | required |
| `cadence_seconds` | Whole number from 1; closes every open batch at multiples of this time after the run start, warm-up included | no cadence |
| `basis` | For any key above that you set: `observed`, `derived`, `proxy`, `assumed` or `synthetic` | `assumed` |

Each batch draws one size and one age. **A drawn value above its maximum is lowered to the
maximum, not rejected.** In the example, a drawn size of 3 becomes 2, so two of three
short-lived batches have a limit of 2. A maximum below every listed value makes that limit the
same for every batch. The report shows the limits after this step. `basis` changes no result;
`model-card.json` lists it.

Demand, calendars, absences and assumption sets work as in other scenarios.
[Loop limits, effort and delays](limitations.md#what-happens-to-a-batch) then apply to
batches.

Some choices are rejected before anything runs, with a message that names them:

- **Invalid.** `direct_to_trunk` with `blocking_review`, unless `bypass` removes every review;
  `bypass` with continuous review; `gate: merge_queue` without `merge_queue`, and `merge_queue` with
  `gate: direct_verification`; a `merge_queue` that sets a [value which batches take from
  elsewhere](#put-batches-through-a-merge-queue); `pipeline` or `friction` without `integration`; and `direct_to_trunk` with a [friction
  curve](#declare-a-response-curve) over the age of the branch.
- **Not modeled for batches.** An assumption set with a `coordination_seconds` above zero, or
  with an origin override that changes a value. A file can then not run any scenario with
  `integration` under that set, so use a separate assumptions file. An override that repeats the
  shared values is accepted.

Before you compare policies:

- **Compare one policy with another.** By default each scenario is compared with the baseline,
  in which every arrival is its own pull request. Declare the pair you want, as above, with the
  same demand, duty and absence on both sides.
- **Read increments, not batches.** A batch is not a pull request, and a batch of six is not a
  batch of one, so batch counts are never subtracted. [What
  compares](limitations.md#what-compares-with-a-pull-request-run) lists the measures that do.
- **Use a warm-up longer than the largest age limit, and not a multiple of a long cadence.**
  Otherwise the window starts before long-lived batches have settled, or in the moment when the
  cadence closes all of them.
- **Know what favors batches.** One verification attempt takes the same time for a batch of any size. After
  requested changes, a batch keeps its passed verification, while a pull request draws it again and can fail.
  To compare without the second difference, declare single pull requests as `{rule: one_increment_per_batch}`.
- **Do not read the results as safety.** Trunk breakage is not modeled. Add
  [friction](#add-verification-retries-and-conflicts) to model flaky verification and conflicts.

[Integration measures](limitations.md#integration-measures) defines what the report shows.

## Choose when work is reviewed

In a scenario with `integration`, `review` and `bypass` decide whether a batch is reviewed before it
integrates, afterwards, or not at all:

| Declared | What happens | Policies |
| --- | --- | --- |
| `review: blocking_review` | A batch integrates after its review. Requested changes cause rework and another review. | The two pull-request policies |
| `review: continuous_post_integration_review` | A batch integrates when its verification passes, or when it merges from a merge queue. It then waits for one review, which changes nothing about the integration. | All three |
| `review: blocking_review` with `bypass` | A batch gets no human review if every increment in it is eligible and none is audited. Every other batch gets a blocking review. | The two pull-request policies; `direct_to_trunk` only with `{eligible_fraction: 1, audit_fraction: 0}` |

[`examples/review-policies.yaml`](../examples/review-policies.yaml) compares them over the same work
and the same packaging, also with an absence, with added demand, and with both while nobody reviews.
[Its assumptions file](../examples/review-policies-assumptions.yaml) sets the verification time, the
rework delay and how often a review finds something. All numbers in both files are invented:

```bash
merge-carlo simulate --model models/repository/model.json \
  --scenarios examples/review-policies.yaml \
  --assumptions examples/review-policies-assumptions.yaml --out out/review-policies
```

This part of it shows the pattern:

```yaml
scenarios:
  - name: review-first
    integration: &review-first
      policy: short_lived_pull_request
      packaging:
        rule: bounded
        batch_sizes: [1, 2, 3]
        max_batch_size: 3
        batch_age_seconds: [14400, 28800]
        max_batch_age_seconds: 28800
        basis:
          batch_sizes: synthetic
          max_batch_size: synthetic
          batch_age_seconds: synthetic
          max_batch_age_seconds: synthetic
      gate: direct_verification
      review: blocking_review
  - name: trunk-then-review
    integration:
      <<: *review-first
      policy: direct_to_trunk
      review: continuous_post_integration_review
  - name: some-bypass
    bypass: {eligible_fraction: 0.6, audit_fraction: 0.1}
    integration: *review-first
  - name: trunk-no-review
    bypass: {eligible_fraction: 1, audit_fraction: 0}
    integration:
      <<: *review-first
      policy: direct_to_trunk
comparisons:
  - run: {assumption: base, scenario: trunk-then-review}
    compared_with: {assumption: base, scenario: review-first}
```

**Review debt grows in `away-trunk-then-review`.** Both reviewers are away for the last three of four weeks, and
half as much work arrives on top. Batches still integrate, so each one adds a review that nobody does. In the report,
`Review after integration` shows the debt at the start and at the end and its age, and `Trade-offs of each scenario` shows
it beside the time to integration. In `away-review-first`, the same work stays open instead. The absence, like every
other number in the file, is invented: it makes the effect visible with any model that has weekly arrivals, and says
nothing about how fast debt grows in your team.

`bypass` stands beside `integration`, as in a scenario of pull requests. **Always set
`eligible_fraction` in a scenario file.** Without it, only work that an operator labeled is eligible,
and simulated arrivals have no labels, so nothing bypasses review. The file stays valid, but `simulate` then says that
no review is bypassed and names these scenarios. The report says so too, under `Question and evidence status`.
This also applies to scenarios of pull requests. An `eligible_fraction` of 0 is a declared choice and gives no message.

Before you compare review policies:

- **Read the review debt first.** With review after integration, a batch does not wait for a
  reviewer before it integrates, so times to integration are short by construction. The report shows the integrated work that nobody has
  reviewed yet, and shows it again beside the comparisons.
- **A finding costs nothing here.** Under blocking review, a requested change causes rework and
  another review. After integration, the same draw is only counted, because remediation is not modeled.
  The comparison therefore favors review after integration.
- **A bypass removes review, it does not postpone it.** Bypassed work is never reviewed and is not
  review debt. The results do not say whether leaving it unreviewed is safe.
- **Integration is neither deployment nor release.** Add a [pipeline](#add-a-deployment-pipeline) to
  model the way to production.

[Review after integration](limitations.md#review-after-integration) and [review bypass for
batches](limitations.md#review-bypass-for-batches) give the exact rules, and [measures of review after
integration](limitations.md#measures-of-review-after-integration) defines what the report shows.

## Add a deployment pipeline

A scenario with `integration` can also take integrated work to production. `pipeline` declares when a
deployment run starts, how long it takes, how often it fails and how long a failure blocks the next run.
[`examples/deployment-pipeline.yaml`](../examples/deployment-pipeline.yaml) compares deploying whenever
integrated work waits with two schedules, and a slower, less reliable pipeline across three integration policies.
All of its numbers are invented:

```bash
merge-carlo simulate --model models/repository/model.json \
  --scenarios examples/deployment-pipeline.yaml --out out/deployment-pipeline
```

This part of it shows the pattern:

```yaml
scenarios:
  - name: small-each
    integration: &small
      policy: short_lived_pull_request
      packaging:
        rule: bounded
        batch_sizes: [1, 2, 3]
        max_batch_size: 3
        batch_age_seconds: [14400, 28800]
        max_batch_age_seconds: 28800
        basis:
          batch_sizes: synthetic
          max_batch_size: synthetic
          batch_age_seconds: synthetic
          max_batch_age_seconds: synthetic
      gate: direct_verification
      review: blocking_review
    pipeline: &each
      trigger: per_integration
      duration_seconds: [900, 1200, 1800]
      increment_failure_probability: 0.03
      flake_probability: 0.05
      max_run_attempts: 3
      fix_forward_seconds: 7200
      basis: &invented-pipeline
        trigger: synthetic
        duration_seconds: synthetic
        increment_failure_probability: synthetic
        flake_probability: synthetic
        max_run_attempts: synthetic
        fix_forward_seconds: synthetic
  - name: small-daily
    integration: *small
    pipeline:
      <<: *each
      trigger: scheduled
      cadence_seconds: 86400
      basis: {<<: *invented-pipeline, cadence_seconds: synthetic}
comparisons:
  - run: {assumption: base, scenario: small-daily}
    compared_with: {assumption: base, scenario: small-each}
```

`pipeline` stands beside `integration` and works with every integration policy, gate and review. **A scenario without `integration` cannot have a pipeline**, and is rejected with a message that
says so. To deploy single pull requests, give the scenario an integration policy with
`{rule: one_increment_per_batch}`. A pipeline changes nothing about the integration, so two
scenarios that differ only in it integrate the same work at the same times.

| Key | Allowed | Default |
| --- | --- | --- |
| `trigger` | `per_integration` starts a run when integrated work waits and no run or fix-forward delay is in progress. `scheduled` starts one only at declared times. | required |
| `cadence_seconds` | Whole number from 1; runs can start at multiples of this time after the run start, warm-up included | only with `scheduled` |
| `calendar` | `timezone` and a list of `times`, each with `weekday` (Monday is 0) and a local time `at` | only with `scheduled` |
| `duration_seconds` | List of durations of one attempt, zero or more seconds, all equally likely. One value is constant. The word `calibrated` takes the [observed durations](calibration.md#deployment-pipeline) of the model instead. | required |
| `increment_failure_probability` | 0 to 1, for each increment | required |
| `flake_probability` | 0 to 1, for each attempt of a run | required |
| `max_run_attempts` | Whole number from 1; counts the first attempt of a run and its flaky retries | required |
| `fix_forward_seconds` | Zero or more seconds after a failed run in which nothing deploys | required |
| `max_deployment_attempts` | Whole number from 1 to 10,000; safety limit on the attempts that carry one increment. A replication that needs more keeps its integration, review and friction results but has no pipeline measures, and marks the comparison incomplete | 100 |
| `basis` | For any key above that you set: `observed`, `derived`, `proxy`, `assumed` or `synthetic`. Leave out `duration_seconds` if it is `calibrated`, because the model states its basis. | `assumed` |

`scheduled` needs exactly one of `cadence_seconds` and `calendar`. A calendar looks like this:

```yaml
trigger: scheduled
calendar:
  timezone: Europe/Berlin
  times:
    - {weekday: 0, at: "10:00:00"}
    - {weekday: 3, at: "15:00:00"}
```

A local time that a daylight-saving change skips or repeats on a date of the run is rejected before
anything runs, as for duty. A time outside that hour keeps its local hour across the change.

merge-carlo has no default speed or failure rate. `basis` changes no result; `model-card.json` lists it.

**With `duration_seconds: calibrated`**, `simulate` uses the durations that `calibrate` derived from deployments. It
stops with the reason if the model has none. No other key accepts the word, because [the history does not establish the
other values](calibration.md#deployment-pipeline). `calibrated_pipeline_values` in `model-card.json` names each scenario
that uses them, with the number of measured attempts and whether the history was complete.

Before you compare pipelines:

- **Declare the time of one attempt**, not the time from integration to deployment. That one includes
  waiting, which the model adds itself. Duration is elapsed time, never effort.
- **Read the undeployed work first.** Work that has not reached production has no time to deployment, so a
  blocked pipeline can show short times.
- **Check the replications at the deployment limit.** The report counts them beside the pipeline measures. The
  other replications had fewer failures, so the values that remain can look better than they are.
- **Compare over many replications.** Scenarios share which increments fail. If they group work differently
  or start runs at other times, they can draw other durations and flakes. How many depends on the load.
- **Do not compare run counts or failure rates as output.** A run can carry one increment or twenty, and one
  that carries more fails more often.
- **Fix-forward is only a delay.** It is not modeled coding effort. Rollback, runner capacity and feature
  activation are not modeled either, and reaching production does not mean that users received a change.

[Deployment pipeline](limitations.md#deployment-pipeline) gives the exact rules, and [pipeline
measures](limitations.md#pipeline-measures) defines what the report shows.

## Add verification retries and conflicts

A scenario with `integration` can also declare friction: verification that flakes and is retried, and batches that
conflict with trunk and wait. merge-carlo has no default for either. **It assumes no relationship between friction and the
size or age of a batch. You declare one, or none.**
[`examples/verification-friction.yaml`](../examples/verification-friction.yaml) compares fixed friction with none,
and friction that depends on age, size or intervening integrations.
[Its assumptions file](../examples/verification-friction-assumptions.yaml) sets the verification time, the rework delay
and how often an increment fails. All numbers and relationships in both files are invented:

```bash
merge-carlo simulate --model models/repository/model.json \
  --scenarios examples/verification-friction.yaml \
  --assumptions examples/verification-friction-assumptions.yaml --out out/verification-friction
```

This part of it shows the pattern:

```yaml
scenarios:
  - name: small-smooth
    integration: &small
      policy: short_lived_pull_request
      packaging:
        rule: bounded
        batch_sizes: [1, 2, 3]
        max_batch_size: 3
        batch_age_seconds: [14400, 28800]
        max_batch_age_seconds: 28800
        basis: &invented
          batch_sizes: synthetic
          max_batch_size: synthetic
          batch_age_seconds: synthetic
          max_batch_age_seconds: synthetic
      gate: direct_verification
      review: blocking_review
  - name: small-fixed
    integration: *small
    friction: &fixed
      retries:
        flake_probability: 0.1
        max_attempts: 3
        basis: {flake_probability: synthetic, max_attempts: synthetic}
      conflicts:
        probability: 0.05
        delay_seconds: [3600, 10800]
        basis: {probability: synthetic, delay_seconds: synthetic}
  - name: small-by-age
    integration: *small
    friction: &by-age
      conflicts:
        probability:
          input: branch_age_seconds
          points:
            - {at: 0, value: 0.01}
            - {at: 86400, value: 0.05}
            - {at: 432000, value: 0.2}
        basis: {probability: synthetic}
```

`friction` stands beside `integration` and works with every integration policy, gate, review, bypass and pipeline.
**A scenario without `integration` cannot have friction**, and is rejected with a message that says so. To model single
pull requests, give the scenario an integration policy with `{rule: one_increment_per_batch}`.
Declare `retries`, `conflicts` or both. What you leave out is not modeled.

| Key | Allowed | Default |
| --- | --- | --- |
| `retries.flake_probability` | 0 to 1, or a curve. For each verification attempt, or build of a merge queue, in which no increment fails. | required |
| `retries.max_attempts` | Whole number from 1; counts the first attempt of a verification, or build of a merge queue, and its flaky retries | required |
| `conflicts.probability` | 0 to 1, or a curve. For each increment, when its batch would integrate or when its group in a merge queue starts. | required |
| `conflicts.delay_seconds` | List of at least one duration of zero or more seconds, all equally likely, or a curve. One value is constant. | `author_response_seconds` |
| `basis` in either part | For any key of that part that you set: `observed`, `derived`, `proxy`, `assumed` or `synthetic` | `assumed` |

A flaky attempt is repeated at once and takes `verification_seconds` again. When the last allowed attempt flakes, the
batch returns after `author_response_seconds`. After a conflict it returns after `delay_seconds`, **which replaces
`author_response_seconds` and is not added to it**, and is verified again. With blocking review, it is also reviewed again.
`verification_seconds`, `verification_failure_probability` and `max_verification_attempts` stay in the assumptions file.
**`max_verification_attempts` counts flaky retries too**, over the whole life of a batch. With a [merge
queue](#put-batches-through-a-merge-queue), the builds of the queue replace the attempts.

### Declare a response curve

A curve replaces a fixed value and gives it over one `input`:

| `input` | What it is when the value is needed |
| --- | --- |
| `branch_age_seconds` | Seconds since the first increment of the batch was ready. Rejected with `direct_to_trunk`, which has no branch. |
| `batch_size` | Increments in the batch, without those that were abandoned |
| `intervening_integrations` | Batches that integrated since the batch opened or, after a conflict, since it was rebased. Those at that same moment do not count. |

`points` lists at least two pairs of `at` and `value`, with `at` increasing. Values between two points lie on the straight
line between them. **Outside the points, the curve keeps the value of the nearest one, and the result is labeled as
extrapolated.** The report counts how often that happened. In the example, long-lived branches can grow older than the
five days that the curve covers.

A curve whose basis is `observed`, `derived` or `proxy` was fitted from history. merge-carlo does not fit curves, and
rejects such a curve as unsupported unless you supply its evidence and the later history on which it was tested:

```yaml
input: branch_age_seconds
points: [{at: 0, value: 0.01}, {at: 86400, value: 0.05}]
fit:
  evidence: "conflict study of repository A, 412 pull requests"
  training_cutoff: "2026-06-30T00:00:00+00:00"
  holdout_end: "2026-08-31T00:00:00+00:00"
  holdout_status: pass
```

The holdout runs from `training_cutoff` to `holdout_end`. A curve that did not pass it is rejected too; declare an explicit
assumption instead. **merge-carlo saves and shows what `fit` says, but does not check it.** With the basis `assumed` or
`synthetic`, leave `fit` out.

Before you compare friction:

- **Do not read it as quality or productivity.** A verification failure, a flake or a conflict is a workflow event. It is not
  evidence of a defect or a measure of developer productivity.
- **Declare elapsed time, not effort.** Delays use no reviewer time. Do not declare the observed lifetime of a branch or
  pull request as a conflict delay, because it includes waiting that the model adds itself.
- **The same conflict probability weighs more on large batches.** One conflicting increment stops the whole batch.
- **Read the open work too.** Work that never integrates is missing from the means per increment.
- **Try several curves.** A result that depends on an invented relationship shows what to measure, not which policy is better.

[Verification retries and conflicts](limitations.md#verification-retries-and-conflicts) gives the exact rules, and
[friction measures](limitations.md#friction-measures) defines what the report shows.

## Put batches through a merge queue

A scenario with `integration` can send its batches through a merge queue. Set `gate: merge_queue`, and declare the
queue with [`merge_queue`](#add-a-merge-queue) beside `integration`. An entry of the queue is then a batch, also with
`direct_to_trunk`, which has no pull request. **The builds of the queue are the only automated verification.** Nothing
verifies the batch before them.
[`examples/batch-merge-queue.yaml`](../examples/batch-merge-queue.yaml) compares both gates, once with review after
integration and once with a blocking review, and compares both isolation rules.
[Its assumptions file](../examples/batch-merge-queue-assumptions.yaml) sets the rework delay and how often an increment
fails. All numbers in both files are invented:

```bash
merge-carlo simulate --model models/repository/model.json \
  --scenarios examples/batch-merge-queue.yaml \
  --assumptions examples/batch-merge-queue-assumptions.yaml --out out/batch-merge-queue
```

This part of it shows the pattern:

```yaml
scenarios:
  - name: trunk-direct
    integration: &trunk
      policy: direct_to_trunk
      packaging: &small
        rule: bounded
        batch_sizes: [1, 2, 3]
        max_batch_size: 3
        batch_age_seconds: [14400, 28800]
        max_batch_age_seconds: 28800
        basis:
          batch_sizes: synthetic
          max_batch_size: synthetic
          batch_age_seconds: synthetic
          max_batch_age_seconds: synthetic
      gate: direct_verification
      review: continuous_post_integration_review
    friction: &friction
      retries:
        flake_probability: 0.05
        max_attempts: 3
        basis: {flake_probability: synthetic, max_attempts: synthetic}
      conflicts:
        probability: 0.03
        delay_seconds: [3600]
        basis: {probability: synthetic, delay_seconds: synthetic}
  - name: trunk-queue
    integration: &trunk-queue {<<: *trunk, gate: merge_queue}
    merge_queue: &queue
      build_seconds: [1800]
      max_group_size: 4
      max_concurrent_builds: 2
      isolation: bisect
      basis:
        build_seconds: synthetic
        max_group_size: synthetic
        max_concurrent_builds: synthetic
        isolation: synthetic
    friction: *friction
comparisons:
  - run: {assumption: base, scenario: trunk-queue}
    compared_with: {assumption: base, scenario: trunk-direct}
```

The gate and `merge_queue` need each other. **Each event has one source, and it is the same with both gates:**

| Event | Where you declare it |
| --- | --- |
| An increment fails its verification | `verification_failure_probability` in the assumptions file |
| An increment conflicts with trunk, and how long the batch then waits | `friction.conflicts` |
| A build flakes, and how many builds in a row may flake | `friction.retries` |
| Rework after a failure or requested changes | `author_response_seconds` in the assumptions file |
| Time of a build, groups, slots, isolation and safety limits | `merge_queue` |

`member_failure_probability`, `merge_conflict_probability`, `flake_probability` and `max_build_attempts` in
`merge_queue` would give an event a second source. **With `integration` they are rejected, even at their default**, and
the message names the right place. If `<<` copies such a key, copy from a queue without it, because `null` does not
remove a key. `verification_seconds` and `max_verification_attempts` in the assumptions file have
no effect on a batch with this gate, because one file can serve scenarios with both gates. The report says so.
`max_queue_attempts` and `max_builds` limit such a batch instead.

Before you compare gates:

- **Do not read a queue's added time or builds as a net loss, or the run without one as safe.** Trunk breakage, which
  a queue exists to prevent, is not modeled with either gate. The report repeats this beside the comparisons.
- **Read the time from ready to integration.** It has one sample per increment, so it compares across gates and
  packaging. Queue times and builds per merge are per batch, and have no difference between two runs.
- **Declare the same friction and failures on both sides**, as above. With fixed probabilities, the same
  increments then fail and conflict, unless the horizon or an abandonment cuts work off. With a curve, only the random
  draws are shared. Flakes and varying build times depend on the grouping and differ by chance.
- **Do not read fewer attempts with a queue as fewer failures.** `direct_verification` verifies a batch
  again after every requested change and every conflict. With a queue, both come before the next build.
- **Declare the time of one build**, not the time from entering the queue to integration. That one includes waiting,
  which the model adds itself. It is elapsed time, never effort.

[Merge queue for batches](limitations.md#merge-queue-for-batches) gives the exact rules, and [merge queue
measures](limitations.md#merge-queue-measures) defines what the report shows.

## Persisted execution

The scenario document may include an `execution` section for the persisted
`simulate` command:

```yaml
execution:
  observation_start: "2026-09-07T00:00:00"
  horizon_days: 7
  warmup_days: 7
  root_seed: 42
  replications: 200
  calendars:
    - name: review-duty
      timezone: Europe/Berlin
      windows:
        - name: weekday-morning
          weekday: 0
          start: "09:00:00"
          end: "17:00:00"
  reviewers:
    - name: reviewer
      calendar: review-duty
```

`observation_start` is a naive local time in the calibrated model timezone;
the command rejects offset-bearing values rather than guessing. The runner
records the resulting UTC bounds and elapsed seconds. A scenario calendar replaces
the named base calendar; an absence names one of the declared reviewers.

| Key | If you leave it out |
| --- | --- |
| `observation_start` | An error. Only without the whole `execution` section does the run start at midnight of the day of the training cutoff. |
| `horizon_days`, `warmup_days` | 7 each |
| `root_seed`, `replications` | 42 and 200 |
| `trace_replications`, the replications whose traces are saved | None |
| `fixed_horizon_seconds`, the deadline of the fixed-horizon shares | 86,400, one day |
| `backlog_threshold`, for the share of runs that exceed it | 0 |
| `calendars` | The calendars that the scenarios declare. Without any, nobody is on duty. |
| `reviewers` | The reviewers named in scenario absences, or else one `reviewer`, on the first calendar by name |

Declare calendars and reviewers yourself, because they decide the review capacity.

## When a file version changes

Scenario, assumption and [quality signals](quality-signals.md) files are inputs that people write
and keep. This rule decides when their `schema_version` changes. What a run saves follows the
[artifact rule](artifacts.md#reading-older-artifacts) instead, and the two versions
are independent.

1. A file that a released version accepted stays valid and keeps its meaning,
   except where point 4 allows a stricter check. With the same model, it gives the
   same results until the [model
   version](artifacts.md#when-the-model-version-changes) changes.
2. Version 1 stays when you add an optional key or a new allowed value, such as
   another `kind`. Leaving the key out must mean exactly what the file meant before.
   `comparisons`, `origin_overrides`, `merge_queue`, `integration`, `pipeline` and `friction` are such keys.
3. Removing or renaming a key, making one required, or changing a default, unit or
   meaning needs the next version. The loader then accepts both versions and reads
   an older file with its old meaning. It never guesses the version from the keys.
   `merge-carlo schema` exports a schema for each version it accepts.
4. A stricter check can stay in version 1 only if it rejects files that the exported
   schema already rejected, that repeat a key, that could not finish a run, or that
   exceed a documented resource limit. Such a limit must prevent excessive time,
   memory or file size and stay far above normal use, like the
   [summary size limit](artifacts.md#summary-size-limit). It may not restrict what a
   file can express. Name the change in `CHANGELOG.md`.

   Rare forms that version 0.1.1 accepted are an exception and stay refused:

   - a duty time written as `!!binary`
   - extra keys in a text written as `!!str {=: ...}`, if they break a rule for blocks, such as a key that is
     repeated or not text, or more than 100 keys, or if they hold a list or block tagged as a number
   - a merged block, or a block or list inside it, that breaks such a rule, even if other keys replace it
   - a merged `!!set` of numbers that has `true` beside `1`, depending on their order
   - a block that has a block around it as a value or merges it there, even if other keys replace that value.
     A block may merge itself, also through the blocks after its `<<`, but no alias can then repeat those blocks.
5. The three files have separate versions. Changing one does not change the others.

Older versions of merge-carlo reject a key they do not know, so a file with new keys
never runs without them. Version 0.1.1 reports only `invalid configuration`; later
versions name the key.
