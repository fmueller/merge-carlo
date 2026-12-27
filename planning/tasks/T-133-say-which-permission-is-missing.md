---
id: T-133-say-which-permission-is-missing
title: Say which GitHub permission is missing
status: completed
priority: medium
spec_ref: specs/v0.2.0.md#ci-enrichment
dependencies:
    - T-123-read-attempt-numbers-of-repeated-workflow-runs
updated_at: "2026-12-27T17:30:04Z"
---

# T-133-say-which-permission-is-missing Say which GitHub permission is missing

## Description

On 2026-12-27 the maintainer decided that a missing GitHub permission must be visible in every command that it affects. Today only the core collections come with advice.

- If GitHub refuses the first request, for the repository itself, `collect` prints only "Cannot collect: source or access failure." This holds for 401, 403 and 404. The same text covers a failed connection and local file errors, and none of them mentions the token.
- Optional CI checks, merge queue and delivery history name a bare reason, such as `permission`. They give no advice and do not name the access they need, which differs from that of pull requests.
- GitHub also answers 404 for private data that a token may not see. The reason is then `unavailable`, and the messages for optional data do not mention access.
- A refused job list of a repeated merge-group run leaves no trace. `inspect` only measures fewer groups.
- If GitHub refuses the deployments, the message says that none belongs to a declared production environment, which points to the wrong fix.

## Acceptance

- For the repository request, `collect` tells apart a rejected token, denied access, and a repository that does not exist or is not visible to the token, and says what to do. This includes a run without a token. Rate limits and connection failures are not called missing permissions.
- Each optional part refused with `authentication`, `permission` or `unavailable` gets advice that names the access it needs, in the messages of `collect` and in the messages and report of `inspect`. One cause that affects several parts is not explained at length for each of them.
- `inspect` says for how many merge-group commits a job list could not be read, and why. The checks stay complete. Datasets collected before keep their content hashes. No name is stored.
- `calibrate`, `prepare-validation` and `scripts/run_live_workflow.py` name a missing permission if it is why they stop or why a pipeline value is unavailable. If one of them is not affected, the task records why.
- A refusal that GitHub does not explain is never described as certainly a missing permission.
- Exit codes stay. No message contains the token, a URL or GitHub's response text.
- `docs/cohort-collection.md` lists the access that each part needs, and the messages match it.

## Verification Notes

- Reproduced on `c43cc32` with synthetic answers: `collect` with all optional data, once with only the repository request refused and once with every later request refused, each with 401, 403 and 404.

## Main code

`_ADVICE`, `describe_ci`, `describe_queue` and `describe_delivery` in `src/merge_carlo/completeness.py`, `_job_attempts` and `SourceError` in `src/merge_carlo/cohort.py`, `collect` in `src/merge_carlo/cli.py`.

## Implementation Notes

- `collect_cohort` puts the cause into its `SourceError`, so `collect` and the live script print the same advice. A local file error has its own message.
- `describe_access` in `completeness.py` explains each cause once and names the parts and their access. `_ACCESS` holds the same permissions as the table in `docs/cohort-collection.md`. They come from GitHub's documentation, read on 2026-12-27. It names no permission for single GraphQL fields. Live GitHub was not called.
- `unavailable` also means that there is no data. The advice is therefore conditional, and is left out if another answer shows that the token has the access. A list of jobs that GitHub answers with 404 gets no advice for this reason: the list of runs needs the same permission and was read before.
- `job_list_reason` on the checks of a repeated run records why its list of jobs did not arrive. Other records lack the field, so older hashes stay. The status of the collection does not change, and schema 3 stays.
- The transport now retries every status from 500 on. Before, one such as 501 or 520 ended as `unavailable` and would have been taken for possibly missing access.
- `model.json` has six new reason codes for refused deployments and trunk checks. The document stays at version 1. A refusal is named only if the refused data could have given the value.
- `prepare-validation` requires complete core collections and calibrates a model, so both of its messages can name a refusal.
- `scripts/run_live_workflow.py` names a refusal of the repository and of the core collections. It never requests optional data, so no pipeline value can be missing there because of a refusal.
- `simulate`, `report`, `validate`, `demo` and `schema` neither contact GitHub nor read the dataset. If a scenario asks for calibrated durations that the model lacks, `simulate` prints the reason code of the model.
- 2026-12-27T17:30:04Z: verification pass
