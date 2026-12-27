---
id: T-106-set-summary-size-cap
title: Set the summary size cap for the final measures
status: completed
priority: low
spec_ref: specs/v0.2.0.md#capacity-and-throughput-comparisons
dependencies:
    - T-074-compare-added-arrivals-with-changed-effort-per
    - T-076-compare-merge-queue-scenarios-in-saved-reports
    - T-081-compare-trunk-based-integration-scenarios-in-saved
    - T-083-describe-quality-signals-by-evidence-tier
    - T-091-integrate-batches-through-the-merge-queue-gate
    - T-093-handle-bisect-flaky-builds-and-abandonment-in-the
    - T-113-keep-integration-results-at-the-deployment-limit
updated_at: "2026-12-27T05:13:33Z"
---

# T-106-set-summary-size-cap Set the summary size cap for the final measures

## Description

`report` reads a `summary.json` of at most 16 MiB, and `simulate` refuses a run whose summary could be larger. v0.1.1 accepted a baseline and 1,000 scenarios. The measures added in v0.2.0 lowered that to a few hundred pairs of assumption set and scenario. On 2026-12-24 the maintainer accepted the lower limit for now and asked for one final cap once every v0.2.0 measure exists.

## Acceptance

- The cap allows a baseline and 1,000 scenarios with one assumption set, 10-character names and 1,000 replications, or the task reports measured evidence why that is not reasonable and leaves the number to the maintainer.
- The time and memory to read a summary at the new cap are measured and documented.
- `simulate` still refuses, before it starts, every run whose summary `report` could not read.
- A test inflates a saved summary with merge queues and integration policies to the longest values the contract allows and checks that it stays within the computed bound. It fails when the bound leaves out a second undefined reason per measure or the other compared measures, or the integration settings.
- `docs/artifacts.md` and `CHANGELOG.md` state the final limits.

## Verification Notes

- With the measures of T-072, a real summary of 354 pairs took 12,576,886 bytes, 75% of the cap.

## Implementation Notes

- After T-076 the 16 MiB cap allows about 260 pairs with 10-character names and about 240 with 30. Every run saves the
  26 rows of T-076, also without a merge queue, because the artifact rule asks for new measures in every run.
- The end-to-end check of T-076 never found the bound too small. The largest accepted run with 10-character names, one
  set and 200 replications had 270 pairs with queues. It took 531 s, and its summary had 12,084,389 bytes against a bound
  of 16,742,609. No existing test fails when either part named in the acceptance is dropped from `_summary_size_bound`.
- After T-089 the cap allows about 230 pairs with 10-character names and about 210 with 30. The end-to-end check measured
  239 and 229 for one set with integration policies, and 234 to 248 and 221 to 232 with several sets.
- After T-079 the cap allows about 210 pairs with 10-character names and about 195 with 30. Measured with 1 to 20
  assumption sets: 200 to 215 and 190 to 200. The new rows are saved in every run.
- After T-080 the cap allows about 190 pairs with 10-character names and about 180 with 30. Measured with 1 to 20
  assumption sets: 180 to 195 and 179 to 180. The new rows are saved in every run, also without a pipeline.
- The end-to-end check of T-080 measured 195 pairs with pipelines, 10-character names and one set, and 188 with 30. With 12
  scenarios and many sets, long names allowed only 169 or 182, so state the final limit for several sets too.
- After T-090 the cap allows about 180 pairs with 10-character names and about 165 with 30. Measured with 1 to 20
  assumption sets: 180 to 182 and 160 to 168. The new rows are saved in every run, also without friction.
- Since T-090 a summary also holds `curve_uses`, one entry per run with a response curve, and the friction settings. The
  bound covers both, so the inflated summary of the acceptance test needs a scenario with curves.
- The end-to-end check of T-090 measured, for one set with integration, a pipeline and fitted curves, 181 pairs with
  10-character names and 174 with 30. With 13 scenarios and many sets it was 182 and 169. No test fails when the bound leaves
  out `curve_uses`.
- After T-091 the cap still allows about 180 pairs with 10-character names and about 165 with 30, because batches in a merge
  queue use rows that every run already saved. Measured with 1 to 20 assumption sets, also with a queue in every scenario:
  170 to 182 and 152 to 170. The low values come from many sets, where one more scenario adds many pairs.
- T-097 left the cap alone and restated the limits so that they hold: 180 pairs with 10 ASCII characters and 165 with 30, at up
  to 1,000 replications. Every even split into sets and scenarios fits. Longer names cost more: about 130 pairs with 100
  characters. Characters outside ASCII are escaped, so they count several times.
- After T-110 the cap allows 175 pairs with 10 ASCII characters and 160 with 30, at up to 1,000 replications. Every even split
  into sets and scenarios up to these totals fits with plain scenarios or an integration policy with default settings. For one
  set, the limits are 176 and 163, or 173 and 160 if every scenario has a queue of batches, a pipeline and curves. Measured
  with 2 to 20 sets: 160 to 176 and 156 to 162. The low values come from many sets, where one more scenario adds many pairs.
  With 100 characters it is 127 to 129 for one set, and 120 to 130 for 2 to 20 sets. T-110 saves four new rows in every run
  and no paired delta. No test pins these numbers.
- After T-113 the cap still allows 175 pairs with 10 ASCII characters and 160 with 30, at up to 1,000 replications, in every
  even split into sets and scenarios up to these totals. For one set the limits are 175 and 162, one less than after T-110,
  or 173 and 160 if every scenario has a queue of batches, a pipeline and curves. Measured with 2 to 20 sets: 160 to 175 and
  160 to 162. With 100 characters it is 127 or 128 for one set, and 120 to 130 for 2 to 20 sets.
- T-113 adds one count per pair of set and scenario, and a third reason, `deployment_limit_reached`, that only `pipeline.*`
  rows and deltas can have. The inflated summary of the acceptance test needs both. A summary of 26 pairs with every value at
  its longest took 2,416,659 bytes against a bound of 2,451,456. No committed test fails when the bound leaves out either one.
- Final cap: 96 MiB. For one set with a merge queue, a pipeline and curves in every scenario, 10-character names and
  1,000 replications, the bound of 1,001 pairs is 97,557,168 of 100,663,296 bytes. The largest totals that fit are 1,032 pairs
  with 10 characters, 956 with 30 and 759 with 100, computed for 1 to 500 sets without simulating.
- Reading and rendering a contract-valid summary of 95,614,484 bytes took 5.8 s and 859 MiB, against 0.8 s and 196 MiB for
  16,515,644 bytes. A real run of 1,001 pairs with 2 replications of a one-day window saved 81,687,941 bytes. `simulate` peaked
  at 1,170 MiB, and the `report` command took 5.8 s and 783 MiB.
- The byte cap alone does not protect the reader. Dense JSON that is not a summary needs up to 3 KB per value for its error, so
  16 MiB already exceeded 3.4 GB. Above 16 MiB, a summary may therefore hold at most 6,000,000 values. Real ones at the cap
  hold about 5,200,000 at most. Below 16 MiB nothing changed, so that every released file stays readable.
- `resolved-scenarios.json` keeps its own limit of 16 MiB. With 1,000 scenarios that have a pipeline and curves it had 2,248,124
  bytes, and the report showed the limit and the curve directions of all of them.
- Time grows in proportion to the pairs, except for the advice on reversals, which compares the sets with each other: 6 to 14 s
  for 500 sets. This was left alone.
- `simulate` keeps about 14 KB per replication of a pair, so 1,001 pairs at 1,000 replications would need about 14 GB. T-127
  covers that.
- Differential mutation run, changed functions only, stopped after 60 minutes. `reporting`: 35 of 43 killed (81.4%, above the
  floor). `artifacts`: 122 of 152 killed, but 119 of 271 mutants never ran, all in `_summary_bound`, so it has no verdict.
- 2026-12-27T05:13:33Z: verification pass
