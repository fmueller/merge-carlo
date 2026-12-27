---
id: T-112-say-when-a-bypass-has-no-eligible-work
title: Say when a review bypass has no eligible work
status: completed
priority: low
spec_ref: specs/v0.2.0.md#review-policies
dependencies:
    - T-079-model-continuous-review-after-integration
updated_at: "2026-12-27T08:12:55Z"
---

# T-112-say-when-a-bypass-has-no-eligible-work Say when a review bypass has no eligible work

## Description

A scenario that sets `bypass` without `eligible_fraction` bypasses nothing. The engine then relies on each pull request's own label, and simulated arrivals have no labels. The run equals one without a bypass, and neither `simulate` nor `report` says so, so a reader can take "bypass changes nothing" as a result. This follows the bypass rule in `specs/v0.2.0.md`, "Review policies". It affects pull-request runs since v0.1.0 and batches since T-079.

## Acceptance

- A run whose bypass has no eligible work says so in the command output or the report, and names `eligible_fraction` as the missing setting.
- The message does not appear when `eligible_fraction` is set, including when a small fraction happens to select nothing in one replication, or when the workload carries its own labels.
- `docs/configuration.md` and `docs/limitations.md`, which already state the rule, describe the new message.
- Results, draws and saved values of existing scenarios do not change. The file stays valid: version 0.1.1 accepted it, and "When a file version changes" does not allow a stricter check here.

## Verification Notes

- Reproduced on `fc85ae8`, before T-079, with a pull-request run: a scenario with `bypass` and no `eligible_fraction` gave the same results as its baseline, and 0 of 28 merges were unreviewed.

## Main code

`src/merge_carlo/simulation/engine.py` (`ReviewBypass`), `configuration.py`, `reporting.py` and `docs/configuration.md`.

## Implementation Notes

- Both `simulate` and the report give the message. The report outlives the terminal and `report` can render it again. The
  output of `simulate` reaches people who read only `summary.json`, and it still works when `resolved-scenarios.json` is
  larger than 16 MiB, which the report does not read.
- Nothing new is saved. The report takes the bypass of a batch run from `summary.json` and that of a pull-request run from
  `resolved-scenarios.json`, so earlier results get the message too. The report now always reads that file, so a damaged
  one always stops it, with an error that names the file. A missing one does not.
- "The workload carries its own labels" cannot happen in a saved experiment: `TemplateArrival` has no label, and
  `generate_proposals` sets none. Only callers of `run_fifo` and `run_integration` label work, and neither prints or
  saves a report. If arrivals ever get labels, `_unset_eligibility` and `simulate` must take them into account.
- With an unset fraction, all 191 rows of `summary.json` equal those of the same scenario without a bypass, for pull
  requests with and without a merge queue. For batches, only `integration.bypassed_increments` differs: 0 instead of no value.
- The demo, all shipped examples and a file with every affected shape gave the same bytes before and after, except
  `report.md` and its hash in `manifest.json` for the affected file.
- A bundle written by the v0.1.1 code with an unset fraction and two assumption sets renders with the message, and
  without it when `resolved-scenarios.json` is missing.
- Mutation tests of the changed functions, one module at a time: `reporting` 31/44 (70.5%) and `experiment` 74/78 (94.9%),
  without a crash. In `reporting`, ten survivors change only the prose or its letter case, two how much of
  `resolved-scenarios.json` is read before its size check, and one the 16 MiB limit by one byte. `render_report` only passes
  the new paragraph on, so its other mutants did not run. mutmut skips the decorated `simulate` command in `cli.py`.
- 2026-12-27T08:12:55Z: verification pass
