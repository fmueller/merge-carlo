---
id: T-123-read-attempt-numbers-of-repeated-workflow-runs
title: Read attempt numbers of repeated workflow runs
status: completed
priority: low
spec_ref: specs/v0.2.0.md#ci-enrichment
dependencies:
    - T-122-tell-ci-checks-apart
updated_at: "2026-12-27T14:51:35Z"
---

# T-123-read-attempt-numbers-of-repeated-workflow-runs Read attempt numbers of repeated workflow runs

## Description

`collect` stores the attempt of a check as unknown when its workflow run was repeated, because the list of check runs states no attempt. `inspect` then measures no time for that merge group. Groups with a flaky or failed check are repeated more often, so the measured times may lean towards groups that passed at once.

The codes of T-122 show which check runs belong to one check, but not whether GitHub still returned the first attempt. GitHub documents another source for its Actions jobs: [list jobs for a workflow run](https://docs.github.com/en/rest/actions/workflow-jobs#list-jobs-for-a-workflow-run) with `filter=all` returns `run_attempt` and `check_run_url` for every job. The review of T-122 on 2026-12-26 read this in the documentation only; it did not call the endpoint.

## Acceptance

- For a repeated workflow run of a merge group, a check stores the attempt that GitHub states for its job. A check without a matching job keeps an unknown attempt.
- Only repeated runs cost another request. A denied or failed request leaves the attempts unknown and the stored checks as they are.
- `inspect` measures a repeated merge group from its first attempts only if every check of the first attempt is stored and finished. Otherwise it stays unmeasured. The pause before a rerun is never counted.
- Job and step names from the response are not stored.
- The documentation says which checks have a known attempt. It no longer says that GitHub numbers no attempt.
- Datasets collected before open with unchanged content hashes.

## Verification Notes

- Use synthetic fixtures: a run where only the failed job was repeated, a missing first attempt, a denied request, and a check without a job.

## Main code

`_group_checks` in `src/merge_carlo/cohort.py`, `_group_seconds` in `src/merge_carlo/completeness.py`.

## Implementation Notes

- Trunk checks of T-082 can use the same source. Pull-request head checks would need a request for the workflow runs first.
- `_group_checks` is now `_run_checks`. `_job_attempts` reads the jobs of a repeated merge-group run, and `_first_attempt_whole` decides whether its first attempt can be measured.
- GitHub's documentation, read on 2026-12-27, does not say how it lists a job that was not repeated. Tests cover one entry with attempt 1, a second entry under the later attempt, and an entry only under the later attempt. The first two give the same time, the third none. Live GitHub was not called.
- `first_attempt_complete` on the checks of a repeated run tells `inspect` whether every check of the first attempt is stored. Other records lack the field, so older hashes stay. The tables do not change, so schema 3 stays.
- Trunk checks do not get attempts. No result uses them, and each repeated run would cost a request.
- A denied list of jobs changes neither the stored checks nor their completeness. Only a leaked token makes them `partial`, because the user must hear of it.
- Two gaps are documented in `docs/cohort-collection.md`: a first job of which GitHub returns neither job nor check, and three or more attempts with two jobs of one name.
- On 2026-12-27 the maintainer accepted both gaps. T-133 makes a denied list of jobs visible.
- 2026-12-27T14:51:35Z: verification pass
