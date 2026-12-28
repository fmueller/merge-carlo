---
id: T-152-accept-only-plain-numbers-for-trace-replications
title: Accept only plain numbers for trace replications
status: completed
priority: low
spec_ref: specs/v0.2.0.md#integration-gates
dependencies: []
updated_at: "2026-12-28T13:22:01Z"
---

# T-152-accept-only-plain-numbers-for-trace-replications Accept only plain numbers for trace replications

## Description

`trace_replications` in the `execution` section of a scenario file reads `[yes]` as replication 1, `[no]` as replication 0, and `["1"]` as replication 1. The exported schema rejects all three. A wrong value here only selects which replications save a trace; it changes no result. 0.1.1 does the same.

T-147 closed this fault for the other four numbers that had it, by adding `strict=True`. That does not work here: a strict whole number also refuses `1.0`, which 0.1.1 and the exported schema accept. "When a file version changes" in `docs/configuration.md` keeps such a file valid.

## Acceptance

- `yes`, `no`, `true`, `false` and quoted numbers in `trace_replications` are refused with exit code 2 and a message that names the field.
- `0`, `1` and `1.0` still work with the same results, and the exported schema does not change.
- `test_no_field_reads_yes_or_a_quoted_number_as_a_number` in `tests/unit/configuration_test.py` passes without its exception for this field.
- The changelog tells users what to write.

## Verification Notes

- Run `simulate` with each value above, before and after the change.

## Main code

`ExecutionConfig` in `src/merge_carlo/configuration.py`. The type check in `valid_execution` cannot catch these values, because it runs after they were converted.

## Implementation Notes

- Found while implementing T-147 on 2026-12-28, by comparing all 72 numeric places of the three exported schemas with the loader.
- 2026-12-28T13:22:01Z: verification pass
