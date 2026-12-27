---
id: T-130-readable-errors-for-odd-names-and-tags
title: Keep odd names and tags out of raw error output
status: todo
priority: low
spec_ref: specs/v0.2.0.md#review-workload-sensitivity
dependencies: []
updated_at: "2026-12-27T10:46:07Z"
---

# T-130-readable-errors-for-odd-names-and-tags Keep odd names and tags out of raw error output

## Description

Two kinds of invalid configuration still give output that is hard to use. The review of T-116 found both, and the code from before T-116 behaves the same.

- Some errors appear only after a file is loaded, when `simulate` combines it with the model. They print names from the file as they are, so a terminal control character in a name reaches the terminal. They also do not name the file. A name can have 1,000 characters, and a message can hold several names.
- A key or value written as `!!timestamp {=: 2020-01-01}` ends in a `TypeError` traceback, because PyYAML raises an error that the loader does not catch.

## Acceptance

- Errors and notices of `simulate` that quote a name from a scenario or assumption file show control characters escaped and shorten a very long name. That includes conflicting calendar definitions, duty times that a clock change skips or repeats, unknown runs in `comparisons`, and the notice about a bypass without eligible work.
- Such errors name the scenario or assumption file, or the task records why they cannot.
- A file with `!!timestamp {=: 2020-01-01}` is refused with a message that names the file, like other invalid YAML.
- Names in saved artifacts and accepted files stay as they are.

## Verification Notes

- Two scenarios that declare a calendar `"x\e[31m..."` with different windows print `conflicting calendar definition: ` and the raw escape character.
- `observation_start: !!timestamp {=: 2020-01-01}` ends in a `TypeError` in `load_scenario_config`.

## Main code

`_calendar_map` and `simulate` in `src/merge_carlo/experiment.py`, `Experiment.check_duty` in `src/merge_carlo/simulation/runner.py`, and `_load_config` in `src/merge_carlo/configuration.py`.

## Implementation Notes

- `_load_config` already escapes control characters in its own messages.
