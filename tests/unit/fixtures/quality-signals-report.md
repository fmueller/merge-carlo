## Quality signals

- A signal counts only in its own tier. A failed check, static-analysis finding or revert is not a defect, and an incident is not counted as a confirmed defect, even if a remediation change names it.
- Pull requests with a signal are counts beside the number that could have had one, not defect rates. Unlinked signals, late detection and incomplete data make them too low.
- Work origins are shown side by side without a ranking. A difference between them does not show that the origin caused it, and unknown origin is a valid result.

| Evidence tier | Status | Observation window | Signals | Basis |
|---|---|---|---:|---|
| Pre-merge CI or test failure | partial | 2025-12-19T00:00:00Z to 2026-01-19T00:00:00Z | 3 | observed |
| Static-analysis finding | complete | 2026-01-01T00:00:00Z to 2026-04-01T00:00:00Z | 1 | synthetic |
| Confirmed functional defect | partial | 2026-01-01T00:00:00Z to 2026-04-01T00:00:00Z | 3 | synthetic |
| Production incident or regression | complete | 2026-01-01T00:00:00Z to 2026-04-01T00:00:00Z | 1 | synthetic |
| Revert | complete | 2026-01-01T00:00:00Z to 2026-04-01T00:00:00Z | 1 | synthetic |
| Remediation change | partial | 2026-01-01T00:00:00Z to 2026-04-01T00:00:00Z | 2 | synthetic |

Pull requests with at least one signal, of those that the tier covers, by declared work origin. The last column counts signals that belong to none of them, because they name no pull request or one outside the dataset:

| Evidence tier | All | human | ai | non_ai_automation | unknown | Signals without a known pull request |
|---|---:|---:|---:|---:|---:|---:|
| Pre-merge CI or test failure | 2 of 3 | 0 of 1 | 1 of 1 | 1 of 1 | 0 of 0 | 0 |
| Static-analysis finding | 1 of 3 | 1 of 1 | 0 of 1 | 0 of 0 | 0 of 1 | 0 |
| Confirmed functional defect | 1 of 3 | 0 of 1 | 1 of 1 | 0 of 0 | 0 of 1 | 1 |
| Production incident or regression | 0 of 3 | 0 of 1 | 0 of 1 | 0 of 0 | 0 of 1 | 1 |
| Revert | 1 of 3 | 1 of 1 | 0 of 1 | 0 of 0 | 0 of 1 | 0 |
| Remediation change | 1 of 3 | 0 of 1 | 1 of 1 | 0 of 0 | 0 of 1 | 0 |

### Pre-merge CI or test failure

- Denominator: pull requests whose checks were read completely and include a success or failure before the merge. Other pull requests with a signal: 1.
- Link: GitHub's checks of the pull request's last known head commit.
- Conclusions of checks before the merge: action required 1, cancelled 1, error 1, failure 1, neutral 1, skipped 1, stale 1, success 3, timed out 1. Counted as failures: failure, timed out, startup failure, error. Every conclusion except these and success gives no verdict.
- The window runs from the first to the last stored result. Every stored attempt counts, so a later success does not remove a failure. A success may follow failures that nobody recorded. Only the last known head commit was read, and GitHub deletes old checks.
- Not covered: pull requests not requested 1, pull requests incomplete 1, pull requests without conclusive check 1, checks unfinished 3, checks after merge 2, checks undated 1.

### Static-analysis finding

- Denominator: pull requests in the dataset that the file lists as examined. Other pull requests with a signal: 0.
- Basis of the links: synthetic 1. Signals without a link: 0. Signals that name a pull request outside the dataset: 0.
- Signals by time relative to the merge of the linked pull request: after merge 0, before merge 1, unknown 0.
- Not covered: examined outside dataset 0.

### Confirmed functional defect

- Denominator: pull requests in the dataset that were merged inside the window. Other pull requests with a signal: 0.
- Basis of the links: synthetic 2. Signals without a link: 1. Signals that name a pull request outside the dataset: 0.
- Signals by time relative to the merge of the linked pull request: after merge 1, before merge 1, unknown 1.
- Time from merge to the end of the window: minimum 71.0, median 76.0, maximum 81.0 days (3 measured). Later signals are missing.
- Severity: high 1, medium 1, unknown 1.
- Time from merge to detection: minimum 10.0, median 10.0, maximum 10.0 days (1 measured). Undetected cases are missing.
- Detected by: test 1, unknown 1, user report 1.
- Not covered: merged outside window 1, not merged 2.

### Production incident or regression

- Denominator: pull requests in the dataset that were merged inside the window. Other pull requests with a signal: 0.
- Basis of the links: synthetic 1. Signals without a link: 0. Signals that name a pull request outside the dataset: 1 (signal 5 names number 99).
- Signals by time relative to the merge of the linked pull request: after merge 0, before merge 0, unknown 1.
- Time from merge to the end of the window: minimum 71.0, median 76.0, maximum 81.0 days (3 measured). Later signals are missing.
- Severity: critical 1.
- Time from merge to detection: not measured. Undetected cases are missing.
- Not covered: merged outside window 1, not merged 2.

### Revert

- Denominator: pull requests in the dataset that were merged inside the window. Other pull requests with a signal: 0.
- Basis of the links: synthetic 1. Signals without a link: 0. Signals that name a pull request outside the dataset: 0.
- Signals by time relative to the merge of the linked pull request: after merge 1, before merge 0, unknown 0.
- Time from merge to the end of the window: minimum 71.0, median 76.0, maximum 81.0 days (3 measured). Later signals are missing.
- Not covered: merged outside window 1, not merged 2.

### Remediation change

- Denominator: pull requests in the dataset that were merged inside the window. Other pull requests with a signal: 1.
- Basis of the links: synthetic 2. Signals without a link: 0. Signals that name a pull request outside the dataset: 0.
- Signals by time relative to the merge of the linked pull request: after merge 2, before merge 0, unknown 0.
- Time from merge to the end of the window: minimum 71.0, median 76.0, maximum 81.0 days (3 measured). Later signals are missing.
- Remediated signals by tier: confirmed defect 1, not stated 1. This does not count them again.
- Active work: 7200 seconds (synthetic 1). Changes that state it: 1 of 2.
- Not covered: merged outside window 1, not merged 2.

### Not recorded or unsupported

- Not recorded about agent work: assisted or agent-authored work, tool or agent family and version, autonomy level, human intervention and revision effort, agent iterations, test and tool use, reviewer engagement, repository instructions.
- Unsupported and `null`: `defect_escape_rate`, `security_risk_change`, `policy_safety`.

