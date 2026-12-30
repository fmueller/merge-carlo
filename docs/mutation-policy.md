# Mutation gate policy for v0.1.0

On 2026-09-19 the maintainer explicitly lowered the **v0.1.0 per-module
mutation efficacy floor to 70%**, from the previous 80% decision. This temporary
threshold accommodates the larger mutation population discovered by mutmut
3.8.0 after the dependency upgrade. It is a deliberate policy change, not an
improvement in measured test efficacy, and is not a standing policy for later
releases. On 2026-12-24 the maintainer kept the same floor and ten-mutant minimum for
v0.2.0.

`scripts/check-mutation-floor.sh` owns the default. Differential runs, the full
local gate, and the weekly CI gate use that same guard. Its existing `--floor`
option remains available for explicit comparisons; an overridden run must
report the threshold used and must not be presented as the default gate.

Everything else remains unchanged:

- Report raw per-module killed-or-timeout counts, total counts, percentages,
  and below-floor failures. The numerator retains the existing timeout
  convention. Do not remove equivalent survivors from the denominator or
  relabel them as killed.
- Evaluate modules independently; a strong module cannot mask a weak one.
- Fewer than ten mutants means insufficient evidence, not an efficacy verdict.
- Keep raw mutation outcomes and command failures visible in logs and artifacts.
  The weekly workflow still collects and uploads raw results before enforcing
  the floor. A lower threshold does not excuse tool failures or missing runs.
- Record genuinely equivalent mutants with reasons rather than silencing them.
  Do not write tests solely to distinguish default-preserving mutations.

The previously proposed manual-equivalence exception was not shipped and is
not part of this policy. No allowlist, adjusted score, or manual override is
introduced.

## Differential scope

`mise run test:mutate` evaluates only the exact modules selected by its diff.
The guard accepts repeated `--module <dotted-name>` arguments; without them,
the full gate still evaluates every discovered module independently. Unrelated
cached results cannot fail or inflate a differential verdict. Missing selected
results or selected `not checked` mutants fail, even below ten mutants. Since T-117
the full gate also fails on any `not checked` mutant.

Both runs also fail if the test process of a mutant crashed, was killed or was
interrupted. mutmut records these as `segfault`, `suspicious` or `check was interrupted
by user`. The tests gave no answer for such a mutant, so its module gets no verdict and
the guard exits with 2, as for `not checked`. A timeout still counts as killed.

Each differential run deletes `mutants/mutmut-stats.json` first (T-044):
against a saved cache mutmut 3.7.0 profiles only new tests, so an existing test
that reaches a newly added function would never run against its mutants and
they would be reported as false survivors. Other cached mutant state is kept.
Completed small samples still report insufficient evidence. Counts and survivor
denominators are unchanged; `uv run mutmut results --all true` retains all raw
outcomes, including unrelated modules.

## No network in tests (T-137)

A mutant can make the code ignore the transport that a test injects and use the real one.
`tests/conftest.py` therefore blocks the network in every test process, in a plain run and
in a mutation run.

What is guaranteed:

- Looking up a name, or creating any socket other than a Unix socket, through Python's
  `socket` module stops before anything is sent. This includes loopback addresses, so a test
  cannot start a local TCP server either. A Unix socket made from a file descriptor must
  name its family.
- The block is an audit hook that Python calls from C. A test or a mutant that replaces
  `socket.socket` or `httpx.HTTPTransport` cannot avoid it. It starts before the test modules
  are imported and lasts as long as the process, so it also covers imports, fixtures,
  threads, Hypothesis examples and forked processes such as the workers of mutmut.
- The test fails at once with `tests must not use the network`. The transport does not retry
  it. If the code catches the failure, the test still fails.
- `GITHUB_TOKEN` and `GH_TOKEN` are removed from the environment before the test modules are
  imported. The environment of a test and of the programs it starts holds only a token that
  the test sets itself.

What is not guaranteed:

- A new program that a test starts is not blocked. This includes another Python and the
  `spawn` and `forkserver` children of `multiprocessing`. The current tests start `git` with a
  local repository, file commands, Python scripts that do not use the GitHub transport, and
  the guard's own test suite, which loads the guard.
- A forked process is blocked, but its failure shows only if the test checks its result.
- A blocked call whose failure was caught can be reported for another test: for the first
  test that runs if it happened during an import, and for a later test or none if it came from
  a thread that outlived its test.
- Native code that opens a connection without Python's `socket` module, and code in a
  subinterpreter, are not blocked.
- Plugins that pytest loads before `tests/conftest.py` can use the network and see a token
  until then. A socket that they opened stays usable.

## Weekly run in ten parts (T-117)

One hosted runner is not expected to finish the full gate within the 180-minute job
limit, so the weekly workflow shares it between ten parallel jobs. Every module and mutant stays in the
gate, with the same floor and ten-mutant minimum.

Part N runs `mutmut run "*__mutmut_*N"`, which selects the mutants whose number ends in
N. Every number has exactly one last digit, so the parts cover any future module or
function without a list to maintain. Each part generates all mutants itself, and mutmut
lists those of the other parts as `not checked`.

The last job, `Mutation Gate`, always runs. `scripts/combine-mutation-parts.sh` builds one
result list and fails if:

- a part is missing, failed, was stopped, or has no results;
- a mutant has no result, or has one from more than one part;
- a mutant is not listed exactly once by every part.

`scripts/check-mutation-floor.sh` then scores the modules. It exits with 1 if a module is
below the floor. Incomplete results exit with 2, even if a module is also weak, so an
incomplete run does not look like a weak score. The summary shows the scores that exist even then, and names the
problems first. In an incomplete run, a score counts every missing mutant as not killed.
The raw results of each part stay available as `mutation-part-N` artifacts, and the
combined list as `mutation-results`.

A mutant without a covering test is different from a missing one. mutmut runs nothing for
it and records `no tests`. It counts as not killed. This applies to all mutants of
`configuration._local_time`: the function is called only while its module is imported, and
mutmut discards calls made before the first test starts.

### Expected time

**All four hosted runs in ten parts finished within the limits.** The mutation step of a part
may take 165 minutes. Four runs do not show how much the times vary.

| | Run [51944803999](https://github.com/fmueller/merge-carlo/actions/runs/51944803999) | Run [51996691607](https://github.com/fmueller/merge-carlo/actions/runs/51996691607) | Run [52176057030](https://github.com/fmueller/merge-carlo/actions/runs/52176057030) | Run [52483205674](https://github.com/fmueller/merge-carlo/actions/runs/52483205674) |
| --- | ---: | ---: | ---: | ---: |
| Date | 2026-12-26 | 2026-12-26 | 2026-12-27 | 2026-12-29 |
| Commit | `226942d` | `a552f03` | `4332b6d` | `4adc8d0` |
| Shortest and longest part | 38 and 83 min | 40 and 84 min | 43 and 117 min | 39 and 64 min |
| Average part | 58 min | 56 min | 69 min | 49 min |
| All parts | 9.6 h | 9.4 h | 11.6 h | 8.2 h |
| Mutants | 21,933 | 24,676 | 28,035 | 28,481 |
| Killed | 19,271 | 21,849 | 25,073 | 25,539 |
| Timeout | 29 | 30 | 29 | 28 |
| Survived | 2,616 | 2,780 | 2,916 | 2,897 |
| No tests | 17 | 17 | 17 | 17 |

Version 0.2.0 was later rebased onto `main`. This page names the rebased commits, so the run
pages show other hashes. The rebased commits also hold dependency updates that these
measurements did not have.

No mutant crashed or was left out, and every module is above the 70% floor. The lowest are
`reporting` with 77.6% in the first two runs and 78.3% in the last two, and `simulation.domain`
with 79.1% in all four.

The tests became cheaper before the last run; see [Cheaper tests](#cheaper-tests-t-155). The rest
of this section is the estimate made before the first run. It chose the number of parts.
The code at `788e3e5` (2026-12-26) has the same 21,933 mutants, and a part runs 2,009 to
2,392 of them.

| | Expected time of a part |
| --- | --- |
| Average part, at the speed of the two hosted runs with mutmut 3.10.0 | 62 to 83 min |
| Heaviest part, at the speed of the slowest hosted run | about 110 min |
| The same, at the upper end of the sampling error | about 145 min |
| Limit of the mutation step | 165 min |
| Limit of the job | 180 min |

The step stops before the job does, so a slow part still uploads its results.

The estimate scales the hosted runs listed under
[Weekly run limit](#weekly-run-limit-t-103) by work measured on a two-core orb: 22.4 hours
of one worker, up from 18 at `784701c` and 2.0 at `00f69dc`. The 22.4 hours come from 159
mutants, drawn at random by expected cost (95% bootstrap interval 15.2 to 30.0 hours). About
7 minutes per part, as measured on the orb, are added for generating mutants, coverage and
the clean run. Eight parts with the same imbalance would reach about 177 minutes at the upper
end, which is why there are ten.

The sample contained no timeouts, so the table leaves them out. The hosted runs of
2026-12-14 and 2026-12-21 had 14 each, about 1.2 hours of one orb worker in total. The three
slowest, in `engine.run_fifo`, take about 21 minutes each at the test times of the orb. The
limit follows the test times that a hosted runner measures, so it can be longer there. mutmut
starts such mutants near the end of a part, so a part can take that much longer. The heaviest
part on the slowest runner should still finish within the step limit, but the upper end of the
sampling error leaves no margin for a timeout.

### Cheaper tests (T-155)

**A part was expected to take about 52 minutes on average and 87 minutes on the slowest runner seen so
far. Run 52483205674 took 49 and 64 minutes.** It also contains T-157, which saves results faster, and
one run does not show how much of the gain is the speed of its runners. On 2026-12-28 the slowest
tests got smaller inputs. No module or mutant was left out, and the floor and the limits are unchanged.

All values were measured on one two-core orb, one mutant at a time. They use the 28,484 mutants that
mutmut 3.10.0 makes of `8d3439f`, with its tests and with the changed ones:

| | Before | After |
| --- | ---: | ---: |
| Worst case: every mutant runs all its covering tests | 233 h | 159 h |
| The same for the 2,848 survivors of run 52176057030 whose names still exist | 27.7 h | 18.7 h |
| 60 of these survivors, drawn at random | 1,708 s | 1,184 s |
| 60 killed mutants, drawn at random | 59 s | 48 s |
| Whole gate, scaled up from these 120 mutants | 30 h | 21 h |
| Whole test suite without mutants | 99 s | 78 s |

The first two rows are averages of two mutmut coverage runs each, taken in turn. In them, the tests
that did not change took the same time before and after. mutmut does not record the time of
fixtures, so both rows are somewhat too low.

The 120 mutants ran in six batches, each with the old and the new tests in turn. They put the new
time at 72% of the old one (95% bootstrap interval 70% to 75%, for the choice of mutants only). A
script ran their covering tests in the order of mutmut, without the start of mutmut for each mutant.
That start costs the same before and after, so a part can take one to four minutes longer than stated. In
run 52176057030, a part spent 4 to 8 minutes on preparation and the rest on mutants. With 72% of the
second share, its average part of 69 minutes becomes 52, and its longest of 117 becomes 87. This
assumes that hosted runners gain as much as the orb.

The run keeps its ten parts. The slowest one stays far below the limit of 165 minutes, and more parts
would hold up other workflows, because GitHub limits how many jobs run at once.

What to know when writing a test:

- A surviving mutant runs every test that covers its function. A test that saves an experiment covers
  thousands of mutants, so keep its replications, scenarios and comparisons as few as the check allows.
- mutmut credits the functions that a shared fixture calls only to the first test that uses it. A
  module or session fixture that holds results of the product code would therefore let mutants survive.

### Balance

Survivors take about 86% of the time, so the parts are only even if the survivors are.
Three measurements support the split by last digit:

- If every mutant ran all its covering tests, the heaviest part would take 9% more than the
  average and the lightest 8% less. Numbers start at 1 in each function, so the digit 1 is
  the most frequent.
- With one mutant in ten surviving at random, the heaviest part takes 14% more than the
  average in the median of 500 simulated runs, and 23% more at the 95th percentile. An exact
  round robin gives 10% and 16%, but it needs a list of names.
- The hosted run of 2026-12-21 had 1,531 survivors, and 133 to 176 of them per last digit.

### Memory

With one worker, a single process reached 2.4 GB while generating mutants, and `mutmut run`
starts one worker per core. Generation with two workers has run out of memory on orbs with
4 GB. Four processes of that size would need less than 10 GB, and a hosted runner for a public
repository has 16 GB.

On a small machine, use one worker instead of `mise run test:mutate:gate`:

```bash
uv run mutmut run --max-children 1 &&
  uv run mutmut results --all true > mutants/results.txt &&
  bash scripts/check-mutation-floor.sh < mutants/results.txt
```

If a local run was killed, delete `mutants/` before the next one. mutmut reads a half-written
result file as empty and then leaves out that module without a message. The weekly parts
always start without old results.

## Historical T-005 verification and current follow-up

T-005 reported 34/39 = 87.2%. Those same raw counts fail at 90% and pass at 80%,
with all five survivors still counted. T-035 verifies that decision using a
synthetic shell fixture, not by importing or rerunning T-005's isolated code.
T-005 subsequently reran its actual differential verification at 34/39 (87.2%)
under the then-default 80% floor and is completed. The old failed run remains
historical evidence, not a retroactive pass.

T-035 removes T-005's numerical-floor blocker, and T-034 resolves the separate
differential accounting problem described above; T-005's completed verification
records both changes and the actual rerun.
T-030 (release mutation validation) records its historical evidence under
"Release mutation gate (T-030)" below. T-033 then executed the mutants of the
dataclass methods; see "Dataclass methods and full gate (T-033)".

## Discovery limitations

A per-module score describes only the functions mutmut mutates. Code it skips is
not mutation-covered, whatever that module's percentage, and the floor report
says so below its scores. Skipped functions never enter the denominator, so
nothing is excluded after the fact, and production code is not restructured to
suit the tool.

The lock uses mutmut 3.10.0, bounded below 4 in `pyproject.toml`. It mutates
methods of decorated classes, including `slots=True` dataclasses. The recorded
v0.1.0 baseline used mutmut 3.7.0, which skipped every decorated class body.
Scores from the two versions describe different code and must not be compared as
if they covered the same functions.

mutmut 3.10.0 still skips:

- Decorated functions and methods, except a lone `@staticmethod` or
  `@classmethod` (boxed/mutmut#387). Upstream has merged a fix but not released
  it; T-102 tracks the upgrade. This leaves out:
  - every `@property` in the simulation modules:
    `UTCInterval.seconds`, `RunBounds.warmup_seconds`,
    `PullRequest.last_transition_at`, `PullRequest.terminal`,
    `PullRequest.censored`, `PullRequest.verification_valid`,
    `PullRequest.approval_valid`, `ReplicationSummary.comparison_incomplete`,
    `ReplicationSummary.policy_ranking_enabled`,
    `ProposalSchedule.cohort_mix`, `ServiceDistribution.reference_seconds`,
    `ExperimentRun.summaries`, and `ExperimentRun.comparison_incomplete`;
  - other `@property` methods, such as `Comparison.sides` and
    `ProjectedStore.schema_version`;
  - Pydantic `@model_validator` and `@field_validator` methods, including the
    artifact validators `Probability.check_probability`,
    `Summary.check_summaries` (T-040), `ReplicationCount.check_total` and
    `Summary.check_replication_counts` (T-037) in `merge_carlo.reporting`, and
    the validators in `configuration`, `calibration`, `inspection`, `store`, and
    `validation`;
  - the Typer `@app.callback` and every `@app.command` body in
    `merge_carlo.cli` (T-041);
  - the `_private_diagnostics` context manager in `merge_carlo.github`.
- Arguments of `len` and `isinstance` calls, and parameter defaults that are not
  a plain name, number, or string.
- Module- and class-level code. The lifecycle table `PullRequest._TRANSITIONS`,
  resource limits, and dataclass field defaults produce no mutants. Behavioral
  tests cover the table: `tests/unit/simulation/domain_test.py` checks every
  allowed and every rejected state and event pair.

The scoped alternative for T-040 and T-041 is behavioral testing, not a
mutation score:

- `tests/unit/reporting_test.py` rejects invalid probability counts and bounds,
  zero-trial probabilities with defined values or bounds, denominator
  mismatches, nonfinite or unordered quantiles, inconsistent replication totals,
  and inconsistent null values or reasons.
- `tests/unit/cli_test.py` and `tests/integration/demo_test.py` cover option
  forwarding, exit codes `2`, `3`, and `4`, a demo that uses no credentials,
  HTTP client, or socket, SYNTHETIC output labeling, and preservation of
  existing output.

Scoped run on 2026-09-11, before the two added reporting tests:
`uv run mutmut run "merge_carlo.reporting.*" "merge_carlo.cli.*"` took 12.8 s
of wall time, and the guard reported both modules above the 80% floor.

| Module | Killed/total | Verdict | Mutated functions |
| --- | --- | --- | --- |
| `merge_carlo.reporting` | 231/243 (95.1%) | ok | `markdown`, `_number`, `_probability`, `_range`, `render_report`, `wilson` |
| `merge_carlo.cli` | 74/90 (82.2%) | ok | `_emit`, `_print_version`, `JsonTyperGroup.main` |

Neither score covers the validators or command bodies listed above.

## Dataclass methods and full gate (T-033)

T-033 ran the mutants of the dataclass methods on 2026-12-24 with mutmut 3.10.0.
They execute inside frozen `slots=True` dataclasses. Every module clears the 70%
floor.

### Mutants found and executed

| Module | 3.7.0 mutants | 3.10.0 mutants | Dataclass methods now mutated |
| --- | --- | --- | --- |
| `simulation.calendars` | 61 | 293 | `DutyCalendar.materialize` 135, `LocalAbsence.materialize` 24, four `__post_init__` 73 |
| `simulation.domain` | 0 | 367 | `PullRequest.transition` 151, `__post_init__` 108, seven helpers 108 |

The same applies to the configuration dataclasses in `arrivals`, `engine`,
`metrics`, and `runner`. The 3.7.0 counts come from the v0.1.0 source.

### Per-module result

Counts are killed-or-timeout over all mutants. All 12,855 mutants ran.

| Module | Killed/total |
| --- | --- |
| `merge_carlo.artifacts` | 842/1078 (78.1%) |
| `merge_carlo.attribution` | 166/188 (88.3%) |
| `merge_carlo.benchmark` | 208/243 (85.6%) |
| `merge_carlo.calibration` | 699/780 (89.6%) |
| `merge_carlo.cli` | 80/98 (81.6%) |
| `merge_carlo.cohort` | 299/336 (89.0%) |
| `merge_carlo.configuration` | 125/163 (76.7%) |
| `merge_carlo.demo` | 221/225 (98.2%) |
| `merge_carlo.experiment` | 747/822 (90.9%) |
| `merge_carlo.features` | 1110/1241 (89.4%) |
| `merge_carlo.github` | 462/551 (83.8%) |
| `merge_carlo.holdout` | 921/1013 (90.9%) |
| `merge_carlo.inspection` | 707/850 (83.2%) |
| `merge_carlo.reporting` | 502/598 (83.9%) |
| `merge_carlo.simulation.arrivals` | 180/190 (94.7%) |
| `merge_carlo.simulation.bypass` | 59/61 (96.7%) |
| `merge_carlo.simulation.calendars` | 274/293 (93.5%) |
| `merge_carlo.simulation.capacity` | 41/44 (93.2%) |
| `merge_carlo.simulation.domain` | 289/367 (78.7%) |
| `merge_carlo.simulation.engine` | 703/735 (95.6%) |
| `merge_carlo.simulation.metrics` | 305/321 (95.0%) |
| `merge_carlo.simulation.randomness` | 34/39 (87.2%) |
| `merge_carlo.simulation.runner` | 457/515 (88.7%) |
| `merge_carlo.store` | 374/449 (83.3%) |
| `merge_carlo.validation` | 1364/1655 (82.4%) |

The full gate ran first and passed. Three rows include later reruns. `domain` and
`runner` scored 286/367 and 446/515 in the full gate and were rerun with
`mise run test:mutate` after further tests were added. For `store`, the full
gate counted `ProjectedStore.export` 87 and 88 as timeouts because the machine was
suspended while they ran. Both survive when rerun, so the table counts them as
survivors.

Before T-033 added tests, a differential run scored `calendars` 263/293 (89.8%)
and `domain` 272/367 (74.1%). The weekly run of 2026-12-21 scored `runner` 327/446
(73.3%) on an older source.

### Behavior the survivors exposed

The new tests in `tests/unit/simulation/` cover these gaps:

- A bypassed pull request that gets a new revision loses the bypass, and saved
  traces do not keep the old verified or approved revision.
- A review needs both a current verification and a queue entry.
- An overnight window ends on the next day, and a window outside the span does not
  hide a later one.
- A span that touches a nonexistent or ambiguous local boundary under only one of
  its two readings is still rejected.
- Active effort follows the declared distribution, accepts a single sample, and
  rejects unusable parameters.
- An experiment accepts root seed zero, rejects a boolean fixed horizon, and
  enforces its limits on templates, calendars per scenario, run length, and
  estimated work.
- Interval times are normalized to UTC, whatever the host timezone.

### Remaining survivors in calendars, domain, and runner

All of them stay in the denominator. These cannot be told apart by any state the
code can reach:

| Mutants | Change | Why it is equivalent |
| --- | --- | --- |
| `DutyCalendar.materialize` 25, 48 | `astimezone(UTC)` becomes `astimezone(None)` | Only the instants are compared. The one exception is a time within the host's UTC offset of the year 1 or 9999 limit, where the mutant can overflow. |
| `DutyCalendar.materialize` 40 | `window.end < window.start` becomes `<=` | `WeeklyWindow` rejects equal times. |
| `DutyCalendar.materialize` 75 | `start < end` becomes `<=` | Windows that do not overlap the span are skipped earlier, so equality cannot occur. |
| `DutyCalendar.materialize` 118, 119 | an absence that only touches an interval is processed | Subtracting it returns the same interval. |
| `PullRequest.transition` 16, 18, 19, 20 | the merge guard uses `or`, or its message changes | The constructor already rejects every state that would reach the guard. |
| `PullRequest.transition` 70 | a revision does not clear `queue_entered_at` | It is already empty outside the review queue. |
| `PullRequest.transition` 128 | requested changes do not clear `approved_revision` | It is already empty during a review reached through transitions. |
| `PullRequest.transition` 151 | the final `AssertionError` loses its message | Every lifecycle event is handled before it. |
| `ServiceDistribution.__post_init__` 48 | `valid = None` | It is only read through `not`. |
| `ServiceDistribution.sample` 14, 15 | a constant takes the empirical branch | Choosing from one value returns that value. |
| `ExperimentRun.__init__` 2 | `_exhausted = None` | It is only read through `not`. |

The rest are not listed as equivalent. Most change only the text of an error
message, which the tests match by a stable fragment or not at all. The others shift
a validation boundary in `Experiment` or `ServiceDistribution`, usually by one, or
change the workload estimate. No test is added to pin them.

### Runtime

| Run | Workers | Time |
| --- | --- | --- |
| Full gate, two-core orb | 2 (default) | 6,606 s active |
| Differential, `calendars` and `domain`, same orb | 2 (default) | 1,502 s |
| Differential, `domain` and `runner`, same orb | 2 (default) | 1,267 s |
| Hosted weekly runs of `main`, 2026-11-30 to 2026-12-21 | mutmut default | 2,095 s to 4,420 s |

The orb was suspended once during the full gate. Its wall time was 11,075 s, and the
table subtracts the 4,469 s of suspension. The runs shared the machine with some
other checks, so the times are upper bounds. The first differential run was
affected most.

### Weekly run limit (T-103)

This section records the measurements of a single weekly job, before
[ten parallel parts](#weekly-run-in-ten-parts-t-117) replaced it.

The job stopped after 180 minutes, up from 90, as the maintainer decided on
2026-12-24. The v0.2.0 code was not expected to finish within that limit: the
estimate for a hosted run was about 7 to 10 hours. No hosted run of the merged code
confirmed it. A run stopped by the limit would have uploaded no results and enforced
no floor.

The estimate starts from the "Run mutation tests" step of the last 13 complete hosted
runs of `main`, which had 10,417 or 10,427 mutants:

| mutmut | Hosted runs | Step duration | Estimate for `784701c` |
| --- | --- | --- | --- |
| 3.8.0 | 6, 2026-10-05 to 2026-11-02 | 2,998 s to 4,433 s | 7.2 h to 10.6 h |
| 3.8.1 | 5, 2026-11-09 to 2026-12-07 | 2,095 s to 4,420 s | 5.0 h to 10.6 h |
| 3.10.0, the locked version | 2, 2026-12-14 and 2026-12-21 | 2,969 s and 4,060 s | 7.1 h and 9.7 h |

Durations vary by a factor of two for the same mutants, so the version alone does not
explain them.

The estimate multiplies each duration by 8.6. That factor compares `784701c`
(2026-12-26) with `00f69dc`, the commit of the last hosted run. Both were measured on
the same two-core orb with mutmut 3.10.0:

| | `00f69dc` | `784701c` |
| --- | --- | --- |
| Mutants | 10,427 | 20,551 |
| Generating mutants, collecting coverage and a partial clean run | 119 s | 397 s |
| Mutants timed, drawn at random by expected cost | 268 | 426 |
| Mean time per mutant | 0.58 s | 2.9 s |
| Time of the whole gate on one worker | 2.0 h | 18 h |

The number of mutants doubled and each takes about five times as long, because more
and slower tests cover it. A surviving mutant runs every test that reaches it. In the
sample, survivors are about 10% of the mutants and 80% of the time.

- Sampling error puts the factor between 6.2 and 11.9 (95% bootstrap interval). With the
  two 3.10.0 runs that is 5.2 to 13.4 hours, and 3.6 hours with the fastest run of all.
- Mutants known to time out were not timed. They are counted at mutmut's limit, 15
  times their covering tests plus 15 s. Timeouts in code added since `00f69dc` are
  unknown, and each would add up to about 20 minutes of one worker.
- The factor assumes four hosted workers and the same slowdown for both commits.

## Release mutation gate (T-030)

The release gate is the full `mise run test:mutate:gate`: every discovered module,
the current default 70% floor, and no module or survivor excluded. The engine
(`merge_carlo.simulation.engine`), scenario runner
(`merge_carlo.simulation.runner`), and metric (`merge_carlo.simulation.metrics`)
modules are the logic-heavy modules this gate must hold on; their scores cover
only discovered functions. This historical run used mutmut 3.7.0, which also
skipped dataclass methods.

### Per-module result

`mise run test:mutate:gate` passed on 2026-09-11 with the tests below, starting
from an empty `mutants/` cache (382 s wall time, 32 workers). Every module
cleared the then-configured 80% floor; counts are raw killed-or-timeout over all
discovered mutants.

| Module | Killed/total | Verdict |
| --- | --- | --- |
| `merge_carlo.artifacts` | 494/579 (85.3%) | ok |
| `merge_carlo.attribution` | 166/188 (88.3%) | ok |
| `merge_carlo.benchmark` | 206/241 (85.5%) | ok |
| `merge_carlo.calibration` | 612/684 (89.5%) | ok |
| `merge_carlo.cli` | 74/90 (82.2%) | ok |
| `merge_carlo.cohort` | 279/323 (86.4%) | ok |
| `merge_carlo.configuration` | 98/120 (81.7%) | ok |
| `merge_carlo.demo` | 221/225 (98.2%) | ok |
| `merge_carlo.features` | 637/781 (81.6%) | ok |
| `merge_carlo.github` | 450/537 (83.8%) | ok |
| `merge_carlo.inspection` | 672/818 (82.2%) | ok |
| `merge_carlo.reporting` | 231/243 (95.1%) | ok |
| `merge_carlo.simulation.arrivals` | 134/142 (94.4%) | ok |
| `merge_carlo.simulation.bypass` | 53/55 (96.4%) | ok |
| `merge_carlo.simulation.calendars` | 59/61 (96.7%) | ok |
| `merge_carlo.simulation.capacity` | 37/40 (92.5%) | ok |
| `merge_carlo.simulation.engine` | 601/613 (98.0%) | ok |
| `merge_carlo.simulation.metrics` | 278/285 (97.5%) | ok |
| `merge_carlo.simulation.randomness` | 34/39 (87.2%) | ok |
| `merge_carlo.simulation.runner` | 172/176 (97.7%) | ok |
| `merge_carlo.store` | 364/440 (82.7%) | ok |
| `merge_carlo.validation` | 981/1192 (82.3%) | ok |

Before the tests below, the engine scored 598/613 (97.6%) and the metrics module
277/285 (97.2%). The GitHub `Mutation tests` workflow also passed; see "CI run"
below.

### Surviving mutants in the engine, runner, and metric modules

The first full run left 27 survivors in these three modules. Four exposed
unpinned model behavior and are now killed by behavioral tests:

- `metrics` `Measurement.finish` mutant 44 excluded a first review completed
  exactly at the measurement start from first-review latency. The window is
  half-open and includes its start:
  `test_first_review_completed_exactly_at_window_start_is_measured`.
- `engine` `run_fifo` mutant 235 counted a draw equal to the requested-change
  probability as a measured requested change while the lifecycle approved it:
  `test_probability_threshold_is_exclusive_and_random_defaults_are_zero` now
  asserts the measured count agrees with the lifecycle.
- `engine` `run_fifo` mutants 278 and 291 made the bypass eligibility and audit
  thresholds inclusive, so a fraction of zero could still bypass or audit:
  `test_bypass_fraction_thresholds_are_exclusive`.

The remaining survivors stay in the denominator. Equivalent mutants cannot be
distinguished through any reachable engine state:

| Module | Mutants | Change | Why no test can distinguish it |
| --- | --- | --- | --- |
| `metrics` | `Measurement.completed_review` 7; `Measurement.finish` 5, 20, 28, 45 | `< window.end` becomes `<=` | The measurement end must equal the horizon, and the horizon step only censors: no review completes, no proposal is admitted, and nothing merges or is abandoned at the horizon. |
| `metrics` | `Measurement.finish` 11 | `terminal_at is None or censored` becomes `and` | The horizon step gives every nonterminal proposal a terminal time and truncated runs produce no metrics, so no proposal reaches `finish` without one. |
| `metrics` | `Measurement.finish` 159 | `share(False)` becomes `share(None)` | Both are falsy and take the merged-share branch. |
| `engine` | `run_fifo` 99 | a duty interval ending at the run start is kept | It is clipped to a zero-length interval that adds no duty, dispatch, or eligibility. |
| `engine` | `run_fifo` 106, 139, 334 | arrivals, scheduled loop events, and deadlines at the horizon are queued | The horizon step only censors, so queued work at the horizon is never processed. |
| `engine` | `run_fifo` 152 | the first step starts from `previous = 1` | The first step is at time zero with no assignment, and its measured duration clips to zero. |
| `runner` | `ExperimentRun.__init__` 2 | `_exhausted = None` | It is only read through `not`, where `None` and `False` agree. |

The other survivors change only an error message: `engine` `run_fifo` 10, 21,
29, 37, 43, 47, and 69 wrap the text in `XX`, and `runner` `_unique` 5, 6, and 7
drop, wrap, or upper-case it. They are not equivalent, but the tests assert the
error type and a stable message fragment rather than exact text, so no test is
added only to pin the wording.

Three `engine` `run_fifo` mutants (145, 210, and 451) time out because they stop
the scheduler from making progress. Under the existing timeout convention they
count as killed.

### Runtime

Measured on 2026-09-11 with mutmut 3.7.0 on an AMD Ryzen 9 5950X (16 cores, 32
threads), starting each run from an empty `mutants/` cache. Every run generated
7,872 mutants across 25 files.

| Run | Workers | Wall time |
| --- | --- | --- |
| Full gate, `uv run mutmut run` | 32 (default) | 383 s |
| Full gate, `uv run mutmut run --max-children 4` | 4 | 894 s |
| Differential, `scripts/mutate-diff.sh` after an `engine.py`-only change | 32 (default) | 224 s |
| Full gate, GitHub-hosted `ubuntu-latest` (run 34601538915) | mutmut default | 1,316 s |

The four-worker run matches the vCPU count of a GitHub-hosted `ubuntu-latest`
runner. It overlapped briefly with a smaller scoped run, so it slightly
overstates the time. Its 894 s is about a sixth of the workflow's 90-minute
timeout, so the timeout and the scheduled command are unchanged. The hosted
run's mutation step took 1,316 s (21 min 56 s), about a quarter of the timeout.
The differential run selected only `merge_carlo.simulation.engine`.
Timeout outcomes vary slightly between runs (14 against 13 above) because they
depend on machine load.

Each differential run first collects test coverage across the whole suite. Since
T-044 it rebuilds that coverage map every time rather than reusing a saved one.

### CI run

The `Mutation tests` workflow passed every step, including the floor, in run
34601538915 (manual dispatch on commit `5593ae2`, GitHub-hosted
`ubuntu-latest`). The job took 22 min 6 s. Of 7,872 mutants, 6,827 were killed,
14 timed out, and 1,031 survived. The engine, runner, and metric modules match
the local result exactly.

Twelve mutants killed locally survived on CI. Every module still clears the
floor, but these modules score lower there: `attribution` 165/188 (87.8%),
`features` 636/781 (81.4%), `inspection` 669/818 (81.8%),
`simulation.calendars` 58/61 (95.1%), `store` 362/440 (82.3%), and `validation`
977/1192 (82.0%).

- Seven replace `astimezone(UTC)` with `astimezone(None)`, which converts to
  the host's local zone: `attribution` `_timestamp` 13, `features`
  `build_features` 395, `simulation.calendars` `_local_to_utc` 9, and
  `validation` `replay_held_out` 26, 28, 100, and 101. The tests notice this
  only when the host zone is not UTC. With `_local_to_utc` mutant 9 applied,
  10 calendar tests fail under CEST, but all 22 pass under `TZ=UTC`.
  `_timestamp` mutant 13 fails 3 attribution tests under CEST and none under
  `TZ=UTC`. GitHub-hosted runners use UTC.
- Five drop or falsify the SQLite `uri=` argument: `inspection` `read_dataset`
  17, 19, and 23, and `store` `ProjectedStore.__init__` 5 and 7. Without
  `uri=True`, SQLite treats a `file:` name as a URI only if it was compiled
  with `SQLITE_USE_URI`. The locked local interpreter's SQLite 3.50.4 was not
  compiled with it; Ubuntu's system SQLite 3.45.1 was. The runner's Python
  probably links a SQLite built the same way, but that was not checked on the
  runner.

At the time of this historical run, these kills depended on the host, and the
mutants were not equivalent. On a UTC host with URI-enabled SQLite, a regression
to host-local time or path-interpreted database names would pass those tests.
The CI count is the lower, authoritative figure for that run. T-043 is now
completed and added host-independent regressions; this historical survivor list
is not a current defect inventory. T-063 does not rerun the full mutation gate
or recalculate these historical scores. See the current CI reference in
[implementation status](implementation-status.md).
