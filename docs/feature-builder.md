# Frozen-cutoff feature builder

`merge_carlo.features.build_features` converts a projected-store export into
immutable empirical features for model calibration. It requires a timezone-aware
training cutoff, the source dataset's canonical content hash and readiness
policy, a positive fixed outcome horizon, one declared timezone, and a set of
pseudonymous actor IDs explicitly declared to be human reviewers. The source
hash travels with the feature set so calibration cannot associate its features
with another dataset's coverage.

The builder fails closed unless pull-request enumeration is complete. It only
certifies Monday-based local calendar weeks wholly inside the requested analysis
interval and at or before the cutoff, retaining empty weeks and each arrival's
wall-clock offset, author, and declared work origin. Readiness is reconstructed
from cutoff-bounded lifecycle events or a snapshot observed by the cutoff;
incomplete or repeated lifecycle histories do not enter arrival templates.

A substantive review is the first submitted approval or changes-requested review
after readiness by a declared-human non-author. Pending drafts are not
submissions, and human comment-only submissions have a separate count. A
dismissed review counts as substantive at its submission time without a decision,
because the projected dataset does not retain which decision was dismissed. An
incomplete review collection cannot establish a first review or fixed-horizon
outcome. Requested-change prevalence is explicitly labeled, carries its mature
within-horizon decision denominator, and is not a defect rate.

Merge durations are emitted only for merges observed by the cutoff and are
named `completion_conditioned_ready_to_merge_elapsed`; they are not an
uncensored population distribution. Fixed-horizon reviewed and merged outcomes
are defined only for mature rows whose review observations and PR snapshot cover
the horizon endpoint and are known by the cutoff. Empty review collections lack
an observation timestamp in v0.1.0, so they cannot certify a negative outcome.
Size fields retain their observation time and are descriptive metadata only;
snapshots first observed later are omitted entirely, including their author and
derived origin attribution, unless the dataset is rebuilt as described next.

## Datasets collected after the cutoff

When any pull request created before the cutoff, or any of its reviews, was
observed after it, that snapshot cannot say what was known at the cutoff. The
builder then rebuilds the whole dataset from events dated strictly before the
cutoff, with the same code as
[`prepare-validation`](validation.md#split-semantics). An event exactly at the
cutoff is left out of a rebuilt view; a dataset whose pull requests and reviews
were all observed by the cutoff is not rebuilt and still includes it.

`collect` fetches the pull-request list first and the reviews afterwards, so a
cutoff close to the collection time can fall between the two. The rebuilt view
then keeps every review submitted before the cutoff.

Size, head commit and draft state have no dated history. They are unavailable
for every pull request in a rebuilt view, including those observed in time, and
so are CI observations, which need a head commit. Readiness comes from a dated
`ready_for_review` event or the declared `created_at_proxy`; under `strict`, a
pull request opened ready has unknown readiness. A pull request last observed
before the cutoff proves outcomes only up to that observation, even when its
reviews were observed later, and weeks after the collected interval are never
certified. A pull request closed before the analysis interval began and not
reopened before the cutoff is left out: the collector kept it only because of a
later reopening, which was not known at the cutoff. One reopened before the
cutoff stays in the counts as a `reopened` exclusion.

A dataset with no pull request created before the cutoff has nothing to rebuild.
`FeatureSet.observed_after_cutoff` counts the pull requests observed after the
cutoff, including undated ones created at or after it. It does not count late
reviews. `calibrate_model` raises a `ValueError` when no pull request is usable and
either the history was rebuilt or this count is above zero.

`FeatureSet.rebuilt_history` holds the readiness, origin and exclusion counts of
the rebuilt view, or `None` when no rebuild was needed. The two later changes
listed under [split semantics](validation.md#split-semantics), a dismissed review
and a deleted account, can still reach the result.

## CI observations

Optional CI observations are counted only when completed by the cutoff. A
feature is emitted only when its SHA matches the PR head snapshot known by the
cutoff, and runtime is absent when no valid start time exists. `ci_coverage` is
the `(validly_attributed, observed)` count. CI collection remains optional and
is implemented separately from this feature boundary.
