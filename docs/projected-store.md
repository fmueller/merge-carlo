# Projected observation store

`merge_carlo.store` is an offline Python API. It does not collect a cohort or
provide `collect --resume`; those are downstream v0.1.0 work.

Create `WorkspaceKey.create(Path("private-workspace"))` once, outside any
shareable artifact directory. Reopen with `WorkspaceKey(Path("private-workspace"))`.
The directory is owner-only (0700), and `actor.key` is a random 32-byte secret
(0600). Existing unsafe permissions, symlinks, and invalid keys are rejected.
Back up this directory privately: there is no key recovery or automatic rotation.
No reversible mapping of actors or check names is retained. HMAC-SHA256 maps
immutable GitHub actor IDs into workspace-specific identifiers **before SQLite
storage**, retaining actor kind separately. Losing the key loses continuity; a store rejects a different key.
Pseudonymization is not anonymization. Repository IDs and activity remain sensitive.

```python
from pathlib import Path
from uuid import uuid4

from merge_carlo.store import Batch, Manifest, ProjectedStore, WorkspaceKey

key = WorkspaceKey.create(Path("private-workspace"))  # once only
extraction = Manifest.model_validate({
    "id": uuid4(),
    "repository_id": 17,
    "api_version": "2022-11-28",
    "analysis_start": "2026-01-01T00:00:00Z",
    "analysis_end": "2026-02-01T00:00:00Z",
    "retrieved_at": "2026-02-02T00:00:00Z",
})
with ProjectedStore(Path("observations.sqlite"), key) as store:
    store.save(extraction, [Batch("pull_requests", [], status="partial", reason="interrupted")])
    analytical_content = store.export(extraction.id)
    content_hash = store.content_hash(extraction.id)
```

## Projection and schema contract

The schema holds `schema_migrations`, `workspace` (key fingerprint only),
`extractions`, `pull_requests`, `reviews`, `lifecycle_events`, `ci_observations`,
`derived_features`, and `collection_status`; schema 2 adds `merge_queue_events` and
`merge_queue_configuration`, and schema 3 adds `deployments`, `deployment_statuses` and
`trunk_updates`. Initialization and schema recording
are one write transaction. Reopening is idempotent; unknown versions
are rejected, never downgraded. A new file has schema 1. The first save of a [CI
record](#ci-records) with a source, of a CI collection with a scope, or of
[merge queue data](#merge-queue-records) raises it to 2. This rebuilds `ci_observations` and
`collection_status` and adds the two tables; the content hashes of all stored extractions stay
the same. The first save of [delivery history](#delivery-records) raises it to 3, which only adds
tables, so a file of schema 2 opens as it is. The file keeps its schema when the records are removed,
and earlier versions of merge-carlo refuse it. A schema 2 file of a development version before the
merge queue data is refused too, and the message says to collect it again. A file of a newer schema is
refused with the advice to upgrade merge-carlo. Each connection enables foreign keys and
checks existing references. Child observations refer to the PR within their extraction; only
CI records may have none.
SQL binds all values; interpolated table names come only from source constants.

Only typed allowlisted fields survive projection: numeric immutable IDs, PR
numbers, constrained states, UTC timestamps, actor pseudonyms/kinds, commit SHA
identifiers, PR change counts, CI status/conclusion and readiness/origin fields
with provenance basis. A `review_dismissed` event also keeps the ID and the
original state of the dismissed review, and nothing else about it. Pull requests and
reviews keep their [observation times](cohort-collection.md#observation-times); one
without `observed_at` or `fetched_at` is stored without the field. Missing
optional fields remain null. Raw titles, bodies, descriptions, diffs, patches,
commit messages, emails, logins, avatars, URLs and check output are not stored.
Invalid retained fields reject the entire save with a static `StoreError`; they
do not become missing observations. Config metadata rejects extra fields and
hides input values in validation-error text.

Lifecycle projections accept ready/draft, closed/reopened, merged, and
review-dismissed events. The collector selects supported event records; an
unsupported event cannot silently produce a complete empty history. A dismissal
may hold `dismissed_review` with `review_id` and `state`, which is `approved`,
`changes_requested` or `commented`. GitHub's documentation gives the ID as a
string in one place and an integer in another; it is stored as an integer. The
dismissal message and commit are dropped. The collector always stores the object for
a dismissal. It replaces any other state or ID with null, and stores two nulls when
GitHub's object is missing or malformed, so an [unknown
value](feature-builder.md#dismissed-reviews) leaves the collection complete. An event
saved without the object keeps lacking it: the content hash of an older dataset does not
change, and its dismissals are not taken for unknown ones. Older versions of merge-carlo
cannot read a dataset with the field. `ProjectedStore.save` itself still rejects an
unsupported state or ID. Collection persists one derived attribution feature per PR
with readiness time, basis and policy; declared origin and resolution basis; and
mechanistic-fit eligibility with an explicit exclusion reason. Unknown origin is
never inferred from actor kind.

## CI records

A CI record is one check run or one commit status, never a summary of a commit:

| Field | Value |
|---|---|
| `source` | `check_run` or `commit_status`. The two can share an `id`. |
| `scope` | `pull_request_head`, `merge_group` or `trunk` |
| `head_sha` | The commit the check belongs to |
| `attempt` | A positive number, or null for unknown. `collect` stores 1 for a check of a merge group or of trunk whose workflow run was never repeated. For a repeated run of a merge group it stores [the attempt of the job](cohort-collection.md#repeated-workflow-runs). Any other attempt is null. |
| `first_attempt_complete` | Only on checks of a merge group whose workflow run was repeated, or states no attempt: true if [the jobs of the run show](cohort-collection.md#repeated-workflow-runs) that every check of its first attempt is stored, else false. Any other record lacks the field, so older datasets keep their content hash. |
| `job_list_reason` | Only on checks of a merge group whose workflow run was repeated and whose list of jobs did not fully arrive: the reason. The status of the collection does not change, except for a list with your token in it. Any other record lacks the field, so older datasets keep their content hash. |
| `status`, `conclusion` | As GitHub states them for a check run. For a status, `pending` has no conclusion; `success`, `failure` and `error` are the conclusion of a `completed` one. |
| `started_at`, `completed_at` | Check runs only |
| `created_at` | Commit statuses only: when the status was reported |
| `observed_at` | After the checks of the pull request had arrived |
| `check` | What [tells the check from others](#check-codes): `code` and `suite_id`, each null if unknown. A commit status has no suite. A record of an earlier version lacks the field. |

Extraction, `pr_id`, `scope`, `source` and `id` identify a record, so one check run can be
stored for a merge group and for trunk. A `pull_request_head` record needs a `pr_id`; the
other scopes may leave it null. URLs and output are not stored, and names and contexts only
as a code.

Checks of merge groups and of trunk are collections of their own. Their batch names the
scope, holds only records of that scope, and has its own status, so head checks can be
complete while group checks are denied:

```python
Batch("ci_observations", [], pr_id=7, scope="merge_group", status="unavailable", reason="permission")
Batch("ci_observations", trunk_checks, scope="trunk")
```

The exported status then has a `scope`. A batch without one covers head checks, and its
status is exported without the field, as before.

The fields `first_attempt_complete` and `job_list_reason` do not raise the schema version, which counts
changes of the tables. Earlier development versions cannot read a dataset with them.

A record without `source` has the shape of earlier versions. It still needs a `pr_id`, is
stored without the new fields, and keeps its content hash. A record with a `source` but
without `check` is stored as it is and keeps its hash too.

### Check codes

`save` takes `check` with the plain `name`, `app_id` and `suite_id`, and stores only a code
and the suite ID. The code is an HMAC-SHA256 with the workspace key, like that of an actor.
It covers different text for actors, check runs and commit statuses, so their codes differ
even if the name is the same. Another workspace gives other codes.

| Kind | What the code covers | Why |
|---|---|---|
| Check run | App ID and exact name | [Branch protection](https://docs.github.com/en/rest/branches/branch-protection) can require a check from one app, because another app may report the same name. |
| Commit status | Context in lower case | GitHub calls the context the label that tells one system from another, and [ignores its case](https://docs.github.com/en/rest/commits/statuses#create-a-commit-status). |

The code alone does not show a rerun, because two GitHub Actions workflows may use [the same
job name](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches).
`suite_id` is GitHub's ID of the check suite. GitHub Actions [creates one for each workflow
run](https://docs.github.com/en/pull-requests/how-tos/merge-and-close-pull-requests/troubleshooting-required-status-checks),
and a rerun [keeps the workflow run](https://docs.github.com/en/actions/reference/workflows-and-actions/contexts#github-context).
For other apps, a suite [holds the check runs of one app for one
commit](https://docs.github.com/en/rest/guides/using-the-rest-api-to-interact-with-checks).
Compare two check runs like this:

- **The same `id`: one check run stored twice**, for example for a merge group and for trunk.
- **Different IDs with the same code, suite and commit: a rerun**, except in the cases below. Both
  values must be known. Only a known `attempt` says which came first, and the code never sets it.
  If both have attempt 1, two jobs share the name or a workflow created the checks itself. If a job
  that was not repeated is listed again under a later attempt, it looks like a rerun but has the
  times of the first.
- **The same code in different suites of one commit: no rerun of a GitHub Actions job.** It is
  another workflow with the same job name, or a second run of the same workflow, for example for
  another event.
- **The same code on different commits: the same app and name.** That is the same check unless two
  workflows share the job name.
- **An unknown code matches nothing**, not even another unknown one. The code is unknown if
  GitHub's answer has no usable name, no app for a check run, or contradictory names or apps for
  one check. The record is still stored.

What GitHub's answer cannot separate:

- Two jobs with the same name in one workflow run look like a rerun. This includes matrix jobs
  whose `name` uses only some of the matrix values. GitHub does not document how it names other
  matrix jobs. Its [public
  code](https://github.com/actions/runner/blob/55f52e57985ab40b2bce0e5747564787525abaae/src/Sdk/WorkflowParser/Conversion/JobNameBuilder.cs)
  adds the values to a fixed name, which normally gives each job its own code, and cuts names of
  more than 100 characters, which can make two equal.
- A check run that a workflow creates itself with `GITHUB_TOKEN` [can land in the
  suite](https://docs.github.com/en/pull-requests/how-tos/merge-and-close-pull-requests/troubleshooting-required-status-checks)
  of another workflow run. If it has the name of a job there, it looks like a rerun of that job. A
  real repeat of it can land in yet another suite and then does not look like one.
- An app other than GitHub Actions [may update its check
  run](https://docs.github.com/en/rest/checks/runs#rerequest-a-check-run) instead of creating a
  new one. The dataset then has only the later result.
- A name that changes with every attempt gives a new code each time.

Several statuses with one context are successive reports, such as `pending` and then `success`.
They do not show whether the check was repeated.

**A check cannot be selected by its name later.** The name is not in the dataset, and no command
turns a name into a code or back. Only someone with the workspace key could compute the code of a
name they already know.

## Merge queue records

A `merge_queue_events` record belongs to a pull request:

| Field | Value |
|---|---|
| `id` | GitHub's opaque node ID, because these events have no numeric one |
| `event` | `added_to_merge_queue` or `removed_from_merge_queue` |
| `created_at`, `observed_at` | When it happened, and when the list had arrived |
| `reason` | Why an entry was removed, one of six [supported values](cohort-collection.md#merge-queue-history), or null for unknown |
| `before_sha` | GitHub's `beforeCommit` of a removal, or null. It alone does not show that the commit belongs to a merge group. |

A `merge_queue_configuration` record has no `pr_id`. It holds the node ID of the queue, the
time it was read as `observed_at`, and its limits, waits in minutes, `merge_method` and
`merging_strategy`. A missing setting is null. Who added or removed an entry is not stored.

An export has these two arrays only if the extraction has a status for them, so the content
hash of every other extraction stays the same.

## Delivery records

These records come from the [delivery history](cohort-collection.md#delivery-history) and have no
`pr_id`. Each has GitHub's numeric `id`, a `created_at` and an `observed_at`.

| Collection | Other fields |
|---|---|
| `deployments` | `sha`; `environment`; `task`, a code; [`repeat`](#repeated-deployments), which is `none`, `retry`, `redeployment`, `rollback` or null for unknown; `statuses`, the completeness of its status history |
| `deployment_statuses` | `deployment_id`; `state`, one of GitHub's eight, including `waiting`; `environment` or null |
| `trunk_updates` | `update`, GitHub's activity type; `before_sha`; `sha`, the commit after it; `checks`, the completeness of the checks on that commit |

`environment` holds a `code` and `production`, which is true only if the operator declared the
name. `save` takes the plain name and task and stores an HMAC-SHA256 with the workspace key, over
the name in lower case and the exact task. Names of environments can hold branch or customer names,
so they are not stored, and neither are refs, descriptions, payloads, URLs and the people involved.
The commit identifies what was deployed.

`conflict_work` and `review_tool_metadata` have a status but no table and no record.

### Repeated deployments

`collect` decides `repeat` by [these
rules](cohort-collection.md#retries-redeployments-and-rollbacks) and stores the answer, because the
earlier deployments that it depends on may lie outside the interval and are not stored.

**A stored `redeployment` alone does not show that the attempt before it succeeded.** Development
versions before `retry` existed stored it for every repeat, also after a failure. Such a dataset still
opens with the same content hash, its answers stay as they are, and its history stays `partial`. The
file does not say which version stored the answer. If the attempt lies in the interval, its stored
statuses can show its result. Those of an earlier attempt are not stored, so collect again, within 90
days of that attempt.

The value `retry` does not raise the schema version. The version counts changes of the tables, and
this is only a new value in a record, as with the new [reasons](#atomicity-and-semantic-hashes). No
released version reads schema 3. An earlier development version cannot read a dataset with a `retry`
or a `waiting` status.

## Atomicity and semantic hashes

Pass **one reconciled batch per collection**, not one batch per HTTP page. Child
batches require `pr_id`, the immutable PR ID (not its repository-local number); a CI
batch for merge groups or trunk may leave it out.
Identical duplicate records collapse. Conflicting duplicates and repeated batches
are rejected rather than resolved by arrival order. Batch order does not matter.
Every supplied batch preserves `complete`, `partial`, `unavailable`, or
`not_requested` and its constrained reason. Omitted batches are not declared
complete; unavailable/not-requested collections cannot contain observations.
The [reasons](cohort-collection.md#when-a-collection-is-incomplete) `invalid_record` and
`conflicting_records` were both stored as `invalid_payload` before. Without them, the
file could not say whether a new attempt can help. An older dataset keeps its reason and
its content hash. `rate_limit_stop` marks a collection that was [left
out](cohort-collection.md#when-github-keeps-refusing); earlier versions requested it and stored
`retry_limit`. Versions that do not know the new reasons cannot read them.

`save` replaces only the named extraction in one transaction, including its old
children and statuses. A failure or interruption rolls back to the previous
extraction. Use separate connections in separate threads; SQLite serializes
writers with its bounded default busy timeout. Export reads one transactional
snapshot. Caller-owned raw inputs must not be mutated during a save.

Exports have `schema_version: 1`, projected table arrays, collection statuses and
semantic manifest fields. Hashes are SHA-256 over UTF-8 canonical JSON: sorted
keys, compact separators, finite values, normalized UTC timestamps, and sorted
deduplicated records. Extraction UUID and retrieval time remain in the local
manifest but are excluded from analytical content and its hash. Analysis bounds,
API version, repository, source timestamps and collection status are included.
Thus page layout and completion order do not change a hash, while an actual
observation or completeness change does. Hashes are workspace-specific because
actor pseudonyms are workspace-specific. Hashes never cover physical SQLite bytes.

Only export the analytical content, not the private workspace directory. The
local database is trusted application state, not an arbitrary imported SQLite
file. The caller owns file placement, access to observation files and exports,
batch sizing, cohort reconciliation and retention policy.
