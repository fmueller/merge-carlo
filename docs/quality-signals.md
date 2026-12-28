# Quality signals

`inspect` can describe quality signals beside the coverage of a dataset. Failed CI checks come from the
dataset. You list everything else in a file, because merge-carlo collects none of it:

```bash
merge-carlo inspect --dataset data/cohort/dataset.sqlite --out out/quality \
  --quality-signals configs/quality-signals.yaml
```

[Write that file](#write-the-file) first. `report.md` then has a section "Quality signals", and `inspection.json` has the same content in
`quality_signals`. Without the option, both files are as before. An invalid file, or one of another
repository, exits with code 2 and writes nothing.

**The report counts signals. It gives no defect rate and no ranking.** Do not read it as the quality of a
person, an agent or a group.

## The six evidence tiers

| Tier | What it is | What it is not |
| --- | --- | --- |
| `pre_merge_failure` | A CI check or test that failed before the merge | A defect. The cause can be the change, a flaky test or the infrastructure. |
| `static_analysis_finding` | A finding of a static-analysis tool | A defect. It is a hint of a risk. |
| `confirmed_defect` | Wrong behavior that somebody confirmed | An incident, even if a defect caused it |
| `production_incident` | An incident or regression in production | A confirmed defect, a failed deployment or a rollback |
| `revert` | A change that was reverted | A defect. Changes are also reverted for other reasons. |
| `remediation_change` | A change that repairs something | A new defect |

A signal counts only in its own tier, also if a remediation change names it. If you confirmed that an
incident came from a defect, list both. A requested change or a closed pull request is no signal at all.
Neither is a failed deployment or a rollback from the [delivery
history](cohort-collection.md#delivery-history).

The contract uses these terms:

| Term | Meaning |
| --- | --- |
| Introduced defect | A `confirmed_defect` whose `pull_request` names the change that introduced it |
| Detection | The time `at` which it was found, and `detected_by`: `test`, `review`, `static_analysis`, `monitoring`, `user_report`, `other` or `unknown` |
| Escape | An introduced defect that was detected at or after the merge. The report counts it as `after_merge` in `timing` and never as a rate. |
| Severity | `severity`, your own judgment: `critical`, `high`, `medium`, `low` or `unknown`, for defects and incidents only |
| Detection delay | The time from the merge to the detection, only for defects and incidents found at or after the merge |
| Remediation work | `active_work` of a `remediation_change`: seconds of active work, never the time that passed |

## Write the file

Copy [`examples/quality-signals.yaml`](../examples/quality-signals.yaml) to `configs/` and replace its
values, which are synthetic, and its `repository_id`.
`merge-carlo schema` exports its JSON Schema as `quality-signals.schema.json`.

`repository_id` is GitHub's numeric ID, shown as `dataset.repository_id` in `inspection.json`. It must match
the dataset, because the same pull-request number exists in every repository.

Leave out every tier that you did not look at. Each other tier needs:

| Key | Meaning |
| --- | --- |
| `window` | The time in which you looked for signals: `start` inclusive, `end` exclusive, both with an offset. Every signal must be inside. Do not set `end` in the future. If it is later than the collection of the dataset, the report says that later pull requests and merges are missing. |
| `completeness` | `complete` if you list every signal of this tier in the window that you know of, otherwise `partial` |
| `basis` | Where the signals come from: `observed`, `derived`, `proxy`, `assumed` or `synthetic` |
| `signals` | The list, which may be empty |
| `examined_pull_requests` | Only for static analysis: the numbers of all pull requests that were analyzed, also those without a finding |

Each signal has your own number `id`, unique in the file, and the time `at` which it was found. For a
revert or remediation change, that is when it was integrated. A remediation change can name the signal it
repairs in `remediates`. This copies neither the link nor the tier.

**Link a signal only if you know the pull request.** `pull_request` holds its `number` and the `basis` of the
link. It names the change that the signal is about:

- for a finding, the change that contains it;
- for a defect or an incident, the change that introduced or caused it;
- for a revert, the reverted change, not the revert;
- for a remediation change, the repaired change, not the repair.

Leave it out if you do not know. merge-carlo never guesses a link from text or times.

There is no key for names, titles, descriptions or tracker keys, and an unknown key is refused. Error
messages do not repeat what the file contains. The file can have at most one megabyte and 10,000 signals
per tier, and follows the [rules for all YAML files](configuration.md#how-a-file-is-checked).

## Read the report

- **A tier without evidence is `unavailable`, not zero.** This holds if you left it out, or declared it
  `partial` with no signal. An empty `complete` tier shows 0 signals, because you looked.
- **The denominator** is the number of pull requests that the tier covers:
  - for failed checks, those whose checks were read completely and include a success or failure before the
    merge;
  - for static analysis, those in `examined_pull_requests`. Without the list it is unknown;
  - for every other tier, those merged inside the window.
- **Signals without a known pull request stay visible.** The report counts those without a link and those that
  name a pull request outside the dataset, and lists up to 20 of the latter by your ID.
- **Recent merges had less time to show a problem.** The report gives the time from the merge to the end of
  the window. What was found later is missing.
- **Work origins are shown side by side, always in the same order.** `unknown` is a valid origin. Nothing
  shows that an origin caused a difference.

How AI was used is not recorded: neither tools and their versions nor the level of autonomy, iterations or
human intervention. `defect_escape_rate`, `security_risk_change` and `policy_safety` stay `null`.

## Failed checks from the dataset

This tier needs a dataset collected with [`--ci-checks`](cohort-collection.md#ci-checks). You cannot add checks
in the file, because nobody could tell which of them the dataset already holds.

| Conclusion | Counted as |
| --- | --- |
| `failure`, `timed_out`, `startup_failure`, and `error` of a commit status | Failure |
| `success` | No failure recorded |
| `cancelled`, `skipped`, `stale`, `action_required`, `neutral` | No verdict |
| None, because the check had not finished | Unknown. A `pending` commit status does not count if a later status of the same check followed before the merge. |

- A pull request without a success or failure is unknown, never passed.
- Each stored attempt counts, so a later success does not remove a failure. A success may follow failures that
  nobody recorded, because GitHub's list of checks [does not number
  attempts](cohort-collection.md#ci-checks).
- Only checks of the last known head commit count, not those of merge groups or trunk. Results after the
  merge are left out, because the same commit can also be on trunk. So are results without a time if the pull
  request was merged.
- The tier is never `complete`: earlier commits are not read, and GitHub deletes old checks.
