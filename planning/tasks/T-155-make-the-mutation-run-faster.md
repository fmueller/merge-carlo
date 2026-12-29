---
id: T-155-make-the-mutation-run-faster
title: Make the mutation run faster
status: completed
priority: low
spec_ref: specs/v0.2.0.md#mutation-discovery
dependencies: []
updated_at: "2026-12-29T07:10:23Z"
---

# T-155-make-the-mutation-run-faster Make the mutation run faster

## Description

The slowest part of the weekly mutation run took 84 minutes on 2026-12-26 and 117 minutes on 2026-12-27. Its mutation step is stopped at 165 minutes, and the gate then fails as incomplete. The run grows with the code: 24,676 mutants on `7f7c309`, 28,035 on `a45d8da`, and more since then.

Two causes are visible in run 52176057030:

- Part 3 tested 2,948 mutants at 0.45 per second, and part 7 tested 2,706 at 1.15 per second. The numbers of mutants and survivors are similar, so different runner speeds are the likely cause. The repository cannot change that.
- A surviving mutant runs every test that covers it. Survivors took about 86% of the time in the sample of T-117, and nine tests held about half of the worst-case time.

On 2026-12-28 the maintainer asked to keep the mutation tests and to make them faster where that is worthwhile.

## Acceptance

- The tests with the most worst-case mutation time take clearly less time, and each still checks the behavior that it checked before.
- For the modules that the changed tests cover, no mutant that was killed before survives, except where the task file names it and says why.
- The task file states the worst-case mutation time before and after, measured in the same way on the same machine.
- Every module and mutant stays in the weekly gate, and the floor stays at 70%.
- The number of parts changes only if faster tests do not leave a clear margin. The choice considers that GitHub limits concurrent jobs, so more parts can delay the Build workflow.
- `docs/mutation-policy.md` states the new estimate and says whether a hosted run has confirmed it.

## Verification Notes

- mutmut records the time of each test and the tests that cover each function in `mutants/mutmut-stats.json`. Weight the time of a test by the number of mutants that it covers.
- The survivors of run 52176057030 are in its `mutation-results` artifact.
- Compare local times on one machine only, because hosted runners differ by more than a factor of two.

## Implementation Notes

- The task file of T-117 names the heaviest tests of 2026-12-26. Measure again, because the suite has grown since then.
- Filed by the outer loop on 2026-12-28.
- Worst-case time of all 28,484 mutants of `8b41b6a`, on one two-core orb with mutmut 3.10.0 and one worker: 233 hours before, 159 after. For the 2,848 survivors of run 52176057030 whose names still exist: 27.7 hours before, 18.7 after. Each value is the mean of two coverage runs.
- 120 mutants drawn at random, half of them hosted survivors, ran with the old and the new tests in alternating batches. The new tests need an estimated 72% of the old time for the whole gate, and no verdict changed. The whole suite without mutants takes 78 seconds instead of 99. `docs/mutation-policy.md` has the estimate for a hosted part. The run keeps its ten parts.
- The heavy tests got fewer replications, scenarios or assumption sets. No test was deleted. The two documented examples with assumption sets left the documented path test for `test_documented_assumption_sets_run_as_written`, because mutmut charged their simulations to the collection code.
- Mean seconds of the most expensive changed tests, before and after: stream memory 16.3 and 5.0 (under mutmut's instrumentation), added arrivals 4.6 and 2.3, summary limit 4.6 and 2.0, trace retention 3.8 and 1.0, documented path 3.5 and 1.9 plus 1.2 for the new test, declared comparisons 3.0 and 1.5, demo 2.8 and 1.6, held-out validation 2.7 and 1.8, deployment limit 2.4 and 1.1.
- 35 faults put into the product by hand, spread over the changed tests, all failed the old tests, and 34 fail the new ones. The other one keeps one small tuple per row in `run_experiment`. The old memory test caught it in one of four runs, because it is as small as the noise of the allocator. The new test still catches a leak of the proposals of each replication, the smallest one that it names.
- No mutant newly survives. The comparison covered the 25,482 mutants that a changed test reaches:
  - 23,464 ran without the changed tests, then with the new tests if they were not killed. The new tests leave 710 alive, and the old tests leave the same 710 alive.
  - 1,846 are survivors of run 52176057030 in unchanged functions that a changed test reaches which is newer than that run. The old versions of those tests kill none of them.
  - 172 are survivors of that run in unchanged functions. The changed tests that reach them were the same in that run, so they were not run again.
- 280 of the 710 were killed or timed out in run 52176057030. All are in functions that changed after it, so the same number can now name another mutant. mutmut itself confirmed 38 of them as survivors with the new tests.
- A module or session fixture with saved results would have saved more, but mutmut credits the functions that it calls only to the first test that uses it. Mutants would survive without a reason.
- T-157 covers a remaining cost in the product code, about 13% of the worst-case time.
- 2026-12-29T07:10:23Z: verification pass
