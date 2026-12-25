---
id: T-098-reject-duplicate-keys-and-oversized-configuration
title: Reject duplicate keys and oversized values in configuration files
status: todo
priority: medium
spec_ref: specs/v0.2.0.md#review-workload-sensitivity
dependencies:
    - T-086-simulate-several-assumption-sets-from-saved
updated_at: "2026-12-24T00:17:06Z"
---

# T-098-reject-duplicate-keys-and-oversized-configuration Reject duplicate keys and oversized values in configuration files

## Description

Make scenario and assumption files fail early when they would lose data or hang a run. Since T-086, `simulate --assumptions` makes these cases reachable from the command line.

## Acceptance

- A repeated key in a scenario or assumption file is rejected and named. Today the last value wins silently, so a second top-level `assumptions:` block drops every set of the first.
- `max_review_visits` and `max_verification_attempts` have a documented upper bound in the configuration contract and the exported schema.
- `max_build_attempts`, `max_queue_attempts` and `max_builds` of a merge queue have such a bound too.
- `merge_queue:` with nothing under it is rejected with a message that says to declare the queue or leave the key out. Today it runs without a queue.
- Reusing one long list through YAML aliases cannot multiply memory far beyond the file's size.
- An effort product that overflows names the origin whose factor caused it, not only the set.
- A number in the form `1e2` is either accepted or rejected with a message that says how to write it.
- Each rejection exits 2 with a specific message and writes nothing. The shipped examples still load.
- Tests fail when any of these existing limits in `Experiment` is removed: replications, total arrivals, trace indexes, reviewers, and assumption sets.
- A test fails when `resolve_service` in `simulation/engine.py` accepts a non-finite or boolean effort for one item. The mutation run of T-078 found that no test covers this check.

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
