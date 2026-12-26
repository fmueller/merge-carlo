---
id: T-101-stamp-pull-request-lists-before-fetching
title: Do not certify unmerged outcomes from a list stamped after its fetch
status: completed
priority: medium
spec_ref: specs/v0.2.0.md#calibration-command
dependencies: []
updated_at: "2026-12-26T01:49:11Z"
---

# T-101-stamp-pull-request-lists-before-fetching Do not certify unmerged outcomes from a list stamped after its fetch

## Description

`collect` stamps every pull request with the time after both list fetches finished. A pull request that merges after its page was read, but before that stamp, is stored as unmerged with a later observation time. If its outcome horizon ends in between, calibration certifies `merged_within_horizon` as false although it merged. The window is the duration of the list fetch. The behavior is older than T-096, which found it. Since T-096 it also applies when only the reviews were observed after the cutoff; before, those pull requests were not eligible.

## Acceptance

- An observation time never claims knowledge of a pull request later than the page that supplied it was requested.
- A merge during the list fetch cannot produce a certified negative merge outcome.
- Reviews get the same guarantee, or the documentation says why they do not need it.
- `docs/cohort-collection.md` describes the new meaning, and existing datasets remain readable.

## Verification Notes

- Use a synthetic transport in which a pull request merges between its page and the end of the list fetch.
- Check the effect on the cutoff rebuild and on the observation check in `prepare-validation`.

## Main code

`collect_cohort` in `src/merge_carlo/cohort.py`.

## Implementation Notes

- Since T-100, the earliest observation time of any stored pull request also decides which training weeks count. Earlier
  stamps fit that rule without a change. Then update the last paragraph of "Complete training weeks" in
  `docs/feature-builder.md`, which describes the present stamp.
- `observed_at` is now the time just before the request that supplied the row, after waits, retries and redirects. The new
  optional `fetched_at` is the former time, after both lists arrived. The first certifies that something had not happened
  yet. The second keeps later knowledge out of a view at a cutoff. Without `fetched_at`, readers use `observed_at` for both.
- Certify absence with `observed_at`: the clamp in `as_of`, `_observed_through`, the horizon check in `build_features` and
  `_require_complete` in `holdout.py`. Exclude later knowledge with `known_from`: `_known_snapshot`, `_late_snapshot`,
  `_size` and `ProjectedStore.historical`. `inspect` only reports the range of `observed_at`.
- `collect` reads the open list first and the list of all states last. In the old order, a pull request opened and closed
  between the lists was missing although every stored time could be later, if all rows came from the open list.
- Equal rows on two pages keep the later request time. Otherwise the newer row keeps the time of its own page.
- Reviews keep one time, taken after their fetch. They are requested after both lists, and a missing review also needs the
  `observed_at` of its pull request to reach the horizon end.
- A merge dated after the row's `observed_at` counts as a merge, but its horizon outcome stays undefined if the horizon
  ends after `observed_at`. Certifying only such positives would favor merged work.
- Reproduced at c32f8cb: `test_a_slow_list_certifies_nothing_after_the_request_of_its_page` certified a merged pull request
  as unmerged and counted a week with a missing arrival.
- 1,500 synthetic repositories that change during a slow collection, compared with what really happened: c32f8cb certified
  120 wrong merge outcomes, 64 wrong weeks and 187 wrong views at the validation end; now none. Reviews were never wrong.
- 400 random datasets without `fetched_at`: all 2,400 results of `inspect`, `calibrate` at three cutoffs,
  `prepare-validation` and `historical` are byte-identical to c32f8cb, including errors.
- 120 collections with shuffled pages and a fixed clock had one content hash.
- Differential mutation against c32f8cb, all 3,609 mutants: cohort 90.5%, features 91.2%, github 84.5%, inspection 83.8%,
  store 84.6%. In the new code only equivalent mutants and the check for equally long lists survived.
- Review (high tier, one reviewer without nested agents): nothing blocking. Fixed: an exception for a row with only
  `fetched_at`, the date of the size snapshot, and three inexact sentences. `comment-hygiene` was skipped because
  `uncomment` is not installed.
- Known limits: the guarantee needs a clock that is not ahead of GitHub's. A merge in the same second as the request can
  still be missed. Version 0.1.1 cannot read new datasets.
- Open for the maintainer: "observed after it" in the rebuild rule of the spec means the end of the list fetch for pull
  requests, while the training-week rule means the request time.
- 2026-12-26T01:49:11Z: verification pass
