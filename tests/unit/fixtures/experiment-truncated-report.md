# Experiment report — SYNTHETIC

## Question and evidence status — SYNTHETIC

How do declared workload and review-capacity scenarios change conditional review-system outcomes?

Validation: not_performed. Requested replications per assumption/scenario: 2. Comparison incomplete: true. Policy ranking disabled: 1 of 6 runs engine-truncated, which marks the whole comparison incomplete.

Replication counts per assumption/scenario. An engine-truncated run contributes no outcome values, including merges before truncation; zero usable runs leave outcomes undefined, never zero.

| Assumption | Scenario | Requested | Usable | Engine-truncated |
| --- | --- | --- | --- | --- |
| fragile | baseline | 2 | 2 | 0 |
| fragile | bypass | 2 | 2 | 0 |
| fragile | load | 2 | 1 | 1 |

## Scenario comparison — SYNTHETIC

Load-response metrics: run-level median [central 90% range], not pooled PR observations. Undefined runs are excluded explicitly; null is not zero. Review clocks, open work and reviewer service follow in their own tables.

| Assumption | Scenario | Population.metric | Median [5%, 95%]; defined/requested |
| --- | --- | --- | --- |
| fragile | baseline | all&#95;work&#46;abandonments | 0 [0, 0]; 2/2 defined |
| fragile | baseline | all&#95;work&#46;arrivals | 1 [1, 1]; 2/2 defined |
| fragile | baseline | all&#95;work&#46;backlog&#95;exceeded | 1 [1, 1]; 2/2 defined |
| fragile | baseline | all&#95;work&#46;first&#95;decisions | 2 [2, 2]; 2/2 defined |
| fragile | baseline | all&#95;work&#46;merged | 1 [1, 1]; 2/2 defined |
| fragile | baseline | all&#95;work&#46;merged&#46;eligible | 1 [1, 1]; 2/2 defined |
| fragile | baseline | all&#95;work&#46;merged&#46;excluded | 1 [1, 1]; 2/2 defined |
| fragile | baseline | all&#95;work&#46;merged&#46;total | 2 [2, 2]; 2/2 defined |
| fragile | baseline | all&#95;work&#46;merges | 2 [2, 2]; 2/2 defined |
| fragile | baseline | all&#95;work&#46;queue&#95;peak | 1 [1, 1]; 2/2 defined |
| fragile | baseline | all&#95;work&#46;queue&#95;time&#95;average | 5.78704e-05 [5.78704e-05, 5.78704e-05]; 2/2 defined |
| fragile | baseline | all&#95;work&#46;queue&#95;wait&#95;seconds | 5 [5, 5]; 2/2 defined |
| fragile | baseline | all&#95;work&#46;requested&#95;changes | 0 [0, 0]; 2/2 defined |
| fragile | baseline | all&#95;work&#46;review&#95;utilization | 0.00555556 [0.00555556, 0.00555556]; 2/2 defined |
| fragile | baseline | all&#95;work&#46;reviewed | 1 [1, 1]; 2/2 defined |
| fragile | baseline | all&#95;work&#46;reviewed&#46;eligible | 1 [1, 1]; 2/2 defined |
| fragile | baseline | all&#95;work&#46;reviewed&#46;excluded | 1 [1, 1]; 2/2 defined |
| fragile | baseline | all&#95;work&#46;reviewed&#46;total | 2 [2, 2]; 2/2 defined |
| fragile | baseline | all&#95;work&#46;reviewed&#95;merges | 2 [2, 2]; 2/2 defined |
| fragile | baseline | all&#95;work&#46;unresolved&#95;share | 0 [0, 0]; 2/2 defined |
| fragile | baseline | all&#95;work&#46;unreviewed&#95;merges | 0 [0, 0]; 2/2 defined |
| fragile | baseline | all&#95;work&#46;verification&#95;attempts&#95;per&#95;merge | 1 [1, 1]; 2/2 defined |
| fragile | baseline | all&#95;work&#46;wip&#95;end | 0 [0, 0]; 2/2 defined |
| fragile | baseline | all&#95;work&#46;wip&#95;start | 1 [1, 1]; 2/2 defined |
| fragile | baseline | all&#95;work&#46;wip&#95;time&#95;average | 0.000289352 [0.000289352, 0.000289352]; 2/2 defined |
| fragile | baseline | new&#95;ready&#46;abandonments | 0 [0, 0]; 2/2 defined |
| fragile | baseline | new&#95;ready&#46;arrivals | 1 [1, 1]; 2/2 defined |
| fragile | baseline | new&#95;ready&#46;backlog&#95;exceeded | 1 [1, 1]; 2/2 defined |
| fragile | baseline | new&#95;ready&#46;first&#95;decisions | 1 [1, 1]; 2/2 defined |
| fragile | baseline | new&#95;ready&#46;merged | null [null, null]; 0/2 defined |
| fragile | baseline | new&#95;ready&#46;merged&#46;eligible | 0 [0, 0]; 2/2 defined |
| fragile | baseline | new&#95;ready&#46;merged&#46;excluded | 1 [1, 1]; 2/2 defined |
| fragile | baseline | new&#95;ready&#46;merged&#46;total | 1 [1, 1]; 2/2 defined |
| fragile | baseline | new&#95;ready&#46;merges | 1 [1, 1]; 2/2 defined |
| fragile | baseline | new&#95;ready&#46;queue&#95;peak | 1 [1, 1]; 2/2 defined |
| fragile | baseline | new&#95;ready&#46;queue&#95;time&#95;average | 5.78704e-05 [5.78704e-05, 5.78704e-05]; 2/2 defined |
| fragile | baseline | new&#95;ready&#46;queue&#95;wait&#95;seconds | 5 [5, 5]; 2/2 defined |
| fragile | baseline | new&#95;ready&#46;requested&#95;changes | 0 [0, 0]; 2/2 defined |
| fragile | baseline | new&#95;ready&#46;review&#95;utilization | 0.00277778 [0.00277778, 0.00277778]; 2/2 defined |
| fragile | baseline | new&#95;ready&#46;reviewed | null [null, null]; 0/2 defined |
| fragile | baseline | new&#95;ready&#46;reviewed&#46;eligible | 0 [0, 0]; 2/2 defined |
| fragile | baseline | new&#95;ready&#46;reviewed&#46;excluded | 1 [1, 1]; 2/2 defined |
| fragile | baseline | new&#95;ready&#46;reviewed&#46;total | 1 [1, 1]; 2/2 defined |
| fragile | baseline | new&#95;ready&#46;reviewed&#95;merges | 1 [1, 1]; 2/2 defined |
| fragile | baseline | new&#95;ready&#46;unresolved&#95;share | 0 [0, 0]; 2/2 defined |
| fragile | baseline | new&#95;ready&#46;unreviewed&#95;merges | 0 [0, 0]; 2/2 defined |
| fragile | baseline | new&#95;ready&#46;verification&#95;attempts&#95;per&#95;merge | 1 [1, 1]; 2/2 defined |
| fragile | baseline | new&#95;ready&#46;wip&#95;end | 0 [0, 0]; 2/2 defined |
| fragile | baseline | new&#95;ready&#46;wip&#95;start | 0 [0, 0]; 2/2 defined |
| fragile | baseline | new&#95;ready&#46;wip&#95;time&#95;average | 0.000173611 [0.000173611, 0.000173611]; 2/2 defined |
| fragile | bypass | all&#95;work&#46;abandonments | 0 [0, 0]; 2/2 defined |
| fragile | bypass | all&#95;work&#46;arrivals | 1 [1, 1]; 2/2 defined |
| fragile | bypass | all&#95;work&#46;backlog&#95;exceeded | 0 [0, 0]; 2/2 defined |
| fragile | bypass | all&#95;work&#46;first&#95;decisions | 0 [0, 0]; 2/2 defined |
| fragile | bypass | all&#95;work&#46;merged | null [null, null]; 0/2 defined |
| fragile | bypass | all&#95;work&#46;merged&#46;eligible | 0 [0, 0]; 2/2 defined |
| fragile | bypass | all&#95;work&#46;merged&#46;excluded | 1 [1, 1]; 2/2 defined |
| fragile | bypass | all&#95;work&#46;merged&#46;total | 1 [1, 1]; 2/2 defined |
| fragile | bypass | all&#95;work&#46;merges | 1 [1, 1]; 2/2 defined |
| fragile | bypass | all&#95;work&#46;queue&#95;peak | 0 [0, 0]; 2/2 defined |
| fragile | bypass | all&#95;work&#46;queue&#95;time&#95;average | 0 [0, 0]; 2/2 defined |
| fragile | bypass | all&#95;work&#46;queue&#95;wait&#95;seconds | 0 [0, 0]; 2/2 defined |
| fragile | bypass | all&#95;work&#46;requested&#95;changes | 0 [0, 0]; 2/2 defined |
| fragile | bypass | all&#95;work&#46;review&#95;utilization | 0 [0, 0]; 2/2 defined |
| fragile | bypass | all&#95;work&#46;reviewed | null [null, null]; 0/2 defined |
| fragile | bypass | all&#95;work&#46;reviewed&#46;eligible | 0 [0, 0]; 2/2 defined |
| fragile | bypass | all&#95;work&#46;reviewed&#46;excluded | 1 [1, 1]; 2/2 defined |
| fragile | bypass | all&#95;work&#46;reviewed&#46;total | 1 [1, 1]; 2/2 defined |
| fragile | bypass | all&#95;work&#46;reviewed&#95;merges | 0 [0, 0]; 2/2 defined |
| fragile | bypass | all&#95;work&#46;unresolved&#95;share | 0 [0, 0]; 2/2 defined |
| fragile | bypass | all&#95;work&#46;unreviewed&#95;merges | 1 [1, 1]; 2/2 defined |
| fragile | bypass | all&#95;work&#46;verification&#95;attempts&#95;per&#95;merge | 1 [1, 1]; 2/2 defined |
| fragile | bypass | all&#95;work&#46;wip&#95;end | 0 [0, 0]; 2/2 defined |
| fragile | bypass | all&#95;work&#46;wip&#95;start | 0 [0, 0]; 2/2 defined |
| fragile | bypass | all&#95;work&#46;wip&#95;time&#95;average | 0 [0, 0]; 2/2 defined |
| fragile | bypass | new&#95;ready&#46;abandonments | 0 [0, 0]; 2/2 defined |
| fragile | bypass | new&#95;ready&#46;arrivals | 1 [1, 1]; 2/2 defined |
| fragile | bypass | new&#95;ready&#46;backlog&#95;exceeded | 0 [0, 0]; 2/2 defined |
| fragile | bypass | new&#95;ready&#46;first&#95;decisions | 0 [0, 0]; 2/2 defined |
| fragile | bypass | new&#95;ready&#46;merged | null [null, null]; 0/2 defined |
| fragile | bypass | new&#95;ready&#46;merged&#46;eligible | 0 [0, 0]; 2/2 defined |
| fragile | bypass | new&#95;ready&#46;merged&#46;excluded | 1 [1, 1]; 2/2 defined |
| fragile | bypass | new&#95;ready&#46;merged&#46;total | 1 [1, 1]; 2/2 defined |
| fragile | bypass | new&#95;ready&#46;merges | 1 [1, 1]; 2/2 defined |
| fragile | bypass | new&#95;ready&#46;queue&#95;peak | 0 [0, 0]; 2/2 defined |
| fragile | bypass | new&#95;ready&#46;queue&#95;time&#95;average | 0 [0, 0]; 2/2 defined |
| fragile | bypass | new&#95;ready&#46;queue&#95;wait&#95;seconds | 0 [0, 0]; 2/2 defined |
| fragile | bypass | new&#95;ready&#46;requested&#95;changes | 0 [0, 0]; 2/2 defined |
| fragile | bypass | new&#95;ready&#46;review&#95;utilization | 0 [0, 0]; 2/2 defined |
| fragile | bypass | new&#95;ready&#46;reviewed | null [null, null]; 0/2 defined |
| fragile | bypass | new&#95;ready&#46;reviewed&#46;eligible | 0 [0, 0]; 2/2 defined |
| fragile | bypass | new&#95;ready&#46;reviewed&#46;excluded | 1 [1, 1]; 2/2 defined |
| fragile | bypass | new&#95;ready&#46;reviewed&#46;total | 1 [1, 1]; 2/2 defined |
| fragile | bypass | new&#95;ready&#46;reviewed&#95;merges | 0 [0, 0]; 2/2 defined |
| fragile | bypass | new&#95;ready&#46;unresolved&#95;share | 0 [0, 0]; 2/2 defined |
| fragile | bypass | new&#95;ready&#46;unreviewed&#95;merges | 1 [1, 1]; 2/2 defined |
| fragile | bypass | new&#95;ready&#46;verification&#95;attempts&#95;per&#95;merge | 1 [1, 1]; 2/2 defined |
| fragile | bypass | new&#95;ready&#46;wip&#95;end | 0 [0, 0]; 2/2 defined |
| fragile | bypass | new&#95;ready&#46;wip&#95;start | 0 [0, 0]; 2/2 defined |
| fragile | bypass | new&#95;ready&#46;wip&#95;time&#95;average | 0 [0, 0]; 2/2 defined |
| fragile | load | all&#95;work&#46;abandonments | 0 [0, 0]; 1/2 defined |
| fragile | load | all&#95;work&#46;arrivals | 2 [2, 2]; 1/2 defined |
| fragile | load | all&#95;work&#46;backlog&#95;exceeded | 1 [1, 1]; 1/2 defined |
| fragile | load | all&#95;work&#46;first&#95;decisions | 4 [4, 4]; 1/2 defined |
| fragile | load | all&#95;work&#46;merged | 1 [1, 1]; 1/2 defined |
| fragile | load | all&#95;work&#46;merged&#46;eligible | 2 [2, 2]; 1/2 defined |
| fragile | load | all&#95;work&#46;merged&#46;excluded | 2 [2, 2]; 1/2 defined |
| fragile | load | all&#95;work&#46;merged&#46;total | 4 [4, 4]; 1/2 defined |
| fragile | load | all&#95;work&#46;merges | 4 [4, 4]; 1/2 defined |
| fragile | load | all&#95;work&#46;queue&#95;peak | 3 [3, 3]; 1/2 defined |
| fragile | load | all&#95;work&#46;queue&#95;time&#95;average | 0.000578704 [0.000578704, 0.000578704]; 1/2 defined |
| fragile | load | all&#95;work&#46;queue&#95;wait&#95;seconds | 50 [50, 50]; 1/2 defined |
| fragile | load | all&#95;work&#46;requested&#95;changes | 0 [0, 0]; 1/2 defined |
| fragile | load | all&#95;work&#46;review&#95;utilization | 0.0111111 [0.0111111, 0.0111111]; 1/2 defined |
| fragile | load | all&#95;work&#46;reviewed | 1 [1, 1]; 1/2 defined |
| fragile | load | all&#95;work&#46;reviewed&#46;eligible | 2 [2, 2]; 1/2 defined |
| fragile | load | all&#95;work&#46;reviewed&#46;excluded | 2 [2, 2]; 1/2 defined |
| fragile | load | all&#95;work&#46;reviewed&#46;total | 4 [4, 4]; 1/2 defined |
| fragile | load | all&#95;work&#46;reviewed&#95;merges | 4 [4, 4]; 1/2 defined |
| fragile | load | all&#95;work&#46;unresolved&#95;share | 0 [0, 0]; 1/2 defined |
| fragile | load | all&#95;work&#46;unreviewed&#95;merges | 0 [0, 0]; 1/2 defined |
| fragile | load | all&#95;work&#46;verification&#95;attempts&#95;per&#95;merge | 1 [1, 1]; 1/2 defined |
| fragile | load | all&#95;work&#46;wip&#95;end | 0 [0, 0]; 1/2 defined |
| fragile | load | all&#95;work&#46;wip&#95;start | 2 [2, 2]; 1/2 defined |
| fragile | load | all&#95;work&#46;wip&#95;time&#95;average | 0.00104167 [0.00104167, 0.00104167]; 1/2 defined |
| fragile | load | new&#95;ready&#46;abandonments | 0 [0, 0]; 1/2 defined |
| fragile | load | new&#95;ready&#46;arrivals | 2 [2, 2]; 1/2 defined |
| fragile | load | new&#95;ready&#46;backlog&#95;exceeded | 1 [1, 1]; 1/2 defined |
| fragile | load | new&#95;ready&#46;first&#95;decisions | 2 [2, 2]; 1/2 defined |
| fragile | load | new&#95;ready&#46;merged | null [null, null]; 0/2 defined |
| fragile | load | new&#95;ready&#46;merged&#46;eligible | 0 [0, 0]; 1/2 defined |
| fragile | load | new&#95;ready&#46;merged&#46;excluded | 2 [2, 2]; 1/2 defined |
| fragile | load | new&#95;ready&#46;merged&#46;total | 2 [2, 2]; 1/2 defined |
| fragile | load | new&#95;ready&#46;merges | 2 [2, 2]; 1/2 defined |
| fragile | load | new&#95;ready&#46;queue&#95;peak | 2 [2, 2]; 1/2 defined |
| fragile | load | new&#95;ready&#46;queue&#95;time&#95;average | 0.000462963 [0.000462963, 0.000462963]; 1/2 defined |
| fragile | load | new&#95;ready&#46;queue&#95;wait&#95;seconds | 40 [40, 40]; 1/2 defined |
| fragile | load | new&#95;ready&#46;requested&#95;changes | 0 [0, 0]; 1/2 defined |
| fragile | load | new&#95;ready&#46;review&#95;utilization | 0.00555556 [0.00555556, 0.00555556]; 1/2 defined |
| fragile | load | new&#95;ready&#46;reviewed | null [null, null]; 0/2 defined |
| fragile | load | new&#95;ready&#46;reviewed&#46;eligible | 0 [0, 0]; 1/2 defined |
| fragile | load | new&#95;ready&#46;reviewed&#46;excluded | 2 [2, 2]; 1/2 defined |
| fragile | load | new&#95;ready&#46;reviewed&#46;total | 2 [2, 2]; 1/2 defined |
| fragile | load | new&#95;ready&#46;reviewed&#95;merges | 2 [2, 2]; 1/2 defined |
| fragile | load | new&#95;ready&#46;unresolved&#95;share | 0 [0, 0]; 1/2 defined |
| fragile | load | new&#95;ready&#46;unreviewed&#95;merges | 0 [0, 0]; 1/2 defined |
| fragile | load | new&#95;ready&#46;verification&#95;attempts&#95;per&#95;merge | 1 [1, 1]; 1/2 defined |
| fragile | load | new&#95;ready&#46;wip&#95;end | 0 [0, 0]; 1/2 defined |
| fragile | load | new&#95;ready&#46;wip&#95;start | 0 [0, 0]; 1/2 defined |
| fragile | load | new&#95;ready&#46;wip&#95;time&#95;average | 0.000694444 [0.000694444, 0.000694444]; 1/2 defined |

### Review clocks and open work

Each run has its own median and p95 over pull requests. The cells give the median [5%, 95%] over the runs with a value. The sample size covers every run that was not truncated, so it can be zero beside a median. Clocks are in seconds unless marked (count).

- First reviews: decided in the measurement window, by an approval or requested changes.
- Reviewed merges: merged in the window after human review. For each, the times before and after the first review start add up to ready to merge, but medians and p95s need not.
- All merges: reviewed merges plus bypassed ones, which had no human review.
- First review start to merge: not review effort. It also includes repeat queue waits, author response, off-duty time, repeated checks and the declared coordination delay after approval.
- Queue waits: time until a reviewer starts, including reviewers' off-duty time. A repeat wait of zero means no repeat visit, or that each one started at once.
- Active review: simulated work, based on assumed effort. The other times are elapsed time.
- Initial verification: all checks before the first review.
- Author response: fixes after requested changes and failed checks, also before the first review. Zero means no fix was needed, or fixes take no time.
- Open work: every ready pull request until merge or closure. An arrival sees the count just before any event at its time.
- new&#95;ready: only pull requests that became ready in the window, so its arrivals do not see older ones. all&#95;work: also those already open when it starts.

| Assumption | Scenario | Population | Clock | Median | p95 | Sample size per run | Undefined runs |
| --- | --- | --- | --- | --- | --- | --- | --- |
| fragile | baseline | all&#95;work | First reviews: ready to review start | 7.5 [7.5, 7.5] | 9.75 [9.75, 9.75] | 2 [2, 2] | - |
| fragile | baseline | all&#95;work | First reviews: ready to decision | 17.5 [17.5, 17.5] | 19.75 [19.75, 19.75] | 2 [2, 2] | - |
| fragile | baseline | all&#95;work | All merges: ready to merge | 17.5 [17.5, 17.5] | 19.75 [19.75, 19.75] | 2 [2, 2] | - |
| fragile | baseline | all&#95;work | Reviewed merges: ready to merge | 17.5 [17.5, 17.5] | 19.75 [19.75, 19.75] | 2 [2, 2] | - |
| fragile | baseline | all&#95;work | Reviewed merges: ready to first review start | 7.5 [7.5, 7.5] | 9.75 [9.75, 9.75] | 2 [2, 2] | - |
| fragile | baseline | all&#95;work | Reviewed merges: first review start to merge | 10 [10, 10] | 10 [10, 10] | 2 [2, 2] | - |
| fragile | baseline | all&#95;work | Reviewed merges: initial verification | 0 [0, 0] | 0 [0, 0] | 2 [2, 2] | - |
| fragile | baseline | all&#95;work | Reviewed merges: first queue wait | 7.5 [7.5, 7.5] | 9.75 [9.75, 9.75] | 2 [2, 2] | - |
| fragile | baseline | all&#95;work | Reviewed merges: repeat queue waits | 0 [0, 0] | 0 [0, 0] | 2 [2, 2] | - |
| fragile | baseline | all&#95;work | Reviewed merges: active review | 10 [10, 10] | 10 [10, 10] | 2 [2, 2] | - |
| fragile | baseline | all&#95;work | Reviewed merges: completed visits (count) | 1 [1, 1] | 1 [1, 1] | 2 [2, 2] | - |
| fragile | baseline | all&#95;work | Reviewed merges: author response | 0 [0, 0] | 0 [0, 0] | 2 [2, 2] | - |
| fragile | baseline | all&#95;work | Open work seen by arrivals (count) | 1 [1, 1] | 1 [1, 1] | 1 [1, 1] | - |
| fragile | baseline | new&#95;ready | First reviews: ready to review start | 5 [5, 5] | 5 [5, 5] | 1 [1, 1] | - |
| fragile | baseline | new&#95;ready | First reviews: ready to decision | 15 [15, 15] | 15 [15, 15] | 1 [1, 1] | - |
| fragile | baseline | new&#95;ready | All merges: ready to merge | 15 [15, 15] | 15 [15, 15] | 1 [1, 1] | - |
| fragile | baseline | new&#95;ready | Reviewed merges: ready to merge | 15 [15, 15] | 15 [15, 15] | 1 [1, 1] | - |
| fragile | baseline | new&#95;ready | Reviewed merges: ready to first review start | 5 [5, 5] | 5 [5, 5] | 1 [1, 1] | - |
| fragile | baseline | new&#95;ready | Reviewed merges: first review start to merge | 10 [10, 10] | 10 [10, 10] | 1 [1, 1] | - |
| fragile | baseline | new&#95;ready | Reviewed merges: initial verification | 0 [0, 0] | 0 [0, 0] | 1 [1, 1] | - |
| fragile | baseline | new&#95;ready | Reviewed merges: first queue wait | 5 [5, 5] | 5 [5, 5] | 1 [1, 1] | - |
| fragile | baseline | new&#95;ready | Reviewed merges: repeat queue waits | 0 [0, 0] | 0 [0, 0] | 1 [1, 1] | - |
| fragile | baseline | new&#95;ready | Reviewed merges: active review | 10 [10, 10] | 10 [10, 10] | 1 [1, 1] | - |
| fragile | baseline | new&#95;ready | Reviewed merges: completed visits (count) | 1 [1, 1] | 1 [1, 1] | 1 [1, 1] | - |
| fragile | baseline | new&#95;ready | Reviewed merges: author response | 0 [0, 0] | 0 [0, 0] | 1 [1, 1] | - |
| fragile | baseline | new&#95;ready | Open work seen by arrivals (count) | 0 [0, 0] | 0 [0, 0] | 1 [1, 1] | - |
| fragile | bypass | all&#95;work | First reviews: ready to review start | null [null, null] | null [null, null] | 0 [0, 0] | 2 of 2 (no&#95;completed&#95;reviews: 2) |
| fragile | bypass | all&#95;work | First reviews: ready to decision | null [null, null] | null [null, null] | 0 [0, 0] | 2 of 2 (no&#95;completed&#95;reviews: 2) |
| fragile | bypass | all&#95;work | All merges: ready to merge | 0 [0, 0] | 0 [0, 0] | 1 [1, 1] | - |
| fragile | bypass | all&#95;work | Reviewed merges: ready to merge | null [null, null] | null [null, null] | 0 [0, 0] | 2 of 2 (no&#95;reviewed&#95;merges: 2) |
| fragile | bypass | all&#95;work | Reviewed merges: ready to first review start | null [null, null] | null [null, null] | 0 [0, 0] | 2 of 2 (no&#95;reviewed&#95;merges: 2) |
| fragile | bypass | all&#95;work | Reviewed merges: first review start to merge | null [null, null] | null [null, null] | 0 [0, 0] | 2 of 2 (no&#95;reviewed&#95;merges: 2) |
| fragile | bypass | all&#95;work | Reviewed merges: initial verification | null [null, null] | null [null, null] | 0 [0, 0] | 2 of 2 (no&#95;reviewed&#95;merges: 2) |
| fragile | bypass | all&#95;work | Reviewed merges: first queue wait | null [null, null] | null [null, null] | 0 [0, 0] | 2 of 2 (no&#95;reviewed&#95;merges: 2) |
| fragile | bypass | all&#95;work | Reviewed merges: repeat queue waits | null [null, null] | null [null, null] | 0 [0, 0] | 2 of 2 (no&#95;reviewed&#95;merges: 2) |
| fragile | bypass | all&#95;work | Reviewed merges: active review | null [null, null] | null [null, null] | 0 [0, 0] | 2 of 2 (no&#95;reviewed&#95;merges: 2) |
| fragile | bypass | all&#95;work | Reviewed merges: completed visits (count) | null [null, null] | null [null, null] | 0 [0, 0] | 2 of 2 (no&#95;reviewed&#95;merges: 2) |
| fragile | bypass | all&#95;work | Reviewed merges: author response | null [null, null] | null [null, null] | 0 [0, 0] | 2 of 2 (no&#95;reviewed&#95;merges: 2) |
| fragile | bypass | all&#95;work | Open work seen by arrivals (count) | 0 [0, 0] | 0 [0, 0] | 1 [1, 1] | - |
| fragile | bypass | new&#95;ready | First reviews: ready to review start | null [null, null] | null [null, null] | 0 [0, 0] | 2 of 2 (no&#95;completed&#95;reviews: 2) |
| fragile | bypass | new&#95;ready | First reviews: ready to decision | null [null, null] | null [null, null] | 0 [0, 0] | 2 of 2 (no&#95;completed&#95;reviews: 2) |
| fragile | bypass | new&#95;ready | All merges: ready to merge | 0 [0, 0] | 0 [0, 0] | 1 [1, 1] | - |
| fragile | bypass | new&#95;ready | Reviewed merges: ready to merge | null [null, null] | null [null, null] | 0 [0, 0] | 2 of 2 (no&#95;reviewed&#95;merges: 2) |
| fragile | bypass | new&#95;ready | Reviewed merges: ready to first review start | null [null, null] | null [null, null] | 0 [0, 0] | 2 of 2 (no&#95;reviewed&#95;merges: 2) |
| fragile | bypass | new&#95;ready | Reviewed merges: first review start to merge | null [null, null] | null [null, null] | 0 [0, 0] | 2 of 2 (no&#95;reviewed&#95;merges: 2) |
| fragile | bypass | new&#95;ready | Reviewed merges: initial verification | null [null, null] | null [null, null] | 0 [0, 0] | 2 of 2 (no&#95;reviewed&#95;merges: 2) |
| fragile | bypass | new&#95;ready | Reviewed merges: first queue wait | null [null, null] | null [null, null] | 0 [0, 0] | 2 of 2 (no&#95;reviewed&#95;merges: 2) |
| fragile | bypass | new&#95;ready | Reviewed merges: repeat queue waits | null [null, null] | null [null, null] | 0 [0, 0] | 2 of 2 (no&#95;reviewed&#95;merges: 2) |
| fragile | bypass | new&#95;ready | Reviewed merges: active review | null [null, null] | null [null, null] | 0 [0, 0] | 2 of 2 (no&#95;reviewed&#95;merges: 2) |
| fragile | bypass | new&#95;ready | Reviewed merges: completed visits (count) | null [null, null] | null [null, null] | 0 [0, 0] | 2 of 2 (no&#95;reviewed&#95;merges: 2) |
| fragile | bypass | new&#95;ready | Reviewed merges: author response | null [null, null] | null [null, null] | 0 [0, 0] | 2 of 2 (no&#95;reviewed&#95;merges: 2) |
| fragile | bypass | new&#95;ready | Open work seen by arrivals (count) | 0 [0, 0] | 0 [0, 0] | 1 [1, 1] | - |
| fragile | load | all&#95;work | First reviews: ready to review start | 17.5 [17.5, 17.5] | 24.25 [24.25, 24.25] | 4 [4, 4] | 1 of 2 (engine&#95;truncated: 1) |
| fragile | load | all&#95;work | First reviews: ready to decision | 27.5 [27.5, 27.5] | 34.25 [34.25, 34.25] | 4 [4, 4] | 1 of 2 (engine&#95;truncated: 1) |
| fragile | load | all&#95;work | All merges: ready to merge | 27.5 [27.5, 27.5] | 34.25 [34.25, 34.25] | 4 [4, 4] | 1 of 2 (engine&#95;truncated: 1) |
| fragile | load | all&#95;work | Reviewed merges: ready to merge | 27.5 [27.5, 27.5] | 34.25 [34.25, 34.25] | 4 [4, 4] | 1 of 2 (engine&#95;truncated: 1) |
| fragile | load | all&#95;work | Reviewed merges: ready to first review start | 17.5 [17.5, 17.5] | 24.25 [24.25, 24.25] | 4 [4, 4] | 1 of 2 (engine&#95;truncated: 1) |
| fragile | load | all&#95;work | Reviewed merges: first review start to merge | 10 [10, 10] | 10 [10, 10] | 4 [4, 4] | 1 of 2 (engine&#95;truncated: 1) |
| fragile | load | all&#95;work | Reviewed merges: initial verification | 0 [0, 0] | 0 [0, 0] | 4 [4, 4] | 1 of 2 (engine&#95;truncated: 1) |
| fragile | load | all&#95;work | Reviewed merges: first queue wait | 17.5 [17.5, 17.5] | 24.25 [24.25, 24.25] | 4 [4, 4] | 1 of 2 (engine&#95;truncated: 1) |
| fragile | load | all&#95;work | Reviewed merges: repeat queue waits | 0 [0, 0] | 0 [0, 0] | 4 [4, 4] | 1 of 2 (engine&#95;truncated: 1) |
| fragile | load | all&#95;work | Reviewed merges: active review | 10 [10, 10] | 10 [10, 10] | 4 [4, 4] | 1 of 2 (engine&#95;truncated: 1) |
| fragile | load | all&#95;work | Reviewed merges: completed visits (count) | 1 [1, 1] | 1 [1, 1] | 4 [4, 4] | 1 of 2 (engine&#95;truncated: 1) |
| fragile | load | all&#95;work | Reviewed merges: author response | 0 [0, 0] | 0 [0, 0] | 4 [4, 4] | 1 of 2 (engine&#95;truncated: 1) |
| fragile | load | all&#95;work | Open work seen by arrivals (count) | 2 [2, 2] | 2 [2, 2] | 2 [2, 2] | 1 of 2 (engine&#95;truncated: 1) |
| fragile | load | new&#95;ready | First reviews: ready to review start | 20 [20, 20] | 24.5 [24.5, 24.5] | 2 [2, 2] | 1 of 2 (engine&#95;truncated: 1) |
| fragile | load | new&#95;ready | First reviews: ready to decision | 30 [30, 30] | 34.5 [34.5, 34.5] | 2 [2, 2] | 1 of 2 (engine&#95;truncated: 1) |
| fragile | load | new&#95;ready | All merges: ready to merge | 30 [30, 30] | 34.5 [34.5, 34.5] | 2 [2, 2] | 1 of 2 (engine&#95;truncated: 1) |
| fragile | load | new&#95;ready | Reviewed merges: ready to merge | 30 [30, 30] | 34.5 [34.5, 34.5] | 2 [2, 2] | 1 of 2 (engine&#95;truncated: 1) |
| fragile | load | new&#95;ready | Reviewed merges: ready to first review start | 20 [20, 20] | 24.5 [24.5, 24.5] | 2 [2, 2] | 1 of 2 (engine&#95;truncated: 1) |
| fragile | load | new&#95;ready | Reviewed merges: first review start to merge | 10 [10, 10] | 10 [10, 10] | 2 [2, 2] | 1 of 2 (engine&#95;truncated: 1) |
| fragile | load | new&#95;ready | Reviewed merges: initial verification | 0 [0, 0] | 0 [0, 0] | 2 [2, 2] | 1 of 2 (engine&#95;truncated: 1) |
| fragile | load | new&#95;ready | Reviewed merges: first queue wait | 20 [20, 20] | 24.5 [24.5, 24.5] | 2 [2, 2] | 1 of 2 (engine&#95;truncated: 1) |
| fragile | load | new&#95;ready | Reviewed merges: repeat queue waits | 0 [0, 0] | 0 [0, 0] | 2 [2, 2] | 1 of 2 (engine&#95;truncated: 1) |
| fragile | load | new&#95;ready | Reviewed merges: active review | 10 [10, 10] | 10 [10, 10] | 2 [2, 2] | 1 of 2 (engine&#95;truncated: 1) |
| fragile | load | new&#95;ready | Reviewed merges: completed visits (count) | 1 [1, 1] | 1 [1, 1] | 2 [2, 2] | 1 of 2 (engine&#95;truncated: 1) |
| fragile | load | new&#95;ready | Reviewed merges: author response | 0 [0, 0] | 0 [0, 0] | 2 [2, 2] | 1 of 2 (engine&#95;truncated: 1) |
| fragile | load | new&#95;ready | Open work seen by arrivals (count) | 0 [0, 0] | 0 [0, 0] | 2 [2, 2] | 1 of 2 (engine&#95;truncated: 1) |

| Assumption | Scenario | Population | Reviewed merges | Bypassed merges | Closed without merge | Open at the end | Open work, time average |
| --- | --- | --- | --- | --- | --- | --- | --- |
| fragile | baseline | all&#95;work | 2 [2, 2] | 0 [0, 0] | 0 [0, 0] | 0 [0, 0] | 0.000289352 [0.000289352, 0.000289352] |
| fragile | baseline | new&#95;ready | 1 [1, 1] | 0 [0, 0] | 0 [0, 0] | 0 [0, 0] | 0.000173611 [0.000173611, 0.000173611] |
| fragile | bypass | all&#95;work | 0 [0, 0] | 1 [1, 1] | 0 [0, 0] | 0 [0, 0] | 0 [0, 0] |
| fragile | bypass | new&#95;ready | 0 [0, 0] | 1 [1, 1] | 0 [0, 0] | 0 [0, 0] | 0 [0, 0] |
| fragile | load | all&#95;work | 4 [4, 4] | 0 [0, 0] | 0 [0, 0] | 0 [0, 0] | 0.00104167 [0.00104167, 0.00104167] |
| fragile | load | new&#95;ready | 2 [2, 2] | 0 [0, 0] | 0 [0, 0] | 0 [0, 0] | 0.000694444 [0.000694444, 0.000694444] |

### Work balance and reviewer service

Both tables cover all&#95;work, as defined above. In every run, open at the start plus arrivals, less merges and closures without merge, gives open at the end. The cells give the median [5%, 95%] over the usable runs with a value, which need not add up. Work left open describes this window only, not what happens later or what limits the flow.

| Assumption | Scenario | Open at the start | Arrivals | Merges | Closed without merge | Open at the end |
| --- | --- | --- | --- | --- | --- | --- |
| fragile | baseline | 1 [1, 1] | 1 [1, 1] | 2 [2, 2] | 0 [0, 0] | 0 [0, 0] |
| fragile | bypass | 0 [0, 0] | 1 [1, 1] | 1 [1, 1] | 0 [0, 0] | 0 [0, 0] |
| fragile | load | 2 [2, 2] | 2 [2, 2] | 4 [4, 4] | 0 [0, 0] | 0 [0, 0] |

All columns except utilization are in seconds. Queue wait adds up the time in the review queue during the window. Demanded service is the full assumed effort of every visit that enters the review queue in the window, finished or not. Consumed service is the review done in the window, also for earlier visits, so either can be larger. Service on repeat visits is the part of consumed service after a pull request's first visit. Utilization is consumed service divided by duty. Without duty it is undefined, but work still waits.

| Assumption | Scenario | Queue wait | Duty | Utilization | Demanded service | Consumed service | Service on repeat visits |
| --- | --- | --- | --- | --- | --- | --- | --- |
| fragile | baseline | 5 [5, 5] | 3600 [3600, 3600] | 0.00555556 [0.00555556, 0.00555556] | 10 [10, 10] | 20 [20, 20] | 0 [0, 0] |
| fragile | bypass | 0 [0, 0] | 3600 [3600, 3600] | 0 [0, 0] | 0 [0, 0] | 0 [0, 0] | 0 [0, 0] |
| fragile | load | 50 [50, 50] | 3600 [3600, 3600] | 0.0111111 [0.0111111, 0.0111111] | 20 [20, 20] | 40 [40, 40] | 0 [0, 0] |

## Uncertainty and robustness — SYNTHETIC

Monte Carlo estimation error is separate from run-to-run variation and assumption uncertainty. Named assumption sets are not a probability distribution. All probabilities below are conditional on the model and the named assumption set. More merges is a direction, not a policy recommendation.

| Assumption | Scenario | Paired merge delta | Relative delta | Runs with more merges |
| --- | --- | --- | --- | --- |
| fragile | bypass | -1 [-1, -1]; 2/2 defined | -0.5 [-0.5, -0.5]; 2/2 defined | 0/2; 0 [95% Wilson: 0, 0.65762] |
| fragile | load | 2 [2, 2]; 1/2 defined | 1 [1, 1]; 1/2 defined | 1/1; 1 [95% Wilson: 0.206549, 1] |

Backlog threshold exceedance (strictly above the declared threshold):

- fragile / baseline / all&#95;work&#46;backlog&#95;exceeded: 2/2; 1 [95% Wilson: 0.34238, 1]
- fragile / baseline / new&#95;ready&#46;backlog&#95;exceeded: 2/2; 1 [95% Wilson: 0.34238, 1]
- fragile / bypass / all&#95;work&#46;backlog&#95;exceeded: 0/2; 0 [95% Wilson: 0, 0.65762]
- fragile / bypass / new&#95;ready&#46;backlog&#95;exceeded: 0/2; 0 [95% Wilson: 0, 0.65762]
- fragile / load / all&#95;work&#46;backlog&#95;exceeded: 1/1; 1 [95% Wilson: 0.206549, 1]
- fragile / load / new&#95;ready&#46;backlog&#95;exceeded: 1/1; 1 [95% Wilson: 0.206549, 1]

### Merge difference per added arrival

Each difference is the named run minus the run it is compared with. In each replication, the all&#95;work merge difference is divided by the arrival difference. The named run needs more arrivals, and only additive demand (added pull requests) may differ. Another assumption set, duty, absence, review bypass or merge queue leaves the pair undefined, even an absence or bypass that changes nothing. So does replacement demand (AI instead of human pull requests) in either run. The value can be negative or above one, for example when work crosses an edge of the window. It is not a probability and does not count resolved issues. Each cell covers the pairs defined for its column, so dividing the two differences need not give the last value.

| Assumption | Scenario | Compared with | Merge difference | Arrival difference | Merge difference per added arrival | Undefined pairs |
| --- | --- | --- | --- | --- | --- | --- |
| fragile | bypass | fragile / baseline | -1 [-1, -1]; 2/2 defined | 0 [0, 0]; 2/2 defined | null [null, null]; 0/2 defined | no&#95;added&#95;arrivals: 2 |
| fragile | load | fragile / baseline | 2 [2, 2]; 1/2 defined | 1 [1, 1]; 1/2 defined | 2 [2, 2]; 1/2 defined | engine&#95;truncated: 1 |

## Assumptions and data coverage — SYNTHETIC

Training cutoff: 2026&#45;09&#45;07T00:00:00Z. See model-card.json for provenance and resolved-scenarios.json for exact parameters, calendars, local timezone and UTC bounds. Effort is assumed active service, never observed elapsed delay.

- engine&#95;truncated
- exploratory&#95;only

## Interpretation — SYNTHETIC

The model covers CI-before-review, one-required-review, a central FIFO queue and declared duty. It does not emulate branch protection. Latencies are completion-conditioned; read them alongside unresolved work and fixed-horizon shares. Warm-up from empty does not guarantee steady state. Truncated runs are excluded, never converted to favorable zero outcomes. Assumption-sensitive differences call for measuring active effort and availability, not selecting a winner. Historical fit is not causal validation. Removing review also removes modeled requested changes; flow differences are not net engineering benefit. No real GitHub action is taken.

defect_escape_rate: null; security_risk_change: null; policy_safety: null (reason for each: unsupported_in_v0_1).

## Reproduction — SYNTHETIC

manifest.json records versions, SHA-256 content hashes, seed, RNG scheme and evidence status. replications.jsonl and paired-deltas.jsonl preserve run-level values and undefined reasons. traces.jsonl contains only requested sampled engine diagnostics, not a full transition log. Re-render with merge_carlo.reporting.render_report(Path(results_directory)); this only reads artifacts. Reconstruct an Experiment manually from resolved-scenarios.json, including demand_kinds, then call merge_carlo.artifacts.write_experiment; there is no automatic replay loader. Reproducibility is limited to the locked reference environment, not arbitrary library versions or hardware. Metadata may remain identifiable; share only authorized data.
