---
id: T-163-export-the-limits-that-the-program-checks
title: Export the limits that the program checks
status: completed
priority: low
spec_ref: specs/v0.2.0.md#scenarios-and-verification
dependencies: []
updated_at: "2026-12-29T19:40:27Z"
---

# T-163-export-the-limits-that-the-program-checks Export the limits that the program checks

## Description

`docs/configuration.md` says that the schemas from `merge-carlo schema` hold the limits of single keys and lists, and lists the exceptions. Some limits are in neither, so an editor or a CI check that uses the schema passes a file that the program then refuses:

- `abandonment.elapsed_seconds` with `0` or a negative number. `simulate` exits 2 with "abandonment durations must be finite and positive".
- Reported by the tester and not reproduced yet: `1000000000.0` for a whole number, and a probability above 1 in a response curve.

## Acceptance

- The exported assumptions schema refuses an abandonment time of 0 or less, and the program refuses it as before with a message that names the key.
- Every other limit of a single key or list that the program checks is in the exported schema or in the list of exceptions in `docs/configuration.md`. The two reported cases are settled by a run.
- Every file that the program accepts today stays accepted by the program and by the schema.

## Verification Notes

- Compare schema and program on values at and beside each limit, for all three exported schemas.

## Main code

`AbandonmentConfig` and the other models in `src/merge_carlo/configuration.py`.

## Implementation Notes

- Found by round 3 of the synthetic end-to-end QA of v0.2.0 on 2026-12-29, at commit `bc2608d`. The outer loop reproduced the abandonment case. Same in `2f5ec19`.
- Both reported cases were settled by a run at `25baddb`. `replications: 1000000000.0` and `2.0` fit the schema and are refused, because JSON Schema counts them as whole numbers. The page lists this. A probability of 1.5 in a curve fitted the schema and was refused; now the schema refuses it too.
- 30,776 single substitutions in documents of all three contracts were compared before and after. The search also found a negative `trace_replications` index, `holdout_status` other than `pass` and the scenario name `baseline`, and the review found `friction: {}`. The schemas hold these now. What JSON Schema cannot say is in the list in `docs/configuration.md`.
- The probability limit is in `allOf`, because `yaml-language-server` 1.18.0 and 1.19.2 refused every valid curve when it stood beside `$ref`.
- No mutation run: no function changed its logic, and mutmut does not mutate field declarations. Dropping each limit by hand made the new test fail.
- T-165 is filed for local times that schemas with enforced `format` refuse.
- 2026-12-29T19:40:27Z: verification pass
