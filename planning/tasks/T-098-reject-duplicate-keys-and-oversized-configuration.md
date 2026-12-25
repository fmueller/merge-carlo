---
id: T-098-reject-duplicate-keys-and-oversized-configuration
title: Reject duplicate keys and oversized values in configuration files
status: completed
priority: medium
spec_ref: specs/v0.2.0.md#review-workload-sensitivity
dependencies:
    - T-086-simulate-several-assumption-sets-from-saved
updated_at: "2026-12-25T23:35:40Z"
---

# T-098-reject-duplicate-keys-and-oversized-configuration Reject duplicate keys and oversized values in configuration files

## Description

Make scenario and assumption files fail early when they would lose data or hang a run. Since T-086, `simulate --assumptions` makes these cases reachable from the command line.

## Acceptance

- A repeated key in a scenario or assumption file is rejected and named. Today the last value wins silently, so a second top-level `assumptions:` block drops every set of the first.
- `max_review_visits` and `max_verification_attempts` have a documented upper bound in the configuration contract and the exported schema.
- `max_build_attempts`, `max_queue_attempts` and `max_builds` of a merge queue have such a bound too.
- `merge_queue:` with nothing under it is rejected with a message that says to declare the queue or leave the key out. Today it runs without a queue.
- `integration:` with nothing under it is rejected in the same way. Today the scenario runs as plain pull requests.
- A list after `<<`, such as `<<: [*first, *second]`, gives the first mapping precedence, as YAML defines, or is rejected with a message. Today the last one wins.
- A `packaging` without `rule` gets a message that names `rule` and its values, and the example in a "must be a list" message fits the key.
- Reusing one long list through YAML aliases cannot multiply memory far beyond the file's size.
- An effort product that overflows names the origin whose factor caused it, not only the set.
- A number in the form `1e2` is either accepted or rejected with a message that says how to write it.
- A local time in a duty window or a pipeline calendar follows the exported schema's pattern. Today `"10:00:00,5"` loads
  as 10:00:00.5 although the schema rejects it. Digits beyond microseconds are rejected instead of dropped, in the schema too.
- A local time that a daylight-saving change skips or repeats is rejected with a message that names the duty calendar, or
  the scenario and its pipeline. Today both say only `nonexistent local boundary` with the time and timezone.
- `start` and `end` of a duty absence reject a number, also a quoted one, and name the expected form. Today
  `start: 1700000000` loads as 2023-11-14.
- An error in `friction` names only keys that are in the file. Today `flake_probability: -1` is reported at
  `scenarios.0.friction.retries.flake_probability.value`, and an error inside a curve has an extra `.curve`.
- When `merge_queue` sets a parameter that batches take from elsewhere, the message also says how to remove one that came from
  a `<<` merge. Setting it to `null` does not help.
- Each rejection exits 2 with a specific message and writes nothing. The shipped examples still load.
- Tests fail when any of these existing limits in `Experiment` is removed: replications, total arrivals, trace indexes, reviewers, and assumption sets.
- A test fails when `resolve_service` in `simulation/engine.py` accepts a non-finite or boolean effort for one item. The mutation run of T-078 found that no test covers this check.
- A test fails when `Experiment` checks a coordination delay or an origin override against integration scenarios in the first assumption set only. The check of T-089 found that no test notices this, and the unsupported value would then be ignored.

## Verification Notes

- With `verification_failure_probability: 1`, zero delays and `max_verification_attempts: 1000000000`, the run does not finish today.
- With one pull request, `build_seconds: [0]`, `flake_probability: 1`, and `max_queue_attempts` and `max_builds` at 1000000000, a run was still going after 25 s. Limits of 10,000 finish in 3 s.
- A repeated key inside `merge_queue`, such as two `build_seconds`, is rejected, while a `<<` merge that a key beside it overrides still loads, as in `examples/merge-queue.yaml`.
- One 100,000-value list shared by 600 sets took 518 MiB to load from a 448 KB file.

## Implementation Notes

- The review of T-033 found that no test covers those five limits in `src/merge_carlo/simulation/runner.py`.
- Found in the T-086 review. Loader: `_load_config` in `src/merge_carlo/configuration.py`. The engine loop is `while now in pending` in `simulation/engine.py`.
- T-088 set the rule for scenario and assumption file versions: `docs/configuration.md#when-a-file-version-changes`. Point 4
  allows repeated keys and documented resource limits to be rejected in version 1.
- The end-to-end check of T-088 hit the repeated key by appending the example of `docs/configuration.md`, "Compare chosen
  runs", to `examples/scenarios.yaml`. The second `scenarios:` block drops the shipped scenarios, and the error then
  names a scenario that is visible in the file.
- The end-to-end check of T-073 found the last two input problems. It also showed that a second `origin_overrides` block in
  one set silently drops the first, so cover repeated keys inside a set and inside an override.
- PyYAML 6.0.4 causes the wrong order after `<<`: `flatten_mapping` compares the identity of key strings, not their text,
  so only one-character keys work. The end-to-end check of T-089 found it.
- Found in the T-090 review: `start` and `end` of a duty absence take a number, also a quoted one, as seconds since 1970,
  although the exported schema rejects the unquoted number and declares `date-time` for strings. `start: 1700000000` loads
  as 2023-11-14 in UTC. The dates of a curve's `fit` reject numbers since T-090, with `_dated` in `configuration.py`.
- Decisions of T-098 that the owner can veto:
  - The five named limits and `max_deployment_attempts` allow at most 10,000. `friction.retries.max_attempts` and
    `max_run_attempts` stay unbounded, because the bounded limits also stop them.
  - Aliases and merges may expand a file to 3,000,000 keys, values and entries. A block has at most 100 keys, except a
    `!!set`, and a base-60 number at most 10,000 characters.
  - Several mappings after `<<` that set one key are rejected unless a key beside `<<` replaces it, or both give the same
    single value or come from the same alias. Point 4 of the version rule does not clearly cover this.
  - An empty `pipeline`, `friction`, `retries` or `conflicts` is rejected like `merge_queue` and `integration`. An empty
    `demand` or `bypass` stays valid, because v0.1.1 accepted it.
- Not done: duty windows still accept, and shorten, more than six decimals. v0.1.1 and its schema accept such a time, so
  version 1 may not reject it. Pipeline times are new and reject it.
- `Experiment.check_duty` is called by `simulate`, not on construction, because `prepare-validation` builds an experiment
  that it does not run. T-115 covers the pipeline calendar and dated absences there.
- Evidence: 72 bundles, 12 from the shipped examples and 60 generated, are byte-identical to those of `75528b4`. Of 4,000
  small generated files, none loads with another value. One replication reaches 10,000 zero-time attempts in 0.4 to 4.3 s.
- The independent review found that `prepare-validation` refused files it accepted before, and that building an error could
  still take 1.9 GiB. Both are fixed.
- Differential mutation, about 57 minutes: `configuration` 563 of 629 killed before the last tests, and 17 import-time mutants
  without a test; `experiment` 825 of 903, `capacity` 43 of 46, `runner` 471 of 506 with 157 not run, `calendars` 213 of 224
  with 124 not run. `calibration` and `integration` did not run.
- 2026-12-25T23:35:40Z: verification pass
