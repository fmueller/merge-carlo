---
id: T-165-accept-local-times-with-schema-format-checks
title: Accept local times with schema format checks
status: completed
priority: low
spec_ref: specs/v0.2.0.md#scenarios-and-verification
dependencies: []
updated_at: "2026-12-29T21:37:22Z"
---

# T-165-accept-local-times-with-schema-format-checks Accept local times with schema format checks

## Description

The exported scenario schema marks local times as `format: date-time` or `format: time`. JSON Schema defines both by RFC 3339, which requires a UTC offset. `observation_start` and the duty and pipeline times must have none, and absences may leave it out. A tool that enforces `format` therefore refuses files that `simulate` accepts, among them all seven shipped scenario examples. Draft 2020-12 lets a validator ignore `format`, so tools that do so are not affected.

## Acceptance

- With `format` enforced, the exported schemas accept every shipped example and every other local time that the program accepts.
- Times that need an offset, in quality signals and in the `fit` of a curve, keep a format or another check in the schema.
- The program accepts and refuses the same files as before.

## Verification Notes

- Validate the shipped examples with `Draft202012Validator.FORMAT_CHECKER` of `jsonschema` and the package `rfc3339-validator`, which is not a dependency of the project. Without it, `jsonschema` skips `date-time` and `time` without a message.
- Load the files so that times stay text, as an editor does. `yaml.safe_load` turns an unquoted time, as in `examples/quality-signals.yaml`, into a date object, which every schema refuses because it is not text.

## Main code

`ExecutionConfig`, `AbsenceConfig` and `_local_time` in `src/merge_carlo/configuration.py`.

## Implementation Notes

- Found on 2026-12-29 while working on T-163. At commit `25baddb`, the check reports for example `'2026-09-07T00:00:00' is not a 'date-time'` and `'09:00:00' is not a 'time'`. `yaml-language-server`, which editors such as VS Code use for YAML, reports the same problem for `examples/verification-friction.yaml` in versions 1.18.0 and 1.20.0.
- About 37,000 texts, each quoted and unquoted, and the shorter ones also as `!!timestamp`, went through the loader before and after, with identical results. Absences and `observation_start` also accept a date alone, a space or `_` as separator, a comma fraction and no seconds. Without quotes, PyYAML also reads `2026-9-7 9:00:00`. A pattern for all of that would be long, so the schema checks only for a date at the start, and for no offset in `observation_start`.
- With `format` enforced, seven examples failed before and none does now. The new schema accepts all 1,564 distinct absence texts and 163 `observation_start` texts that the loader accepted. `yaml-language-server` 1.18.0, 1.19.2 and 1.20.0 report no schema problem in any example, in YAML 1.1 and 1.2 mode.
- One form that the program accepts does not fit the pattern: a date written as `!!binary`, if a tool ignores the tag and checks the base64 text. A tool that knows the tag gets bytes, which the old schema refused too.
- mutmut finds no tests for `_local_time`, which runs only during import. With each mutant active in a new process, the tests killed 19 of 21. The survivors are in lines that did not change: the default of a message and `re.ASCII`.
- 2026-12-29T21:37:22Z: verification pass
