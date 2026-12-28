---
id: T-155-make-the-mutation-run-faster
title: Make the mutation run faster
status: todo
priority: low
spec_ref: specs/v0.2.0.md#mutation-discovery
dependencies: []
updated_at: "2026-12-28T13:24:36Z"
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
