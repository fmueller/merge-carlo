# Frozen-cutoff feature builder

`merge_carlo.features.build_features` converts a projected-store export into
immutable empirical features for model calibration. It requires a timezone-aware
training cutoff, the source dataset's canonical content hash and readiness
policy, a positive fixed outcome horizon, one declared timezone, and a set of
pseudonymous actor IDs explicitly declared to be human reviewers. The source
hash travels with the feature set so calibration cannot associate its features
with another dataset's coverage.

The builder fails closed unless pull-request enumeration is complete. It only
certifies [complete training weeks](#complete-training-weeks), retaining empty
weeks and each arrival's wall-clock offset, author, and declared work origin.
Readiness is reconstructed from cutoff-bounded lifecycle events or a snapshot
observed by the cutoff; incomplete or repeated lifecycle histories do not enter
arrival templates.

A substantive review is the first submitted approval or changes-requested review
after readiness by a declared-human non-author. Pending drafts are not
submissions, and human comment-only submissions have a separate count.
[Dismissed reviews](#dismissed-reviews) have their own rules. An incomplete
review collection cannot establish a first review or fixed-horizon outcome.
Requested-change prevalence is explicitly labeled, carries its mature
within-horizon decision denominator, and is not a defect rate.

Merge durations are emitted only for merges observed by the cutoff and are
named `completion_conditioned_ready_to_merge_elapsed`; they are not an
uncensored population distribution. Fixed-horizon reviewed and merged outcomes
are defined only for mature rows whose review observations and PR snapshot cover
the horizon endpoint and are known by the cutoff. Empty review collections lack
an observation timestamp in v0.1.0, so they cannot certify a negative outcome.
Size fields retain the time by which their snapshot was known and are descriptive
metadata only; snapshots first observed later are omitted entirely, including their
author and derived origin attribution, unless the dataset is
[rebuilt](#datasets-collected-after-the-cutoff).

## Complete training weeks

A complete training week runs from Monday to Monday at local midnight in the declared
timezone. It starts at or after the analysis start. It ends at or before the analysis
end, the cutoff and the time the pull requests were observed. A week that ended later
is left out, because nobody could see all of its pull requests. A week that ended by
then counts even if it is empty.

- When pull requests carry different observation times, the earliest decides. A later
  one does not show that the whole list was read again. `prepare-validation` also
  requires that every pull request was observed late enough.
- A pull request without an observation time counts as observed when it was created,
  the earliest possible time.
- An empty pull-request list has no observation time, so it certifies no week. The
  retrieval time is no substitute: it only says that the list was read earlier.
- A [rebuild](#datasets-collected-after-the-cutoff) does not change this. The time
  stored by the collection decides, not the cutoff.

`FeatureSet.pull_requests_observed_at` holds the deciding time, and
`FeatureSet.unobserved_weeks` counts the weeks left out because of it. Without a
complete week, `calibrate_model` raises a `ValueError` that names the cause and what
to do.

`collect` stores for each pull request the time just before its page was requested, and
reads the list of all states last. The earliest of these times is therefore never later
than the time up to which the list is complete. A slow collection loses only weeks that
ended after that earliest time.

In a dataset [collected with version 0.1.1 or
earlier](cohort-collection.md#observation-times), the time was taken after the whole list
had been read. A week that ended meanwhile still counts there, although pull requests
from its last minutes can be missing.

## Dismissed reviews

GitHub replaces the state of a dismissed review with `DISMISSED`. The dismissal event
says when that happened and what the review was before. `calibrate`,
`prepare-validation`, the Python API and the live workflow script share these rules:

- An approval or change request dismissed at or after the cutoff of a rebuilt history
  counts as if it had not been dismissed.
- One dismissed before the cutoff, or at the cutoff when the history was not rebuilt,
  keeps its submission time as a substantive review, but not its decision. It was
  already withdrawn, so it does not count in requested-change prevalence.
- A review recorded as comment-only is never a substantive review, whenever it was
  dismissed.
- When a review has several dismissal events with its ID, only the first counts.
- When the original state is not known, the review counts as substantive at its
  submission time, without a decision, even if it was only a comment. This applies to
  an event without the review ID or state, and to a review without a matching event in
  its pull request.
- A dismissal without a review ID cannot be matched to a review, so it changes none. If
  the same review was dismissed again with its ID, that later dismissal counts as the
  first. The same holds for an ID that no stored review has.

For example, a change request is submitted on 28 June and dismissed at exactly
`2026-07-01T00:00:00Z`, which is also the cutoff:

- Collected in September, the history is [rebuilt](#datasets-collected-after-the-cutoff)
  from events before the cutoff. The dismissal is not one of them. It is read only to
  restore the original state, so the review counts as a change request.
- If every pull request and review had been observed by the cutoff, nothing is rebuilt and
  an event at the cutoff still counts. The review is stored as dismissed, so it keeps its
  submission time but has no decision.

`collect` stores a state or ID that it does not support, or that GitHub left out, as
unknown. The collection stays complete, and the unsupported value is not kept. `collect`,
`inspect`, `calibrate`, `prepare-validation` and the live workflow script print how many
dismissals in the whole dataset have an unknown value, if any do. A dismissal with both
values unknown counts once. If it is dated at or after the cutoff, the decision that was
known at the cutoff is lost.

A review dismissed while `collect` was running can still be stored with its decision,
which then counts.

Datasets collected with version 0.1.1 or earlier lack the review ID and state. They
stay readable with an unchanged content hash, but a dismissal after the cutoff still
removes the decision, and a dismissed comment counts as substantive. To avoid both, repeat
the same `collect` command with `--resume`, which adds the original decisions. These
dismissals are not in the printed count; `inspect` lists them separately.

## Datasets collected after the cutoff

When any pull request created before the cutoff, or any of its reviews, was observed
after it, that snapshot cannot say what was known at the cutoff. For pull requests,
the end of the list fetch decides; see [observation
times](cohort-collection.md#observation-times). The builder then rebuilds the whole
dataset from events dated strictly before the cutoff, with the same code as
[`prepare-validation`](validation.md#split-semantics). A dismissal at or after the
cutoff is read only to restore the state it replaced. An event exactly at the cutoff
is left out of a rebuilt view; a dataset whose pull requests and reviews were all
observed by the cutoff is not rebuilt and still includes it.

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
certified. A pull request whose last close before the cutoff came before the analysis
interval, with no reopening between that close and the cutoff, is left out: the
collector kept it only because of a later reopening, which was not known at the
cutoff. One reopened in between stays in the counts as a `reopened` exclusion.

A dataset with no pull request created before the cutoff has nothing to rebuild.
`FeatureSet.observed_after_cutoff` counts the pull requests observed after the
cutoff, including undated ones created at or after it. It does not count late
reviews. `calibrate_model` raises a `ValueError` when no pull request is usable and
either the history was rebuilt or this count is above zero.

`FeatureSet.rebuilt_history` holds the readiness, origin and exclusion counts of
the rebuilt view, or `None` when no rebuild was needed. An account deleted later can
still reach the result; see [split semantics](validation.md#split-semantics).

## CI observations

[Optional CI checks](cohort-collection.md#ci-checks) are counted only when their collection
is complete, and when they finished and were observed by the cutoff. A check without an
observation time comes from an older dataset and needs only to have finished. Checks on
merge groups and trunk are left out. A feature is emitted only when its SHA matches the PR
head snapshot known by the cutoff. `ci_coverage` is the `(validly_attributed, observed)`
count. A [rebuilt history](#datasets-collected-after-the-cutoff) has no CI
observations, so `prepare-validation` states CI as `unavailable` even if `collect` read it.

Each check stays a separate observation with its source and attempt. Runtime is absent
without a valid start time, so a commit status never has one, and its `completed_at` is the
time it was reported. An attempt of `None` is unknown: a success may follow failures that
nobody recorded, so these observations give no first-attempt failure probability.
Calibration does not use them for any parameter.

## Delivery history

`FeatureSet.pipeline` holds the production deployments and trunk checks from strictly before the cutoff, whether or not
the pull-request history is rebuilt. `observe_pipeline` builds it from the collected dataset, because a rebuilt view has no
delivery history. [Deployment pipeline](calibration.md#deployment-pipeline) gives the rules.
