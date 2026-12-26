---
id: T-117-finish-weekly-mutation-run
title: Get the weekly mutation run to finish
status: completed
priority: medium
spec_ref: specs/v0.2.0.md#mutation-discovery
dependencies: []
updated_at: "2026-12-26T12:00:27Z"
---

# T-117-finish-weekly-mutation-run Get the weekly mutation run to finish

## Description

After the v0.2.0 branch is merged, the weekly `Mutation tests` job will probably reach its 180-minute limit every week. T-103 estimates 7 to 10 hours for the 20,551 mutants at `957cedb`. A stopped job uploads no results and enforces no floor, so the full gate would no longer check anything. GitHub also stops every job on its own runners after 6 hours, so a longer limit alone is not a reliable remedy.

On 2026-12-26 the maintainer chose the first of these remedies:

1. Split the run into parallel jobs, about eight, and enforce the floor on their combined results. At the estimated load, eight equal jobs take about 1 to 2 hours each. Standard runners are free for public repositories.
2. Make the covering tests cheaper. Nine tests hold about half of the worst-case time. This helps every run, but it has to save about 60% to 70% of the time, and it must not weaken the tests.
3. Limit how far a test may be from a function to count as covering it (`max_stack_depth` in mutmut). This is a small change, but mutants that only distant tests kill would survive, so scores change.
4. Wait for the mutmut release of T-102, which may run only the tests that reach a changed line. Neither its date nor its effect is known.

## Acceptance

- The weekly gate runs as about eight parallel jobs, and one last job enforces the floor on their combined results.
- Every module and mutant of the full gate still runs each week, and the floor is enforced per module on complete results.
- A missing, stopped or failed part fails the gate, and a mutant that no part covers is noticed.
- The expected time of each job, on a slow hosted runner, leaves a margin below its limit. `docs/mutation-policy.md` states the estimate and whether a hosted run has confirmed it.

## Verification Notes

- "Weekly run limit (T-103)" in `docs/mutation-policy.md` has the measurements.
- Do not split by module alone. In the timed sample, `reporting` took about 35% of the time and `artifacts` about 22%, so both need to be divided by function.
- Each part repeats mutant generation, coverage and a clean run, about 400 s on a two-core orb.
- Hosted runs of the same mutants varied by a factor of two.

## Implementation Notes

- The tests with the most worst-case time are `test_documented_path_from_a_collected_dataset_to_a_report_runs_as_written`, `test_stream_memory_is_bounded_by_pair_not_replication_count`, `test_refuse_a_summary_that_could_exceed_its_limit_before_simulating`, `test_collected_dataset_reaches_strict_held_out_validation_and_report` and `test_added_arrivals_cross_with_reduced_effort`, with 7% to 9% each.
- 2026-12-26T02:38:07Z: Needs the maintainer to choose the remedy: split the run, faster tests, a stack depth limit, or a mutmut release.
- mutmut finds no covering test for the 17 mutants of `configuration._local_time`. Its only calls are in class bodies, so it runs while the module is imported and not during a test. That is the likely cause, not yet confirmed in mutmut. Such mutants stay unchecked however the run is split, so keep them apart from mutants that a missing part leaves out.
- 2026-12-26T09:38:30Z: The maintainer chose the split into parallel jobs on 2026-12-26.
- 2026-12-26T12:00:27Z: verification pass
- 2026-12-26T12:00:27Z: Split into ten parts by the last digit of the mutant number. The cause of the 17 unchecked _local_time mutants is confirmed: mutmut discards calls made before the first test, and records them as no tests.
