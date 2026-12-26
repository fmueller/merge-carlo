# Cohort collection

Use only a repository you are authorized to analyze. Credentials come from
`GITHUB_TOKEN`, never a command-line argument. Collection performs GETs only.

```bash
uv run merge-carlo collect --repo OWNER/REPO \
  --start 2026-01-01T00:00:00Z --end 2026-02-01T00:00:00Z \
  --out out/cohort --workspace /private/path/merge-carlo-key
```

The workspace directory is created owner-only if absent, must have an existing
parent, and must be outside the dataset. Keep it private and reuse it across
extractions for stable actor pseudonyms. The dataset directory must be empty or
absent. Its `dataset.sqlite` contains projected observations, not raw responses.
Do not run multiple collectors against the same dataset concurrently.

Repeat the command with `--resume` to reconcile an existing extraction. The
repository's immutable ID, analysis interval and API version must match. Each
run enumerates currently open PRs and then all states from page one, follows Link
pagination, and unions immutable IDs. There is no update-time cutoff. The cohort
includes creations in `[start, end)` and older PRs whose current open/closing
evidence overlaps the interval; uncertain close times are retained conservatively.
Every retained PR gets one derived attribution record. Strict readiness is the
default: one observed `ready_for_review` event is used, while a current
non-draft snapshot alone is not evidence that the PR was created ready. A
non-draft snapshot whose source `updated_at` still equals `created_at` supports
reconstruction at creation. Otherwise readiness is unknown and excluded from
ready-based calibration rather than assigned zero draft time. Calibrating a
dataset collected after the training cutoff does not use that reconstruction,
because draft state is undated; see [datasets collected after the
cutoff](feature-builder.md#datasets-collected-after-the-cutoff). Reopened PRs
and repeated draft/ready lifecycles remain in totals but are explicitly
ineligible for mechanistic fitting. Incomplete lifecycle history is also
ineligible.

The optional `--attribution-config PATH` loads bounded, data-only YAML. It can
select the explicit created-at proxy and declare work origin by immutable GitHub
actor ID:

```yaml
readiness_policy: created_at_proxy
actor_origins:
  - actor_id: 123456
    origin: ai
    basis: assumed
```

The allowed origins are `human`, `ai`, and `non_ai_automation`; allowed bases
are `observed`, `derived`, `proxy`, `assumed`, and `synthetic`. Stronger bases
win deterministic conflicts in that order. A tie between different origins
stays `unknown` with `conflicting_mapping` recorded. Missing and unmapped authors
also stay unknown. Account kind is retained independently: a `Bot` is never
treated as evidence of AI-assisted work. The local mapping is not copied into
the dataset; only each PR's resolved origin and basis are exported. No detector
or `ai_generated_ratio` exists.

Reviews and issue lifecycle events are paginated for every selected PR. This is
the issue-events endpoint, not the non-archival repository activity Events API.
Non-lifecycle events such as labels are discarded. GitHub's `convert_to_draft`
event is stored as `converted_to_draft`; datasets collected with version 0.1.1 or
earlier lack it. A `review_dismissed` event keeps the ID and original state of the
dismissed review, but not the dismissal message; collect again to add them to an older
dataset. CI is explicitly
`not_requested`; derived attribution features are computed locally. Malformed
projected records or ambiguous duplicate
snapshots yield `partial`; newer PR `updated_at` values supersede older ones.
Collection is not a point-in-time transaction on GitHub: concurrent changes or
deletions can still prevent reconstructing an exact historical repository state.

`--api-version`, `--max-pages`, `--max-requests`, `--max-records` and
`--max-payload-bytes` configure the bounded transport. Budgets apply per
collection (payload bytes per page), not to the whole extraction. A limit or
failed child collection cannot become empty complete history. Exit codes are
0 for complete requested collections, 3 for incomplete/source data or access
failure, and 2 for invalid input. Inspect statuses in the SQLite export to
distinguish partial, unavailable and not requested.

A first extraction writes an incomplete manifest before enumerating PRs. Final
replacement is transactional; an interruption preserves that partial marker or
the prior extraction. Resume replaces observations and children rather than
appending duplicates or reusing a saved page offset.

Analysis bounds, retrieval completion time, and source/observation timestamps
are distinct; see [observation times](#observation-times). Lifecycle events retain
`created_at`. `ProjectedStore.historical(id, cutoff)` excludes snapshots whose fetch
ended after the cutoff and undated legacy snapshots; it filters lifecycle events by
source time. This conservative reader is not a calibrated feature pipeline, and
does not certify history completeness. Read statuses from `export` alongside it.
The downstream [feature builder](feature-builder.md) applies the complete
cutoff, local-week, review, outcome, size, and CI-attribution contracts to an
export.
Snapshot observation time affects semantic hashes; identical observations at the
same observation time hash independently of page order. Resume at a later time
can legitimately change the content hash even if the API fields do not change.

## Observation times

A pull request can change while `collect` reads the list, so each stored pull request
carries two times:

- `observed_at` is taken just before the request for its page is sent, after any wait,
  retry or redirect. The row shows every change made before it. Only this time can
  certify that something had not happened yet: a missing merge, a complete training
  week, or a list read after the validation interval ended.
- `fetched_at` is taken after both pull-request lists have arrived. The row shows
  nothing later. A view at a cutoff uses the row directly only if this time is not
  after the cutoff. Otherwise it is
  [rebuilt from dated events](feature-builder.md#datasets-collected-after-the-cutoff).

A row can show a merge dated after its own `observed_at`. The merge is kept, but its
outcome within a horizon is left undefined when the horizon ends after `observed_at`.
Counting only the merges seen in time would favor merged work.

When a pull request is on both lists, the row with the newer `updated_at` is stored
with the time of its own page. If both rows are the same, the later request counts,
because it saw the row unchanged.

A review has only `observed_at`, taken after its pull request's reviews have arrived.
It needs no earlier time: reviews are requested after both lists, so the
`observed_at` of the pull request is also earlier than that request. A missing review
is certified only up to that earlier time.

The times come from your computer's clock, and event dates come from GitHub. The
guarantee assumes that your clock is not ahead of GitHub's, is not set back during a
collection, and that GitHub's answer includes every change made before the request. If
your clock is ahead by some seconds, a merge in those seconds can still be missed. The
same holds for a merge in the same second as the request, because GitHub dates have no
fractions of a second. If your clock is behind, a row changed in those seconds can
reach a view at an earlier cutoff. The feature builder ignores its later merges and
reviews, but not its undated size, head commit and draft state; `historical` returns
the row as stored. Keep the clock synchronized, and collect well after the intervals
you analyze.

Datasets collected with version 0.1.1 or earlier have no `fetched_at`. They stay
readable with the same content hash and results. Their `observed_at` was taken after
both lists had arrived, so a merge during that time can be recorded as missing.
Collect again if a training week, the validation interval or an outcome horizon you
rely on ended while the lists were being read. Version 0.1.1 and earlier cannot read a
dataset with `fetched_at`.

## Verification status

Automated verification uses synthetic HTTP fixtures only. One live collection, of
the public repository `helm/helm`, completed after v0.1.1. Inspection and
[calibration](calibration.md#calibrate-from-the-command-line) are available through
the CLI. The persisted `simulate` and `report` commands consume the resulting
model and scenario artifacts.
