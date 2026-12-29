---
id: T-157-reuse-serialization-adapters-when-saving-runs
title: Reuse serialization adapters when saving runs
status: todo
priority: low
spec_ref: specs/v0.2.0.md#mutation-discovery
dependencies: []
updated_at: "2026-12-28T19:42:01Z"
---

# T-157-reuse-serialization-adapters-when-saving-runs Reuse serialization adapters when saving runs

## Description

`_bundle` in `src/merge_carlo/artifacts.py` builds a new pydantic `TypeAdapter` for both sides of every saved row, one for each trace, and one for the experiment at every save. Building an adapter of a side or of the experiment costs far more than using it: about 9 to 24 ms each. The adapter of a trace is cheap. An experiment with many scenarios, assumption sets or replications pays for it in every `simulate` and `demo`, and so does every mutant that a test with a saved experiment covers.

T-155 made the tests smaller and left the product code alone. In its final measurement, reusing the adapters lowered the worst-case time of the mutation run by another 13%, from 159 to 137 hours of one worker. `docs/performance.md` already names the adapters as a candidate.

## Acceptance

- Saving an experiment builds the adapter of each saved type once per process, however many rows it has.
- Every file of a bundle stays byte-identical for the same input, apart from what already names the version or the environment.
- The profile section of `docs/performance.md` matches the code.

## Verification Notes

- Count the adapters that `write_experiment` builds for two and for ten replications, and for two saves in one process.
- The golden bundle test compares the bytes of a saved experiment.
- `simulate` must not hold rows or traces longer than before.

## Main code

`_bundle` in `src/merge_carlo/artifacts.py`. Three calls run for each row: the baseline, the result and the trace. The fourth, for `Experiment`, runs once per save.

## Implementation Notes

- Filed by T-155 on 2026-12-28. The 13% was measured with `functools.cache` around `TypeAdapter`, put in only for that measurement.
- The type of a trace is always `tuple`, so one adapter serves every trace. Check that this keeps its present output.
