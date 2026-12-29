# Cohort collection

Use only a repository you are authorized to analyze. Credentials come from
`GITHUB_TOKEN`, never a command-line argument. Collection only reads. It sends REST GETs
and, with `--merge-queue`, two fixed [GraphQL
queries](github-transport.md#graphql-queries).

```bash
uv run merge-carlo collect --repo OWNER/REPO \
  --start 2026-01-01T00:00:00Z --end 2026-02-01T00:00:00Z \
  --out out/cohort --workspace /private/path/merge-carlo-key
```

Give `--start` and `--end` a UTC offset, such as `Z`. In UTC, both must be within the years 1 to 9999.
If one is not, `collect` names it and exits with code 2 before it sends a request or creates anything.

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

### The attribution file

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

`collect` and the [local workflow script](live-workflow.md) check this file before they send a request
or create anything. If they cannot read or use it, they exit with code 2 and name the file and the problem,
but no account ID or other value from it. An empty file means the defaults. The [rules for other YAML
files](configuration.md#how-a-file-is-checked) apply here too: write each key once, and write several merged
blocks as one list, `<<: [*first, *second]`, of which the first one wins.

A file from version 0.1.1 may need a change:

- Two `actor_origins` lists: join them. Version 0.1.1 kept only the last one, without a message.
- Two `<<` in one block: write one list.
- Merged blocks that set the same key: write that key beside `<<`, with the value you want. Which block won
  before depended on the PyYAML version.

Then repeat `collect` with `--resume` to correct the origins in an existing dataset.

### Reviews and lifecycle events

Reviews and issue lifecycle events are paginated for every selected PR. This is
the issue-events endpoint, not the non-archival repository activity Events API.
Non-lifecycle events such as labels are discarded. GitHub's `convert_to_draft`
event is stored as `converted_to_draft`; datasets collected with version 0.1.1 or
earlier lack it. A `review_dismissed` event keeps the ID and original state of the
dismissed review, but not the dismissal message; repeat the command with `--resume` to add
them to an older dataset. A state or ID that merge-carlo does not support is [stored as
unknown](feature-builder.md#dismissed-reviews) and counted. CI is
`not_requested` unless you [ask for it](#ci-checks); derived attribution features are
computed locally. Any other malformed record, or two conflicting snapshots of one record, makes the collection
[incomplete](#when-a-collection-is-incomplete). A record with a number in place of a date and time is
malformed too. Newer PR `updated_at` values supersede
older ones.
Collection is not a point-in-time transaction on GitHub: concurrent changes or
deletions can still prevent reconstructing an exact historical repository state.

`--api-version`, `--max-pages`, `--max-requests`, `--max-records` and
`--max-payload-bytes` configure the bounded transport. Budgets apply per
collection (payload bytes per page), not to the whole extraction. A limit or
failed child collection cannot become empty complete history. Exit codes are
0 for complete core collections, 3 for incomplete core data, a source or access
failure or a [local storage failure](#when-the-dataset-cannot-be-stored), and 2 for invalid input. Missing [CI checks](#ci-checks), [merge queue
history](#merge-queue-history) and [delivery history](#delivery-history) do not change the code.
If GitHub refuses the repository itself, `collect` exits 3, stores nothing, and says whether the
token was rejected, access was denied, or the repository was [not found](#access).

### When the dataset cannot be stored

If the disk is full, a file or directory cannot be created, read or written, or another program is using the
dataset, `collect` says so and exits 3. It exits 2 for a damaged dataset, a wrong option, or an existing
workspace directory whose key is missing, damaged or not private to you. The directory needs mode 700 and
its `actor.key` mode 600.

With `--resume`, `collect` checks the whole dataset before it sends a request. If the file or a stored record is
damaged, it refuses the dataset and leaves the file as it is, even if a new collection would replace that part. Only
the unfinished write of a killed `collect` is undone first. It also refuses a dataset of more than 1 GB or 1,000,000
records, which `inspect` cannot read either. merge-carlo cannot repair a damaged dataset: restore a copy, or collect
into a new directory. If the stored fingerprint of the key is damaged, the message is `workspace key mismatch`.

`inspect` exits 2 for a damaged dataset. It also says if the dataset does not exist, or if a killed `collect` left a
write that `--resume` can undo. It works without the key, so it does not check the fingerprint. No check can find a
value that was changed into another valid one.

A save that fails changes nothing that is already stored. A first run stores an extraction without pull
requests before it requests them. With `--ci-checks`, `--merge-queue` or `--delivery-history`, `collect` saves
twice if the dataset has none of this optional data yet, so new core data can already be stored. Correct the
cause, then repeat the command with `--resume`.

If a first run stops before it stored anything, `collect` removes the dataset it created, and a workspace
whose key it could not finish. If `--out` holds no `dataset.sqlite` afterwards, correct the cause and repeat the
same command without `--resume`. A complete key stays, and so does an empty `--out` directory. `collect` never
removes a dataset that holds an extraction, that another program is using, or that this run did not create.

Files can stay if the process was killed, the computer stopped, you pressed Ctrl+C while `collect` was already
stopping, or it could not delete them. Version 0.1.1 also left some after a full disk. If the same command is
then refused, make sure that no other `collect` is running and check by hand:

1. If the message is `invalid private workspace`, delete the workspace directory only if it is empty or holds
   nothing but an `actor.key` of fewer than 32 bytes. Never delete it because of the message alone: a lost key
   cannot be restored.
2. If `--out` must be empty, repeat the command with `--resume`. This continues a stored extraction and undoes
   an unfinished write. Delete `dataset.sqlite` only in these two cases, then repeat the command without
   `--resume`:
   - `collect` says that the file holds no merge-carlo dataset, and its size is now 0 bytes.
   - `collect` says that resume requires one existing extraction, and `inspect --dataset` with that file says that
     the dataset holds 0 extractions.

## Access

A public repository can be read without a token, except for the [merge queue
history](#merge-queue-history). For a private one, a [fine-grained
token](https://docs.github.com/en/rest/authentication/permissions-required-for-fine-grained-personal-access-tokens)
needs read access to:

| Data | Repository permissions of a fine-grained token |
| --- | --- |
| Repository | Metadata, which every fine-grained token has |
| Pull requests, reviews, lifecycle events | Pull requests |
| CI checks | Checks, Commit statuses |
| Merge queue events | Merge queues, Pull requests |
| Merge queue settings | Merge queues |
| Merge-group checks | Actions, Checks |
| Job lists of merge groups | Actions |
| Deployments, deployment statuses | Deployments |
| Trunk updates | Contents |
| Trunk checks | Actions, Checks |

A classic token needs the `repo` scope for all of them.

- **A fine-grained personal token cannot have Checks.** GitHub lists the Checks API among [what these
  tokens do not
  support](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens#fine-grained-personal-access-tokens-limitations).
  For the checks of a private repository, use a classic token or a token of a GitHub App.
- GitHub does not document which permission each field of its GraphQL API needs. The rows for merge
  queue events and settings name the permissions that cover this data by their name.
- The permissions come from GitHub's documentation, read on 2026-12-27, and were not checked against
  live GitHub.

`GITHUB_TOKEN` must hold the token alone. If it holds a space, a line break or another character
that is not allowed, `collect` exits 2 before any request and says so. A value of only spaces is
refused too; only an unset or empty variable means "no token". A line break is easy to get from a
file with Windows line ends or from a CI variable. Correct the value and repeat the command.

If GitHub refuses a part, `collect` and `inspect` explain each cause once and name the access of the
parts it affects:

- `authentication`: GitHub rejected the token, or the part needs a token and none is set. For merge
  queue events and settings, GitHub can also answer this way if the token of a GitHub App [lacks a
  permission](github-transport.md#graphql-queries).
- `permission`: GitHub denied access. The token may lack a permission, or a policy of the
  organization may block it. GitHub does not say which.
- `unavailable`: GitHub returned nothing or answered "not found". It does so [for private data that a
  token may not
  see](https://docs.github.com/en/rest/using-the-rest-api/troubleshooting-the-rest-api#404-not-found-for-an-existing-resource),
  but also if there is no such data or it was deleted. The advice is left out if another answer shows
  that the token has the access. CI checks need two permissions, so for them only a pull request with
  a complete answer shows it.

A rate limit, a server error or a broken connection has a [reason of its
own](#when-a-collection-is-incomplete) and is never reported as missing access.

A first extraction writes an incomplete manifest before enumerating PRs. Final
replacement is transactional; an interruption before it preserves that partial marker or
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

## CI checks

Add `--ci-checks` to also read the check runs and commit statuses of each pull request's
head commit:

```bash
uv run merge-carlo collect --repo OWNER/REPO \
  --start 2026-01-01T00:00:00Z --end 2026-02-01T00:00:00Z \
  --out out/cohort-checks --workspace /private/path/merge-carlo-key --ci-checks
```

To add the checks to an existing dataset instead, use its `--out` and add `--resume`. The same
holds for the options below.

This takes two more requests per pull request, or more for long lists, sent after all other
data. Only the head commit in the stored pull request is read, not earlier commits or trunk.
Checks of merge groups come with the [merge queue history](#merge-queue-history). If you stop
a first collection during these requests, the other data is already saved, and CI is
`unavailable` with the reason `interrupted`.

`--resume` replaces the whole dataset, so repeat `--ci-checks` with it. Without the option,
the stored checks are removed. With it, they stay with the rest of the earlier dataset
until the new run ends, so stopping that run keeps nothing new. They are then replaced even
if GitHub denied the new request or no longer has them. Copy the dataset first if you need
them.

CI is optional. If GitHub denies it, the rest of the dataset is still complete, the exit
code is 0, and a message says how many pull requests are affected and why:

- `complete`: both requests succeeded, even if they found nothing.
- `partial`: some checks may be missing, for example because a limit was reached. Those
  that arrived are stored.
- `unavailable`: a request was refused or failed and no check was found, or the stored
  pull request has no head commit.

Only `complete` collections reach the [CI
observations](feature-builder.md#ci-observations) of the feature builder.

Check runs and commit statuses need [different access](#access), and a token can have one
without the other. To add checks later, use a token with the missing access and repeat the
command with `--resume --ci-checks`.

What the stored checks can and cannot show:

- **No check is not a passed check.** GitHub deletes checks and statuses after a [retention
  period](https://docs.github.com/en/organizations/managing-organization-settings/configuring-the-retention-period-for-github-actions-artifacts-and-logs-in-your-organization),
  by default 90 days since October 2026. `collect` and `inspect` count the pull requests
  without any check and call their result unknown.
- **A success may not be the first attempt.** Reruns that GitHub still returns are stored
  separately. The list of checks does not number them, so the attempt is stored as unknown.
  Only checks of [merge groups](#repeated-workflow-runs) can have the number of a repeated attempt.
- **Names are stored only as codes.** A code made with your private workspace key, together with
  GitHub's ID of the check suite, tells a rerun from a different check. An unknown name is never
  matched with another. You cannot select a check by its name later. See [check
  codes](projected-store.md#check-codes) for what GitHub's answer cannot separate.
- **A commit status has no runtime.** GitHub states only when it was reported.
- **A failed check is not a defect.** `inspect --quality-signals` counts it only as a [pre-merge
  failure](quality-signals.md#failed-checks-from-the-dataset).
- If a commit has more than 1,000 check suites, GitHub returns check runs of the latest
  1,000 only and `collect` does not notice.

`inspect`, `calibrate`, `prepare-validation` and `collect --resume` refuse a dataset of more than
1,000,000 records, and checks count. If yours is refused, collect without `--ci-checks` or a shorter
interval into a new directory.

## Merge queue history

Add `--merge-queue` to also read when pull requests entered and left GitHub's merge queue,
the current queue settings, and the checks of the merge groups. It works alone or together
with `--ci-checks`:

```bash
uv run merge-carlo collect --repo OWNER/REPO \
  --start 2026-01-01T00:00:00Z --end 2026-02-01T00:00:00Z \
  --out out/cohort-queue --workspace /private/path/merge-carlo-key --merge-queue
```

This needs a token, also for a public repository, because GitHub documents the history of queue
events only in GraphQL, which requires one. It takes one request for the settings, one per pull
request, and two per commit at which a pull request left the queue, or more for long lists. Each
[repeated workflow run](#repeated-workflow-runs) of a merge group takes one more. A private
repository also needs the [access of each part](#access).

Like CI checks, this data is optional and comes last. A denied request leaves the rest of the
dataset complete and the exit code at 0. `--resume` replaces the whole dataset, so repeat
both `--merge-queue` and `--ci-checks` with it if you want to keep the data of both. If
optional data is already stored, the earlier dataset stays until the new run ends. It is then
replaced even if GitHub denied the new request or no longer has the data. Copy the dataset
first if you need it.

What is stored:

- **Entries and removals** with their time. A merge is also a removal, with the reason
  `merged`. GitHub documents the reason as free text without listing its values. merge-carlo
  keeps `merged`, `merge_conflict`, `failed_checks`, `checks_timed_out`, `manual` and
  `branch_protection_failure`, which public repositories show, and stores any other as unknown.
- **The queue settings of the default branch**, with the time they were read. They may not
  apply to earlier entries. Queues of other branches are not read.
- **Checks of merge groups**, separate from the checks of the pull-request head and with their
  own completeness. GitHub names the commit at which a pull request left the queue, but does
  not document that it is the commit of the merge group. merge-carlo stores its checks only if
  GitHub Actions has a workflow run for that commit that the `merge_group` event started. Only
  the checks of those runs are stored, because trunk can move to the same commit and get
  checks of its own. Their names are stored as [codes](#ci-checks) too.

`inspect` summarizes this in `merge_queue` of `inspection.json` and in `report.md`:

- **No history is `unavailable`, never "no queue".** This holds if GitHub denied it or
  returned no event. If you did not ask for it, only `inspection.json` says so.
- **Only `merge_conflict` is an ejection reason that GitHub states.** Every other removal
  except a merge counts as `unknown`. `failed_checks` does not say whether this pull request,
  an earlier one in the group or a flaky check caused the failure.
- **Verification time** of a merge group runs from the start of its first check to the end of
  its last, without skipped ones. It is measured only if all requested group checks of the pull
  request arrived, and those of the first attempt finished and were not cancelled. If a workflow
  run was repeated, only its [first attempt](#repeated-workflow-runs) counts.

What the history cannot show:

- Verification time leaves out the wait for a runner and the checks of other CI services. If
  another service is slower than GitHub Actions, the real time was longer.
- A group that GitHub rebuilt before the pull request left the queue is not found, and neither
  is the group of a pull request that is still queued.
- GitHub deletes workflow runs and checks after the same [retention period](#ci-checks). Without
  them the group checks are `unavailable`, or `partial` if some are left. If it deleted only one
  of several runs of a group, nothing shows that its checks are missing.
- If a workflow run of a group ends while `collect` reads its checks, a late check can be missing
  and the measured time too short. Collect after the groups have finished.
- The time from entering the queue to the merge includes waiting for other entries. It is not
  verification time, and no command offers it as such.
- **No simulation assumption is derived from this history.** Set the queue policy of a scenario
  yourself.

### Repeated workflow runs

A check of a workflow run that was never repeated has attempt 1. For a repeated run of a merge group,
`collect` also reads [the jobs of the run](https://docs.github.com/en/rest/actions/workflow-jobs#list-jobs-for-a-workflow-run),
which state their attempt and their check run. A check gets the attempt of its job. The attempt
stays unknown if

- the check has no job, for example because a workflow created the check itself;
- two jobs name the check, or its job has no valid attempt, belongs to another run or commit, or names
  a check run of another repository, which includes the new name of a renamed one; or
- GitHub denied the list of jobs, or it broke off. `inspect` then says for how many merge-group
  commits, and why. The stored checks and their completeness stay as they are, except that a list
  with your token in it makes the group checks `partial`, so that you are told to revoke the token.

`inspect` then measures the group from the first attempts of all its workflow runs. Later attempts
and the pause before them never count. If one first attempt is not fully known, the group is not
measured. This holds if

- the attempt of any check of the repeated run is unknown;
- GitHub lists a job of the first attempt whose check is not stored;
- a later attempt has more jobs of one name than the first. Then a job of the first attempt is
  missing, or the workflow made other jobs in the rerun, for example from a matrix that was skipped
  before;
- a job of a later attempt that was not skipped started before the repeat, but no earlier job has its
  name and times. It may belong to the first attempt; or
- GitHub leaves out a name or time that these comparisons need, or says that the repeat began before
  the first attempt ended.

GitHub's documentation, read on 2026-12-27, does not say how the list shows a job that was not
repeated when only the failed ones were. These rules give the same time if it appears once with
attempt 1 or again under the later attempt, and none if it appears only under the later attempt.
None of this was checked against live GitHub.

Two gaps remain, and in both the measured time can be too short:

- A job of the first attempt is not noticed as missing if GitHub returns neither the job nor its check,
  and either no later attempt has the job or another job shares its name.
- The list of runs states only when the latest attempt began. For a run with three or more attempts and
  two jobs of one name, GitHub could list one of them under the first attempt and the other only from a
  middle attempt on. This is not noticed if the other one started when the listed jobs of the first
  attempt had ended.

The names of jobs, steps, runners and workflows are not stored. Attempts of trunk checks are not read:
those of a repeated run stay unknown, and no result uses them.

## Delivery history

Add `--delivery-history` to also read deployments with their statuses, how the default branch
(trunk) changed, and the checks of those changes. It works alone or with `--ci-checks` and
`--merge-queue`. Name each environment that counts as production:

```bash
uv run merge-carlo collect --repo OWNER/REPO \
  --start 2026-01-01T00:00:00Z --end 2026-02-01T00:00:00Z \
  --out out/cohort-delivery --workspace /private/path/merge-carlo-key \
  --delivery-history --production-environment live --production-environment live-eu
```

**No environment counts as production unless you declare it**, not even one called
`production`. GitHub's own `production_environment` flag is not used, because GitHub sets it
from the name by default. The case of a name does not matter, because GitHub [ignores
it](https://docs.github.com/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments).
The names you declare are not stored, so repeat them with `--resume`.

The rules for optional data are those of [CI checks](#ci-checks): it comes last, a denied request
leaves the rest complete and the exit code at 0, and `--resume` replaces the whole dataset, so
repeat every option whose data you want to keep.

Collect after the interval has ended. Before that, later deployments and updates are missing, and
nothing in the dataset but its dates shows it.

**Cost.** One request per 100 deployments and one per 100 updates of trunk that GitHub has ever
recorded, because neither list can be limited to a past interval. Then one request per production
deployment and two per updated trunk commit in the interval, or more for long lists. If a
deployment in the interval repeats one from before it, the statuses of that earlier one are read too.
These are at most one per production environment and task, or more if several share one second. Each
takes one request, or more for a long list, and counts towards the same limit.
`--max-requests` also limits all requests for deployment statuses together, and all for trunk
checks together. By default that is 1,000 deployments and 500 commits. The newest are read first.
At the limit no further one is started, but the last one is finished, so its retries and further
pages can exceed the limit. Each deployment or update that was left out says `not_requested`, and
the collection is never `complete`. An attempt before the interval is not stored, so no record
says `not_requested` for it. If it is left out, the answer of its repeat is unknown.

A private repository needs the [access of each part](#access).

What is stored, each with its own completeness:

| Collection | Source | What it holds |
| --- | --- | --- |
| `deployments` | [Deployments](https://docs.github.com/en/rest/deployments/deployments#list-deployments) | Those created in the interval: commit, time, a code of the environment and of the task, and whether you declared the environment. |
| `deployment_statuses` | [Deployment statuses](https://docs.github.com/en/rest/deployments/statuses#list-deployment-statuses) | State and time, only for production deployments |
| `trunk_updates` | [Repository activities](https://docs.github.com/en/rest/repos/repos#list-repository-activities) | Each change of trunk in the interval, with the commit before and after it: a direct `push` or `force_push`, a `pr_merge`, a `merge_queue_merge`, or the creation or deletion of the branch |
| `ci_observations` of trunk | [Check runs](https://docs.github.com/en/rest/checks/runs#list-check-runs-for-a-git-reference) and [workflow runs](https://docs.github.com/en/rest/actions/workflow-runs#list-workflow-runs-for-a-repository) | GitHub Actions checks on the commit after each change |
| `conflict_work`, `review_tool_metadata` | None | Always `unavailable` with the reason `not_stated` |

- **An empty list of deployments is `unavailable`, never "no pipeline".** GitHub Actions can
  [use an environment without a
  deployment](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/control-deployments),
  and other tools need not report one.
- **GitHub deletes deployment statuses after 90 days, except the current one.** The statuses of an
  older deployment are therefore `partial`, whatever arrives. Collect within 90 days.
- **The updates of trunk are `complete` only if they form a chain.** Each update must start at the
  commit where the one before it ended, back to one before the interval. GitHub does not document
  how long it keeps these updates.
- **Trunk is the branch that is the default when you collect.** If the default changed, updates of
  the earlier default branch are missing. This shows as `partial` if the present one was created or
  missing during the interval, also in a new repository. If it is older, its updates from before
  the change are stored as updates of trunk, and nothing shows it.
- **Trunk checks come only from workflow runs that a `push` to trunk started.** A merge queue moves
  trunk to the commit of a merge group, and this tells the checks of both apart. Checks of other
  CI services, commit statuses, and runs started by a schedule, by hand or by another workflow are
  left out. A commit without such a run is `unavailable`, never successful.
- **Direct commits** follow from the updates and are `partial` as soon as there is a push. GitHub
  names only the last commit of a push, and a pull request merged on a computer and then pushed is
  a push too. Commit messages are never read.
- **Conflict work** is unavailable because GitHub states only whether a pull request conflicts now.
  **Review-tool metadata** is unavailable because GitHub does not state with which tool a review
  was made.

### Retries, redeployments and rollbacks

These are recognized only by comparing commits, tasks and results. Each production deployment is
compared with all earlier ones to the same environment, also those before the interval:

- `rollback`: a commit that was deployed before, after a different one. The results do not matter.
- `retry`: the commit of the deployment just before it, with a task that already ran since that
  commit came or returned, and the latest attempt of that task failed.
- `redeployment`: the same, but the latest attempt of that task succeeded.
- `none`: none of these. Another task on the same commit, such as a migration, repeats nothing.
- Unknown, if the list of deployments is incomplete, if the answer may depend on the order of
  events in the same second, which GitHub does not state, or if the result of that attempt is
  unknown. After two commits in one second, a repeat stays unknown until another commit is deployed.

Only the attempt that is repeated counts. In deploy, migrate, deploy on one commit, that is the first
deploy. Its result comes from its [statuses](https://docs.github.com/en/rest/deployments/statuses):

| Statuses of the attempt | Its repeat is |
| --- | --- |
| Any `success`, also with a `failure` before or after it, or if other statuses may be missing | `redeployment` |
| No `success` or `inactive`, all statuses are there, and the last one is a `failure` or `error` from before the repeat | `retry` |
| None | unknown |
| No `success`, but one may be missing: not all statuses could be read, or the attempt is more than 90 days old, so GitHub may have deleted one | unknown |
| No `success`, and the last one is `waiting`, `queued`, `pending` or `in_progress`, or came in or after the second in which the repeat was created | unknown |
| `inactive` without a `success` | unknown |

GitHub adds `inactive` by itself only to a deployment that succeeded, but anyone who may write
deployments can set it too, so alone it shows neither a success nor a failure. A status that names an
environment you did not declare is left out, as in the counts of `inspect`.

A retry is normal work of a pipeline, so it alone leaves the deployment history in `inspect`
`complete`. Redeployments and rollbacks are kept but not modeled. One of them, or an unknown answer,
makes the history `partial`. The statuses of an attempt before the interval are read but not stored.
If they cannot be read, or are of an attempt more than 90 days old, `deployment_statuses` is
not `complete` either.

What this comparison cannot show:

- Two jobs of one workflow that deploy the same commit with the same task to one environment, one
  after the other, look like a retry if the first one failed, and like a redeployment if it
  succeeded. After a failure the history can therefore be `complete` although nothing was retried.
- GitHub also reports a deployment that a reviewer rejected, or whose run was cancelled, as `failure`
  or `error`. Its repeat counts as a retry, although nothing may have been deployed before.
- A rollback by a new commit, such as a revert, is an ordinary deployment.
- A rollback to a commit that GitHub never listed for that environment is not recognized.
- A deployment counts for the environment that GitHub names now. If a status moved it to another
  one, that status keeps its own environment.

**A failed deployment is an observation of the pipeline, not a defect.** `inspect` summarizes the
history in `delivery` of `inspection.json` and in `report.md`. `calibrate` derives [how long a deployment
takes](calibration.md#deployment-pipeline) from it, and no other simulation assumption.

## When a collection is incomplete

`collect` then exits 3 and names what is missing. `inspect` prints the same lines at any
time, and saves them in `report.md` and in `incomplete_collections` of `inspection.json`:

```text
Collection incomplete. Parts affected: 2.
- reviews of pull request 1002 (number 12): invalid_record
- lifecycle events of pull request 1001 (number 11): network_error
```

One line for each reason follows, with the number of affected parts and what to do. At most
20 parts are named, and a line says how many were left out. They are sorted by reason in the
order of the table below, then as pull-request list, reviews and lifecycle events, then by
pull request ID, so the order is the same on every run. Every reason keeps its advice, even
if none of its parts is named. With `--json`, each line is the `message` of one object.

A problem with the pull-request list has no pull request ID, because the list itself is
incomplete. Nothing from a rejected record is shown. The IDs and numbers shown are those of
pull requests that the dataset already holds.

| Reason | What happened | What you can do |
| --- | --- | --- |
| `credential_in_response` | An answer contained your token | Revoke the token, set a new one, then use `--resume` |
| `invalid_record` | merge-carlo cannot read a record | A new attempt gets the same record. Report the kind and reason. |
| `unsupported_encoding`, `unsafe_url`, `pagination_cycle` | merge-carlo refused the answer | A new attempt is unlikely to help. Report the kind and reason. |
| `authentication` | GitHub rejected the token | Set a valid token, then use `--resume` |
| `permission` | GitHub denied access. The token may lack it, or an organization policy may block it. | Correct the [access](#access) to pull requests, then use `--resume` |
| `unavailable` | GitHub did not return the data. It may be gone, or the token may lack access. | Check the [access](#access) to pull requests, then use `--resume` |
| `page_limit`, `request_limit`, `record_limit`, `payload_limit` | Your limit was reached | Use `--resume` with a higher `--max-pages`, `--max-requests`, `--max-records` or `--max-payload-bytes` |
| `invalid_payload` | An answer had an unexpected form, or an earlier version rejected a record | Use `--resume` once. If the reason returns, further attempts are unlikely to help. |
| `wait_limit` | GitHub asked for a wait of more than an hour | Use `--resume` after that time |
| `retry_limit` | GitHub kept refusing because of a rate limit or a server error | Use `--resume` after at least a few minutes |
| `conflicting_records` | Two different versions of one record arrived, usually because it changed meanwhile | Use `--resume` |
| `invalid_response` | merge-carlo could not read an answer. Earlier versions also used this for an answer that broke off. | Use `--resume` |
| `network_error` | The connection kept failing, before or during an answer | Use `--resume` |
| `interrupted` | The first run stopped before it was saved | Use `--resume` |
| `rate_limit_stop` | Left out, because GitHub [kept refusing](#when-github-keeps-refusing) earlier requests | Wait, for example for an hour, then use `--resume` |

`not_stated` is used only in the optional [delivery history](#delivery-history).
`not_modified` and `invalid_validator` exist for callers of the
[transport](github-transport.md); `collect` does not cause them.

Each part keeps one reason: a token in an answer, or else the reason that is hardest to fix.
Another one can therefore appear after you have fixed the first, but a reason that a new
attempt fixes never hides one that needs more from you. The exception is `rate_limit_stop`, which
hides every reason but a token in an answer: such a part was not fully tried.

`calibrate` still works if only reviews or lifecycle events are missing. It does not use
the reviews of a pull request whose review list is incomplete, and does not fit a pull
request whose lifecycle events are. `prepare-validation` and the [live workflow
script](live-workflow.md) need complete collections. For an `invalid_record` in the reviews
or lifecycle events of one pull request, you can also collect an interval that leaves out
that pull request into a new directory. For the pull-request list this does not help,
because `collect` always reads the whole list.

### When GitHub keeps refusing

**`collect` stops early after a rate limit has ended three parts in a row**, each after all its retries.
It sends no further request, saves what it has, and says once how many parts it left out:

```text
Stopped early: GitHub kept refusing requests because of a rate limit. Parts left out: 197. Wait, for example for an hour, then repeat the collection with --resume. It collects everything again and replaces this dataset.
```

`inspect` prints the same line and saves it in `report.md`, with the two counts in `rate_limit_stop` of
`inspection.json`. The parts that GitHub did refuse keep `retry_limit`. A part counts as left out if any
of its requests was.

- Core data comes first. If only optional data was left out, the line says so, and the stop does not change
  the exit code. `calibrate` and `prepare-validation` then print the line too, because the calibrated
  deployment time can be missing for this reason.
- `--resume` does not fetch only the rest. It starts at the first page, and the new dataset replaces this
  one, even if GitHub refuses again and the new one holds less. Copy the dataset first if you need it.
- Any other answer in between, such as data or a missing permission, starts the count again. Server errors
  and lost connections neither count nor stop the run. The [transport](github-transport.md#when-github-keeps-refusing)
  lists every case.
- `--merge-queue` reads the queue settings and events through GraphQL, which has its own limits. If GitHub
  refuses only these, the parts that need them are left out and the other data still arrives.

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

Automated tests use synthetic GitHub answers only. Core data (pull requests, reviews and
lifecycle events) was also collected twice from the public repository `helm/helm`; the
[case study](research/merge-carlo-helm-findings.md) has the results.

**These parts were tested only with synthetic answers:** CI checks, merge queue history, delivery
history, the messages about missing access, and the handling of rate limits. Their rules follow
GitHub's documentation. The permissions for merge queue events and settings are [inferred from
their names](#access), because GitHub does not document them.
