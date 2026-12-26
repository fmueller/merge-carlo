---
id: T-081-compare-trunk-based-integration-scenarios-in-saved
title: Compare trunk-based integration scenarios in saved reports
status: completed
priority: medium
spec_ref: specs/v0.2.0.md#scenarios-and-verification
dependencies:
    - T-076-compare-merge-queue-scenarios-in-saved-reports
    - T-079-model-continuous-review-after-integration
    - T-080-model-the-pipeline-from-integration-to-production
    - T-090-model-verification-retries-and-conflict-delay-for
    - T-091-integrate-batches-through-the-merge-queue-gate
    - T-110-save-review-queue-length-of-batch-runs
    - T-113-keep-integration-results-at-the-deployment-limit
updated_at: "2026-12-26T10:48:08Z"
---

# T-081-compare-trunk-based-integration-scenarios-in-saved Compare trunk-based integration scenarios in saved reports

## Description

Report the full trade-off across integration policies from saved artifacts and cover the spec's complete scenario suite.

## Acceptance

- The suite covers all seven listed scenario groups over shared latent increments.
- Every metric in the spec's Metrics section is present with its denominator, eligibility, censoring and undefined reason. Earlier tasks record them; this one checks that none is missing.
- Reports show integration and deployment speed, failure and fix-forward cost, review debt, rework, queue cost and conflict cost together, with no default winner.
- Every cross-gate comparison shows the trunk-breakage limitation. Integration is never called deployment or release, and deployment is never called user-visible.
- Reversals across assumption sets carry a measurement recommendation, not a policy ranking.
- Reports render without rerunning a simulation.
- A shipped example shows review debt that grows, with its age. With the small v0.1.1 fixture model, `examples/review-policies.yaml` shows a debt of zero in every scenario.

## Verification Notes

- Run the public simulate and report commands on synthetic scenarios and inspect the rendered report.
- Check each bullet in the spec's Scenarios and verification list against a named test.

## Main code

`src/merge_carlo/artifacts.py`, `reporting.py`, `experiment.py` and `examples/`.

## Implementation Notes

- The audit of every metric, scenario group, fixture and "must prove" point found no gap that needs a new model feature and no
  missing saved field. It found gaps in what one suite and one report show, which this task fills.
- `reporting.py` alone changed in `src`. "Trade-offs of each scenario" has one table per assumption set with a column per
  scenario. "Direction of comparisons with an integration policy" follows seven measures across sets. Both use saved values only.
- `examples/review-policies.yaml` has two new scenarios in which both reviewers are away for three weeks while more work
  arrives. Their review debt grows with every model that has weekly arrivals; a test holds this for the small fixture model.
- Readings chosen here, which the owner can change:
  - Scenarios are columns in alphabetical order. A row per scenario was too wide to read. Pull-request runs are columns too.
  - A measure that no scenario has is in a list with its reasons below the table, not a row of empty cells.
  - The bypass row is not in the spec's trade-off vector. It is there if a scenario declares a bypass or a pull request merged
    without a review, because a faster integration without a review would otherwise look free of cost.
  - Directions cover integrated and deployed increments, the times from ready to integration and to deployment, attempts and
    conflict delay per integrated increment, and blocked time. Open and undeployed work mostly mirror these. Utilization and
    service describe the reviewers. Review debt, bypasses, builds and the run failure rate have no saved paired delta.
  - Conflict delay needs conflicts in both runs, and the deployment measures a pipeline in both. Otherwise the report would
    blame a limit for a value that cannot exist.
  - The advice names the inputs that differ between the sets, from `resolved-scenarios.json`. Safety limits are not something
    to measure. If only they differ, the advice is to raise them. Without the file, the advice is general.
  - "Few pairs" has no threshold. Every direction shows how many pairs it rests on and how many a limit removed.
- T-099 adds reversals of other measures for pull requests. It can reuse `_by_direction`.
- Evidence: 21 bundles (seven example files, three models, 20 replications) from `894eae0b` and from this change have 159 identical
  files. Only `report.md` and its hash in the manifest differ, for the five examples with an integration policy. The six
  bundles without one are identical in every byte. The summary bound does not change, because no field is new.
- `test_the_scenario_suite_of_the_spec_shows_every_trade_off_over_the_same_work` runs all seven groups of the spec from one
  scenario file. It checks identity, author, origin, readiness, effort and failure draws, and values calculated by hand.
- The independent review found no blocking defect. It found a sentence that denied a change of direction beside one, pairs
  blamed on a limit although only one run had a pipeline, a bypass row that could vanish, and advice to measure a safety
  limit. All are fixed and were checked again.
- Differential mutation of six functions in `reporting`: 461 of 592 killed. 115 of the 131 survivors change only text. Of the
  other 16, assertions added after the run catch six, checked with planted faults, and tests that the run left out catch two.
  Six only read `resolved-scenarios.json` more often or change what a file at the size limit or without one set does. Two
  concern the older sentence in `_directions` that batch comparisons are not in its table. Not run:
  `render_report`, and the validators and models, which mutmut skips.
- 2026-12-26T10:48:08Z: Trade-off table, directions of batch comparisons, growing review debt in the shipped example
- 2026-12-26T10:48:08Z: verification pass
