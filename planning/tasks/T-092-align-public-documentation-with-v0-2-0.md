---
id: T-092-align-public-documentation-with-v0-2-0
title: Align public documentation with v0.2.0
status: completed
priority: low
spec_ref: specs/v0.2.0.md#goals
dependencies:
    - T-033-dataclass-mutation-coverage
    - T-048-prepare-end-to-end-held-out-validation
    - T-071-calibrate-a-collected-dataset-from-the-command
    - T-074-compare-added-arrivals-with-changed-effort-per
    - T-077-collect-merge-queue-history-read-only
    - T-081-compare-trunk-based-integration-scenarios-in-saved
    - T-083-describe-quality-signals-by-evidence-tier
    - T-091-integrate-batches-through-the-merge-queue-gate
    - T-087-calibrate-pipeline-timing-from-collected
    - T-084-retain-dismissed-review-decisions
    - T-095-build-features-in-linear-time
    - T-096-keep-reviews-observed-after-the-cutoff
    - T-097-make-the-documented-calibration-path-work
    - T-098-reject-duplicate-keys-and-oversized-configuration
    - T-099-name-reversals-for-measures-other-than-merges
    - T-100-exclude-weeks-after-collection
    - T-101-stamp-pull-request-lists-before-fetching
    - T-104-clarify-review-clock-tables
    - T-103-bound-weekly-mutation-runtime
    - T-105-refuse-evidence-without-usable-training
    - T-106-set-summary-size-cap
    - T-107-keep-review-service-from-failing-on-rounding
    - T-108-stop-queue-property-tests-timing-out
    - T-109-say-what-an-incomplete-collection-is-missing
    - T-110-save-review-queue-length-of-batch-runs
    - T-111-say-what-favors-batches-in-reports
    - T-112-say-when-a-bypass-has-no-eligible-work
    - T-113-keep-integration-results-at-the-deployment-limit
    - T-114-warn-about-reviewers-missing-from-dataset
    - T-115-ignore-pipeline-times-in-held-out-validation
    - T-116-close-gaps-in-configuration-file-checks
    - T-117-finish-weekly-mutation-run
    - T-118-resume-finished-live-workflow
    - T-119-retry-responses-that-break-off
    - T-120-leave-later-reopened-work-out-of-validation
    - T-121-fail-mutation-run-on-crashed-mutants
    - T-122-tell-ci-checks-apart
    - T-123-read-attempt-numbers-of-repeated-workflow-runs
    - T-124-explain-unreadable-development-datasets
    - T-125-say-to-upgrade-for-newer-datasets
    - T-126-count-retries-after-failed-deployments
    - T-127-keep-replication-values-in-less-memory
    - T-128-keep-review-utilization-at-or-below-one
    - T-129-stop-hung-build
    - T-130-readable-errors-for-odd-names-and-tags
    - T-131-honor-rate-limit-after-last-retry
    - T-132-refuse-stale-default-scenarios
    - T-133-say-which-permission-is-missing
    - T-134-say-when-the-token-is-malformed
    - T-135-stop-a-collection-that-github-keeps-refusing
    - T-136-keep-rate-limit-wait-between-repositories
    - T-137-keep-tests-off-the-network
    - T-138-say-how-to-continue-an-unreturned-repository
updated_at: "2026-12-28T02:47:10Z"
---

# T-092-align-public-documentation-with-v0-2-0 Align public documentation with v0.2.0

## Description

Compare the README, CHANGELOG.md, AGENTS.md, CONTRIBUTING.md, `docs/` and `examples/` with everything v0.2.0 adds, and correct what is outdated. Every other v0.2.0 task comes first, except T-036 and T-102, which wait for upstream releases.

## Acceptance

- Every new command, option, scenario field and artifact is documented, and every documented command runs as written.
- `docs/limitations.md` and `docs/implementation-status.md` match the implemented model, including trunk breakage, remediation and every excluded item.
- Statements that are no longer true, such as calibration having no CLI command, are gone. Release history and published version claims stay as they are.
- Each acceptance point in the spec maps to a task and its evidence. A missing one is filed as a task, not described as done.
- No version bump, tag, upload or release.

## Verification Notes

- Run the documented offline commands from a clean environment and inspect the packaged README.

## Implementation Notes

- `model-card.json` marks an override field `default` when it takes the shared value, even if the user's file declares that
  shared value under `loops`. The end-to-end check of T-073 read this as a built-in default. Explain it where the
  documentation describes provenance.
- The review of T-091 found two older sentences in `docs/limitations.md` to correct. "Friction measures" says that a zero means it
  could have happened, which is false for a declared probability of zero. "Merge queue" says that members that passed in one
  build merge together, but an earlier ejection can make them build again first.
- The report of T-134 found that `docs/github-transport.md` still says that there is no ingestion CLI yet.

### Evidence for each acceptance point of the spec

Checked on 2026-12-28 by reading the bodies of the named tests, except where a row says otherwise. All tests are in
`tests/unit/` unless a path is given. A test shows what the code does with synthetic input, and never that the model
fits a real team.

| Spec section and point | Task | Evidence |
| --- | --- | --- |
| CI enrichment: attempts, reruns and statuses stay separate; a missing check is unknown | T-020, T-122, T-123 | `cohort_test.py`: `ci_keeps_reruns_and_shared_ids_apart_and_never_names_a_first_attempt`, `only_a_successful_commit_status_is_stored_as_success` |
| CI enrichment: an unreadable endpoint leaves core data complete; refusals name the access | T-020, T-133, T-134 | `cohort_test.py`: `ci_that_cannot_be_read_never_affects_core_data`; `cli_test.py`: `one_cause_for_all_optional_data_is_explained_once_with_the_access_of_each_part` |
| Calibration command: same bytes as the Python API, nothing private in files or output | T-071, T-097 | `documentation_test.py`: `documented_path_from_a_collected_dataset_to_a_report_runs_as_written` |
| Calibration command: offline, explicit extraction and `--overwrite`, exit codes, no partial bundle | T-071 | `cli_test.py`: `calibrate_selects_an_extraction_and_replaces_a_bundle_only_on_request`, `calibrate_failures_name_the_cause_and_write_nothing` |
| Calibration command: history rebuilt at the cutoff, dismissals, complete weeks | T-084, T-085, T-096, T-100, T-101 | `holdout_test.py`: `history_after_the_cutoff_cannot_change_the_fitted_model`; `features_test.py`: `late_snapshots_are_rebuilt_from_dated_history_only`, and by name `a_week_counts_only_when_every_pull_request_was_observed_after_it` |
| Merge queue: the three hand-calculated configurations | T-075, T-076 | `simulation/merge_queue_test.py`: `three_simultaneous_entries`; from the file to the report in `experiment_test.py`: `merge_queue_scenarios_save_and_report_the_example_of_the_spec` |
| Merge queue: ejection of the middle entry; the third merges at 1,200 | T-075 | `simulation/merge_queue_test.py`: `ejection_from_a_speculative_group_rebuilds_the_later_one` |
| Merge queue: a hand-calculated `bisect` fixture | T-093 | `simulation/merge_queue_test.py`: `bisect_flakes_and_abandonment` |
| Merge queue: conservation, merges only from passed groups in order, no merge of an ejected attempt | T-075, T-093 | `simulation/merge_queue_test.py`: `queue_invariants` (property test) |
| Merge queue: failure draws do not depend on the group size | T-075 | `simulation/merge_queue_test.py`: `failure_draws_do_not_depend_on_group_size_or_concurrency` (property test) |
| Merge queue: every scenario kind, also with demand, calendars, absence and bypass | T-076 | `documentation_test.py`: `documented_merge_queue_scenarios_run_as_shipped`; `experiment_test.py`: `a_queue_for_added_demand_is_compared_with_that_demand` |
| Merge queue: read-only history, unavailable instead of "no queue", unknown reasons, separate group checks | T-077 | `cohort_test.py`: `queue_history_keeps_what_github_states_and_separates_group_checks`, `missing_queue_data_is_unavailable_and_leaves_core_data_complete`; `github_test.py`: `graphql_sends_only_fixed_queries_to_the_approved_origin` |
| Trunk-based: increments are conserved across policies | T-078, T-089, T-094 | `experiment_test.py`: `every_policy_accounts_for_the_same_increments`; `simulation/integration_test.py`: `every_increment_ends_exactly_once` (property test) |
| Trunk-based: policy, gate and review vary independently; invalid combinations are rejected | T-078, T-079, T-091 | `simulation/integration_test.py`: `invalid_combinations_are_rejected`, `an_ejected_batch_makes_later_groups_build_again` |
| Trunk-based: an ejected batch is not integrated in that attempt; failures do not depend on packaging | T-091 | `simulation/integration_test.py`: `no_queue_changes_which_work_fails`, `packaging_does_not_change_which_work_fails` |
| Trunk-based: integration completes while its review waits; a review never changes it; debt balances | T-079 | `simulation/integration_test.py`: `reviews_after_integration_balance_and_never_change_it` (property test), `measures_of_review_after_integration`, `missing_review_capacity_gives_debt_and_no_latency` |
| Trunk-based: retries, bounded conflict delay, response curves with evidence, labeled extrapolation | T-090 | `simulation/friction_test.py`: `a_curve_from_history_needs_evidence_and_a_holdout`; `documentation_test.py`: `documented_friction_runs_as_shipped` |
| Pipeline: runs at 600 and 1,200; failure, 900 s delay, then 1,500 and 2,100 | T-080 | `simulation/pipeline_test.py`: `a_batch_that_integrates_during_a_run_waits_for_the_next`, `a_failed_run_blocks_later_batches_until_fix_forward_ends` |
| Pipeline: a flaky run succeeds on retry; the horizon censors | T-080 | `simulation/pipeline_test.py`: `a_flaky_run_retries_the_same_batches_with_a_new_duration`, `nothing_happens_at_the_horizon` |
| Pipeline: nothing deploys before it integrates; conservation; shared failures | T-080 | `simulation/pipeline_test.py`: `increments_are_conserved_and_share_failures_across_packaging` (property test) |
| Pipeline: the deployment limit leaves the other results | T-113 | By name: `artifacts_test.py`: `the_deployment_limit_leaves_only_the_pipeline_undefined` |
| Trunk-based: all seven scenario groups, the trade-off vector, no winner, trunk breakage stated | T-081 | `experiment_test.py`: `the_scenario_suite_of_the_spec_shows_every_trade_off_over_the_same_work`, `a_reversal_between_sets_names_the_input_to_measure`, `comparing_a_batch_with_a_merge_queue_shows_both_limitations` |
| Data and calibration: delivery history is unavailable, not empty; only declared production; retries | T-082, T-126 | `cohort_test.py`: `missing_delivery_data_is_never_an_empty_history`; by name `a_repeat_is_a_retry_only_after_a_known_failure` |
| Data and calibration: only the duration of successful deployments is calibrated | T-087 | By name: `calibration_test.py`: `enough_measured_deployments_give_a_duration_and_nothing_else` |
| Reports render from saved artifacts | T-081, T-089 | `artifacts_test.py`: `scenario_only_truncation_gates_comparison_and_keeps_diagnostics` blocks the simulation and the network, for pull requests only; by name `experiment_test.py`: `artifacts_written_by_v0_1_1_still_load` |
| Review sensitivity: clocks split the same merges; arrivals see the open work before any event | T-072, T-104 | `simulation/metrics_test.py`: `review_clocks_split_the_same_reviewed_merges`, `simultaneous_arrivals_see_the_open_work_before_any_event_at_that_time` |
| Review sensitivity: balance, demanded and consumed service, 0.5 merges per added arrival, undefined reasons | T-074, T-088 | `simulation/metrics_test.py`: `service_of_repeat_visits_follows_queue_entries_and_duty`; `artifacts_test.py`: `added_arrivals_cross_with_reduced_effort`, `merges_per_added_arrival_can_exceed_one_when_older_work_moves_into_the_window` |
| Cohort overrides: neutral run unchanged; B moves from 3.5 to 4 s; one rounding | T-073 | `simulation/runner_test.py`: `neutral_overrides_reproduce_a_set_without_overrides`, `active_service_composes_factors_then_rounds_up_once`; `simulation/engine_test.py`: `extra_rounds_of_one_origin_delay_the_first_decision_of_another`, `repeat_override_keeps_every_first_visit_outcome` |
| Quality: the first slice, separate tiers with window, denominator, linkage and missingness | T-083 | `quality_test.py`: `example_is_described_by_tier_beside_the_unchanged_report`, `missing_evidence_is_unavailable_and_an_empty_complete_tier_is_not`, `exported_schema_accepts_the_example_and_rejects_a_promoted_finding` |
| Holdout preparation: split, hashes, `held_out` also after a failed gate, exit 2 without usable work | T-048, T-105, T-120 | `tests/integration/holdout_test.py`; `holdout_test.py`: `evidence_binds_split_model_and_inputs_and_stays_held_out`, `no_usable_training_pull_request_is_refused_with_the_counts_of_its_interval`; the Helm run in T-048 |
| Mutation discovery: dataclass methods are mutated; what is skipped is named | T-033, T-103, T-117, T-121 | Three hosted runs in `docs/mutation-policy.md`; `documentation_test.py`: `mutation_discovery_limitations_are_explicit` |

**Not done, and not described as done:**

- Reopening completed tracked work (Tracked-Work Tooling, a goal of the spec) waits for a Taskrail release: T-036, blocked.
- Mutants of `@property` methods and other decorated functions wait for a mutmut release: T-102, blocked. The spec asks
  only for an explicit limitation, which `docs/mutation-policy.md` has.

**Weaker than the point may suggest:**

- Collection of CI checks, merge queue and delivery history, refusals and rate limits: only synthetic answers. The
  permissions for merge queue events and settings are inferred from their names.
- The held-out run on `helm/helm` shows that the workflow runs on real data. Its result is `fail`, so it is no evidence
  that the model fits.
- Ejection reason `superseded`: tested only on `MergeQueue` itself (`simulation/merge_queue_test.py`). No run can
  trigger it, because a queued pull request never gets a new revision. `docs/limitations.md` says so.
- Reports without a rerun: no test blocks the simulation for batch or pipeline reports. `reporting.py` does not import
  the runner. The guard in `report_renders_saved_results_with_validation_and_atomic_overwrite` replaces
  `simulation.runner.run_experiment`, which `artifacts.py` imports by name, so it does not notice a rerun through `artifacts.py`. Not changed here.
- The spec says that held-out replay "may" compare merge queue latency and ejection rates. No command does. It is
  optional, so no task was filed.

### Choices

- **The README describes the published 0.1.1, and one section lists what is unreleased.** Before, "unreleased versions" was
  repeated through the page. The version pins stay, because `release_test.py` and the PyPI page depend on them. Both
  change with the release.
- **README links for unreleased features point to `main`.** Until this branch is merged, some of these pages or anchors do
  not exist there.
- **One page per rule.** `docs/validation.md` and `docs/artifacts.md` link to the calibration guide instead of
  repeating its commands. `docs/limitations.md` has a new list, "What no run models", with every excluded item.
- **Changelog.** Entries about faults that no release had are folded into their feature. The entry about less memory is
  gone: the saving was measured against version 0.1.0 and the development version, and the demo of this branch needs
  about 8 MiB more than 0.1.1. These faults were in v0.1.1 and stay under "Fixed": the rounding stop, utilization
  above 1, a model with an elapsed time of zero, and the missing wait after the last refusal.
- **No change under `src/`.** One test changed: the README's new sections run in the existing test of the documented path.
- **Follow-up:** T-139. The release workflow accepts only notes that say live integration has not been run.

### Review

An independent review found four defects without blocking any, and a second independent check of the fixes found four more.
All are fixed:

- `docs/limitations.md` said that a group builds again when any earlier entry leaves. Only an entry of an earlier group
  has that effect.
- The changelog had lost three statements that affect users: several `--json` objects per command (also `simulate`),
  that no parameter uses CI checks or merge queue history, and that some rules favor batches.
- The map cited a test whose guard does not notice a rerun of the simulation.
- `docs/implementation-status.md` did not list T-139, and gave exit code 3 instead of 2 for a dataset or key that
  `prepare-validation` cannot read.
- The README said that `report` rejects a validation of any other model. It accepts one that does not state its source
  model; the evidence of `prepare-validation` always states it.
- 2026-12-28T02:47:09Z: verification pass
