---
id: T-111-say-what-favors-batches-in-reports
title: Say what favors batches in the integration report
status: completed
priority: medium
spec_ref: specs/v0.2.0.md#integration-policies
dependencies:
    - T-089-run-integration-policies-from-saved-scenario-files
updated_at: "2026-12-26T08:08:38Z"
---

# T-111-say-what-favors-batches-in-reports Say what favors batches in the integration report

## Description

The end-to-end check of T-089 found every saved number correct, but `report.md` leaves out facts that a reader needs to compare batches with single pull requests fairly. Two model rules favor batches, and three places drop runs with an integration policy without saying so. Change what the report and docs say, not the measures or their values.

## Acceptance

- Wherever a batch run is compared with a pull-request run, the report says that a batch keeps its passed verification after requested changes, while a pull request draws it again and can fail. The Interpretation section no longer says that batches go through the same checks.
- The integration section says that one verification takes the same time for a batch of any size, which can favor large batches. If T-090 has landed, the text matches the friction the scenario declares.
- The paired merge tables, the backlog list and "Merge difference per added arrival" each say that runs with an integration policy are left out and where they are. "Only the declared comparisons are shown" no longer implies that all of them are in that table.
- `docs/limitations.md` lists every measure that gives `different_units`, including checks per merge, builds per merge and average queue length. Its note on rounded deadlines also covers verification, which changes demanded service.
- Tests fail when a pull-request run compared with a batch run appears in the merge tables, when the note that the first tables cover pull requests is missing, when `trunk_breakage_not_modeled` is missing for a bundle with batches and no merge queue, when utilization without any duty is saved as zero, and when an unused `bypass` is saved in `resolved-scenarios.json`.
- When a batch run with blocking review and no bypass is compared with a pull-request run that has a review bypass, the comparison section points to the unreviewed merges. T-079 added this pointer only for comparisons that include a batch run with a bypass or with review after integration.
- "Review after integration" says that a batch integrates earlier than with blocking review only for the same batch and packaging, states trunk breakage in its own section, and does not read as if utilization were in seconds.
- A value that is undefined in every run for one reason shows as plain words, such as "none", with the reason, instead of `null [null, null]`.
- Tests fail when `post_integration_remediation_not_modeled` marks a bundle whose batches all have blocking review, when `integration_policies` in `summary.json` is not sorted by scenario name, and when the report reader accepts a bypass fraction above one.
- The report and docs say that how many duration and flake draws two scenarios with a pipeline share depends on the load.
  Today they say that runs which package or start differently mostly draw others, which the shipped example contradicts.
- Where the pipeline section names the attempt limit per increment, it also shows the scenario's `max_deployment_attempts`.
- The report reader refuses a bundle whose `pipeline.*` rows have values but whose pipeline settings are missing.
- Tests fail when the longest attempt shown is the last listed duration instead of the largest, when
  `rollback_runner_capacity_and_activation_not_modeled` marks a bundle without a pipeline, when pipeline deltas are shown
  only if the named run has a pipeline, and when `pipeline.*` rows appear in the pull-request comparison table.
- The friction table shows whether a curve rises or falls. Today a conflict probability that falls from 0.2 to 0.01 prints the
  same text as one that rises from 0.01 to 0.2.
- The `conflicts` row in `docs/limitations.md` says plainly that a conflict rate divides `conflicts` by all checks, which are
  `conflicts` plus `integrated_batches`.
- Tests fail when the note on extrapolated values names only the first run of a comparison, when friction deltas are shown
  only if the named run declares friction, when `friction.*` rows appear in the pull-request comparison table, and when
  `friction: null` is saved in `resolved-scenarios.json`.
- Where attempts per integrated increment compare a queued batch run with one under `direct_verification`, the report and
  docs say that the latter verifies again after every requested change, while with a queue the later build does that. Fewer
  attempts with a queue therefore do not mean fewer failures.
- In reports with queued batches, three general sentences are limited to the runs they fit: that attempts are the checks of
  a pull request outside the queue, that batches go through the same checks, and that a batch returns after the rework delay
  when its last allowed attempt flakes.
- Tests fail when a report whose only queues hold batches shows `merge_queue` rows in the pull-request comparison table, the
  sentence on checks of pull requests, the merge-queue sentence under the review clocks, or "A batch integrates earlier than
  with blocking review".
- Reports without an integration policy do not change, and older bundles still render.

## Verification Notes

- One increment per batch against the baseline, with verification failure and change probabilities of 0.3, 100 replications and 14 days: the p95 from ready to integration was 60,300 s against 77,467 s. With only one of the two probabilities set, the difference was zero.
- Read the rendered report of `examples/integration-policies.yaml`.

## Main code

`src/merge_carlo/reporting.py`, `artifacts.py` and `docs/limitations.md`.

## Implementation Notes

- The check put faults into a scratch copy, and the tests missed each one named in the acceptance.
- The end-to-end check of T-079 added the points about review after integration and the last test gaps. The current code is
  correct in each of those places.
- The end-to-end check of T-080 added the pipeline points. In `examples/deployment-pipeline.yaml` with 20 replications,
  `trunk-each` shared the draw of 519 of 525 attempts with `small-each`. Under heavy load, 119 of 605 were shared. The
  saved numbers are correct, and so is the current code at each named test gap.
- The end-to-end check of T-090 added the friction points. The current code is correct at each named test gap.
- The end-to-end check of T-091 added the queue points. In `examples/batch-merge-queue.yaml`, `short-queue` has a median of
  0.25 fewer attempts than `short-direct`. Without requested changes, the mean difference shrinks from -0.28 to -0.04. The
  saved numbers are correct, and so is the current code at each named test gap.

### Result

- `summary.json` and `artifacts.py` did not change. The report reads two more settings from `resolved-scenarios.json`:
  `max_deployment_attempts` and the points of a curve. If the file is missing or larger than 16 MiB, the report names it in
  place of the limit and leaves out the direction. A damaged file is an error, like a damaged `summary.json`.
- Readings chosen here, which the owner can change:
  - "No value" replaces `null` in every table of a report with an integration policy, also in those of pull requests.
    Several reasons for one missing value still show as `null` with their counts, and so does a probability over no runs.
    Reports without an integration policy keep `null`, because they must not change.
  - The pointer to unreviewed merges appears if the 95% quantile of unreviewed merges is above zero. If fewer than about 5%
    of the replications have a bypassed merge, it is missing. `summary.json` does not save the bypass of a pull-request
    scenario.
  - The sentence on fewer attempts also names conflicts. With `direct_verification`, a conflict causes another verification.
    In a queue, the check comes before the build.
  - A curve that rises and falls says so, without the order.
- Evidence for the two rules, from simulations: attempts last 1,800 s for batches of 1, 2 and 3. With failure and change
  probabilities of 0.3, the p95 from ready to integration is 274,500 s for batches of one and 297,765 s for pull requests. It
  is equal if either probability is zero.
- Attempts per integrated increment, `direct_verification` against a queue: 2.273 against 1.279 with requested changes, 1.275
  against 1.288 without. With conflicts alone at 0.3: 1.647 against 1.0.
- Shared pipeline draws of `trunk-each` with `small-each`: 65 of 65 under light load, 408 of 3,197 under heavy load.
- The eight example bundles have the same 63 saved files as those of `6a44b665`. Only `report.md` and its hash in
  `manifest.json` differ, in the five examples with an integration policy.
- Of the test gaps in the acceptance, later work had closed three: batch pairs in the merge tables, utilization without duty
  and an unused `bypass`. Each fault was put into a copy, and a test now fails for every one.
- The independent review found one false sentence, that a conflict in a queue has the same consequences as without one. It
  also found a merge table that gave no reason for a missing value, a definition of "no value" that did not fit comparisons,
  and gaps in assertions. All are fixed.
- Differential mutation ran 608 of the 732 mutants of 14 changed functions of `reporting`: 531 killed, 77 survived. 46 of the
  survivors change only wording. 16 others showed real gaps: sentences without the runs they fit, a flake curve without its
  direction, reasons and a table header. Tests added after the run cover them, checked with planted faults and not with a
  second run. The last 15 change size limits by a byte, states that validators exclude, or reasons that older code owns.
- Not run: 124 mutants of `_comparisons` and `_integration_comparisons`, nearly all of them wording, and every mutant of
  `_integration`, `_friction`, `_pipeline`, `_post_integration_review`, `_merge_queue`, `_clocks`, `_workload`,
  `render_report` and the validators.
- 2026-12-26T08:08:38Z: verification pass
