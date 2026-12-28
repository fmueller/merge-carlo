# Changelog

Notable user-facing changes are recorded here using
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- Test how much a result depends on its assumptions: `merge-carlo simulate
  --assumptions` runs every named set of an assumptions file on the same pull
  requests and random draws. Review effort, its multiplier, revision loops,
  abandonment and coordination delay take effect. The report shows each set
  separately. For merges, open work, queue length, waiting times, checks and merge queue
  measures, it names each one whose direction reverses between sets, and the inputs to
  measure first. The file's effort replaces the model's for every origin. See
  [named assumption sets](docs/configuration.md#simulate-named-assumption-sets).
- Assume different review effort or rework for human, AI, non-AI automation or unknown
  work: `origin_overrides` in an assumption set replaces the requested-change
  probabilities and scales active effort per visit for a declared origin. Origins are
  never inferred, and fields you leave out keep the shared values. The report names
  the sets that do this and the values they change. See
  [overrides by origin](docs/configuration.md#override-assumptions-by-declared-origin).
- Choose which runs are compared: a `comparisons` list in a scenario file pairs any
  two runs, across scenarios or assumption sets, by replication and with shared
  random draws. The report then also compares arrivals, open work at the end, queue length,
  first-review and ready-to-merge time, utilization, and demanded and consumed review
  service, and says why a pair is undefined. Files without the list keep their default
  comparisons. See
  [compare chosen runs](docs/configuration.md#compare-chosen-runs).
- See where simulated review time goes. The report adds the time to the first human
  decision and splits ready-to-merge time of reviewed merges at the first review
  start. It lists checks, queue waits, active review, visits and author response
  separately, and shows average open work and the open work new arrivals find. Time
  after the review start is not review effort. First-review and ready-to-merge times
  move from the report's general table to the new one. Measures that a v0.1.1 bundle
  did not save show `not_recorded`. See
  [review clocks and open work](docs/limitations.md#review-clocks-and-open-work).
- Separate added pull requests from changed review effort. The report shows a work
  balance per run beside queue wait, reviewer duty, utilization, the service that
  visits demand and receive, and the service spent on repeat visits. For each
  comparison of pull-request runs, it also gives the merge difference per added
  arrival, or the reason why there is none. A value that only some usable runs have
  shows how many runs lack it, and why. See
  [added demand and changed effort](docs/configuration.md#cross-added-demand-with-changed-effort).
- Simulate a merge queue between approval and merge: `merge_queue` in a scenario declares
  group sizes, parallel speculative builds, member failures, merge conflicts, flaky builds
  and how failing members are found. The report shows time in the queue, builds per merge
  and why builds were repeated, group sizes, ejections by reason, queue length, use of the
  build slots and entries left at the end. Trunk breakage is not modeled, so no comparison
  shows the main benefit of a queue, and the report says so. Start from
  [`examples/merge-queue.yaml`](examples/merge-queue.yaml); see
  [add a merge queue](docs/configuration.md#add-a-merge-queue).
- Compare short-lived with long-lived pull requests over the same work: `integration` in a
  scenario groups arrivals into batches by count, age or a regular cadence, and takes each batch
  through verification and review into trunk. The report accounts for every piece of work and shows
  the resolved limits, the time from ready to integration, batch size and age, branch lifetime,
  unfinished work, how many batches wait for a blocking review, and how many reviews request
  changes. The two policy names change nothing by themselves; the batching and review you
  declare do. The report says which rules of the model favor batches over single pull requests. Trunk
  breakage is not modeled. Start from
  [`examples/integration-policies.yaml`](examples/integration-policies.yaml); see
  [compare integration policies](docs/configuration.md#compare-integration-policies).
- Integrate directly to trunk and review afterwards, or bypass review for some batches:
  `direct_to_trunk`, `continuous_post_integration_review` and `bypass` now work with batches. The report
  shows the integrated work that nobody has reviewed yet, how old it is, the time from integration to
  review, and findings, and repeats the unreviewed work beside the comparisons. A finding after
  integration is only counted. Its remediation is not modeled, so these results leave out a cost that
  blocking review includes. Start from
  [`examples/review-policies.yaml`](examples/review-policies.yaml); see
  [choose when work is reviewed](docs/configuration.md#choose-when-work-is-reviewed).
- Follow integrated work to production: `pipeline` in a scenario with `integration` declares when
  deployments start, how long they take, how often they fail and how long a failure blocks the next one.
  Runs start when integrated work waits, on a cadence or at weekly local times. The report shows deployed and
  undeployed work, the time from ready and from integration to deployment, failed runs by reason, the failure
  rate and the time blocked. No speed or failure rate is built in. If one piece of work needs more attempts than
  `max_deployment_attempts`, that replication keeps its integration and review results and lacks only the deployment
  measures. The report counts such replications beside those measures, because the values that remain can look
  better than they are. Fix-forward is only a delay and not coding
  effort, and rollback, runner capacity and feature activation are not modeled. Start from
  [`examples/deployment-pipeline.yaml`](examples/deployment-pipeline.yaml); see
  [add a deployment pipeline](docs/configuration.md#add-a-deployment-pipeline).
- Add flaky verification and merge conflicts to batches: `friction` in a scenario with `integration` declares how often
  verification flakes and is retried, how often work conflicts with trunk, and how long a conflict takes. Each value can be
  fixed or a curve over branch age, batch size or the batches integrated in between. No value and no relationship is
  built in. The report shows attempts, retries, conflicts and their delay, and says how often a value was extrapolated
  beyond its curve. These are workflow events, not evidence of defects or a measure of productivity. Start from
  [`examples/verification-friction.yaml`](examples/verification-friction.yaml); see
  [add verification retries and conflicts](docs/configuration.md#add-verification-retries-and-conflicts).
- Put batches through a merge queue: `gate: merge_queue` beside a declared `merge_queue` works with every integration
  policy, review, bypass, friction and pipeline. The builds of the queue are then the only automated verification of a
  batch. Both gates use the same random draws for the failures and conflicts of the same work, and each kind of failure
  is declared in one place. Trunk breakage is still not modeled, so no comparison of the gates shows the main benefit of a queue. Start
  from [`examples/batch-merge-queue.yaml`](examples/batch-merge-queue.yaml); see
  [put batches through a merge queue](docs/configuration.md#put-batches-through-a-merge-queue).
- See what each integration policy costs in one place. A report with an integration policy now has one table with a
  column per scenario: integration and deployment speed, failed deployments, review debt, repeated verification, queue
  builds and conflict delay, or the reason why a value is missing. It names no winner. With several assumption sets,
  the report also says which measures of speed, rework and blocked time change direction between sets, how many paired
  runs each direction rests on, and which of your inputs to measure. `examples/review-policies.yaml` now shows review
  debt that grows while nobody reviews. See [trade-offs of each scenario](docs/limitations.md#trade-offs-of-each-scenario).
- See how many checks each merged pull request needed: every pull-request run reports
  verification attempts per merge, and comparisons include it.
- Calibrate a collected dataset offline with `merge-carlo calibrate`. It writes the
  same model bundle as the Python API, prints the evidence status and flags, and
  replaces an existing bundle only with `--overwrite`. Coverage, active review
  effort and human reviewers stay explicit inputs. See
  [calibration](docs/calibration.md#calibrate-from-the-command-line).
- Get from a collected dataset to a report by following the
  [calibration guide](docs/calibration.md#from-a-collected-dataset-to-a-report). It has
  an example of every input file, says where each value comes from and how to find a
  reviewer's pseudonym, and says which model to simulate for a report with validation.
- Notice a wrong reviewer declaration: `calibrate` and `prepare-validation` say how many
  declared human reviewers submitted no review in the dataset, without naming them. The
  usual cause is a wrong account ID or another workspace's key. See
  [human reviewers](docs/calibration.md#human-reviewers).
- See the dataset content hash that a coverage record needs: `inspect` prints it and
  saves it in both of its files. For a dataset with several extractions, select one with
  `inspect --extraction`; the error lists their IDs.
- Prepare held-out validation from a collected dataset with
  `merge-carlo prepare-validation`. It splits at an explicit cutoff, calibrates
  only on history dated before it, and writes evidence for `validate`. Pull
  requests it cannot replay are counted, and `validate` withholds a verdict when
  they exceed a fifth of the validation interval. Work closed before the analysis
  start and reopened only at or after the cutoff is left out of the fit, as in
  `calibrate`. The command exits with code 2 and writes nothing when no pull request
  is usable for the fit. If you prepared evidence with a development version, discard
  it when its `model/calibration.json` shows zero `usable_pull_requests`. A result
  remains historical and descriptive. See
  [validation](docs/validation.md#prepare-evidence-from-a-collected-dataset).
- `validate` rejects evidence whose replay model, duty or arrivals differ from
  the hashes it declares, and `report` rejects a validation that names a
  different calibrated model. Simulate the prepared `model/model.json` when you
  want one combined report.

- Collect CI checks with `collect --ci-checks`: the check runs and commit statuses of each
  pull request's head commit. Reruns stay separate, and a missing check is unknown, never
  passed. If your token may not read checks, the rest of the dataset is still complete and
  the exit code is 0. Repeat the option with `--resume`, or the stored checks are removed.
  Check names are stored only as codes made with your private workspace key, here and for
  merge groups, so a rerun can be told from another check. You cannot select a check by its
  name later.
  No model parameter uses the checks yet. See [CI checks](docs/cohort-collection.md#ci-checks).
- Collect merge queue history with `collect --merge-queue`: when pull requests entered and left
  GitHub's queue and why, the current queue settings, and the GitHub Actions checks of merge
  groups. `inspect` counts merges, merge conflicts and other removals, and shows measured
  verification times. If a workflow run was repeated, only its first attempt counts, and the
  group is not measured if that attempt is not fully known. Missing history is unavailable,
  never "no queue", and does not change the exit code. This needs a token, and no model
  parameter uses the history yet. See [merge queue
  history](docs/cohort-collection.md#merge-queue-history).
- Collect deployments and changes of the default branch with `collect --delivery-history`.
  Declare each production environment with `--production-environment`; no name counts on its
  own. Missing history is reported as unavailable, never as "no pipeline", and does not change
  the exit code. A deployment repeated after a failed one counts as a retry and leaves the history
  complete. Redeployments after a success, rollbacks and repeats with an unknown earlier result make
  it partial. GitHub deletes earlier deployment statuses after 90 days, so collect in time. See
  [delivery history](docs/cohort-collection.md#delivery-history).
- Use observed deployment times in a simulation: `calibrate` and `prepare-validation` measure how long
  successful production deployments ran, and `duration_seconds: calibrated` in a scenario's `pipeline` uses them.
  Durations you declare are never replaced. If the history does not allow it, the model gives the reason
  instead of a value. Failure rates, flakes, retries, triggers and fix-forward delays stay your
  declarations. Older models still load; calibrate again to get durations. The content hash of a new model
  differs, but its simulated numbers do not. See
  [deployment pipeline](docs/calibration.md#deployment-pipeline).
- Describe quality signals with `inspect --quality-signals`: list static-analysis findings, confirmed defects,
  production incidents, reverts and remediation changes in a file, and the report shows each kind on its own beside
  failed CI checks of the dataset. It gives the time covered, the number of pull requests that could have had a
  signal, how signals are linked, and what is missing. Nothing is turned into a defect, a rate or a ranking, and a
  kind without evidence is unavailable, not zero. `schema` now also exports `quality-signals.schema.json`. Start from
  [`examples/quality-signals.yaml`](examples/quality-signals.yaml); see [quality signals](docs/quality-signals.md).
- See what an incomplete collection is missing. `collect` and `inspect` name up to 20 affected
  parts by kind, pull request and reason, and say what to do for each reason. They suggest
  `--resume` only where a new attempt can help. With `--json`, `collect` now prints one object
  per line of this message. If you have an incomplete dataset with the reason
  `invalid_payload`, repeat `collect` with `--resume` once. See
  [incomplete collections](docs/cohort-collection.md#when-a-collection-is-incomplete).
- See which GitHub access is missing. `collect` and `inspect` tell a rejected token from denied access and from
  data that GitHub does not return, and name the permissions that each affected part needs. `calibrate` and
  `prepare-validation` say if such a refusal is why they stop or why the model has no pipeline duration. If
  GitHub refuses the repository itself, `collect` now says what to check. Pull requests, reviews and
  lifecycle events need only read access to pull requests, not to issues. See
  [access](docs/cohort-collection.md#access).

### Changed

- `simulate` refuses a run before it starts when its saved summary could become too
  large to read. The summary of a baseline and 1,000 scenarios still fits with one
  assumption set, 10-character names and 1,000 replications. Several sets or longer names
  lower the number of scenarios. Memory and the existing limit on simulation work can
  allow fewer replications for so many scenarios. `report` now reads a `summary.json` of
  up to 96 MiB instead of 16 MiB, because each run and comparison saves more measures. See
  [summary size limit](docs/artifacts.md#summary-size-limit).
- `simulate` needs less memory for many replications: about 2 KB for each replication of a
  scenario in an assumption set. Results are the same. Building the summary of many
  scenarios still takes memory; see [memory](docs/performance.md#memory).
- The scenario `extended-duty` in `examples/scenarios.yaml` is now `short-duty`,
  because it shortens duty. Its results are the same. Your own copy keeps working. If you
  use the new file with a `comparisons` list that names `extended-duty`, change the name
  there. The demo's `extended-duty` does extend duty and keeps its name and output.
- An invalid scenario or assumption file now names the file and its first
  problem, instead of only "invalid configuration". Assumption numbers must be
  numbers, as the exported schema already required: quoted numbers, `yes`
  (a YAML boolean) and `1e3` (which YAML reads as text) are rejected, and the message
  shows how to write `1e3` or a quoted number. So are effort that overflows with its
  multiplier and more than 100,000 empirical values. `calibrate` refuses those too, because
  `simulate` could not read the model.
- `simulate` now also names the file when a problem shows only after loading, such as two different
  calendars with one name. Messages escape control characters in names and leave out the middle of a
  name of more than 80 characters. Saved files and reports keep the full name. A `!!timestamp` with a
  block as its value gives a message instead of a traceback.
- Scenario and assumption files that would lose a value or never finish are now refused.
  If yours is, change it as the message says. See
  [how a file is checked](docs/configuration.md#how-a-file-is-checked).
  - A key set twice in the same block: join both or delete one. Before, the last one won.
  - Two `<<` in one block: write one list, as in `<<: [*first, *second]`. If several blocks in
    it set the same key, the first one wins with every supported PyYAML version.
  - `max_review_visits` or `max_verification_attempts` above 10,000: write `10000`.
  - Aliases that expand a file to more than 3,000,000 keys and values: shorten the repeated
    list or text, or split the file. A text of more than 100 characters counts as several values.
  - A name of more than 1,000 characters: write a shorter one.
  - A whole number of more than 4,300 digits, such as a `root_seed`: write a shorter one.
  - Some rare YAML forms, listed in
    [when a file version changes](docs/configuration.md#when-a-file-version-changes).
  - `start` or `end` of an absence given as a number: write a date and time.
  - A duty time with a comma, such as `"10:00:00,5"`: write a point.
  - A base-60 number, such as `1:30`, of more than 10,000 characters: write the plain number.
- A local time that a clock change skips or repeats is refused before the first run. The
  message names the duty calendar and reviewer, or the scenario with its pipeline.
  `prepare-validation` checks only times under `execution`.
- `report` refuses results whose `resolved-scenarios.json` is damaged and names that file. Before,
  it read the file only for some scenarios. Results without the file still give a report.
- `build_features` in the Python API takes much less time on datasets with thousands of
  pull requests.

### Fixed

- The live workflow script no longer sends a request for the next repository while GitHub still wants a
  pause. It waits for the rest of the time and prints until when. If GitHub asks for more than an hour, the
  remaining repositories are not requested and the summary says why. `collect` now also keeps a pause that
  GitHub names in an answer other than a refusal, such as a `404`. See
  [the live workflow](docs/live-workflow.md).
- The summary of the live workflow script now says how to collect a repository that GitHub did not return in
  its first run: repeat the command for it with a new `--out`. Before, repeating the command as the summary
  said did not work, with or without `--resume`. See
  [the steps](docs/live-workflow.md#when-github-never-returned-a-repository).
- Calibrating a dataset collected after the training cutoff now uses its dated
  history from before the cutoff instead of finding no pull requests, and states
  this in its outputs. It fails without writing a model when none of its pull
  requests is usable, including when all were created at or after the cutoff. This
  holds for the command, the Python API and the live workflow script. A cutoff that
  falls while `collect` is running is handled the same way, so reviews submitted
  before it are no longer dropped. See
  [datasets collected after the cutoff](docs/feature-builder.md#datasets-collected-after-the-cutoff).
- Calibration no longer counts weeks that ended after the pull requests were collected.
  Their later arrivals were missing, which usually lowered the arrival rate and could
  hide `insufficient_complete_weeks`. **Calibrate again if your cutoff was later than the
  collection**: arrival rates can change, and evidence flags can appear. If no complete
  week is left, or the dataset holds no pull request, calibration now fails and says what
  to do. A dataset collected after its last training week gives the same results. See
  [complete training weeks](docs/feature-builder.md#complete-training-weeks).
- `collect` no longer lets a pull request that merged while the list was being read count
  as not merged. Each pull request now carries the time its page was requested, and
  calibration, training weeks and `prepare-validation` rely on it. **Collect again if a
  training week, the validation interval or an outcome horizon you rely on ended while
  `collect` was running.** Otherwise this fix needs no new collection. Existing datasets stay
  readable with the same results. Version 0.1.1 cannot read newly collected datasets. See
  [observation times](docs/cohort-collection.md#observation-times).
- A calibration coverage record may no longer carry an email address or a line break
  as its repository, or an unknown lifecycle exclusion, because the model card
  repeats them.
- Calibration now counts a dismissed review at its submission time instead of skipping
  to a later review. `collect` records what the review decided, so a dismissal after the
  training cutoff no longer changes the fitted model. A decision dismissed before the
  cutoff leaves requested-change prevalence, and a dismissed review recorded as
  comment-only does not count as a decision. Repeat `collect` with `--resume` to add this to
  an existing dataset. If GitHub sends an original state or review ID that merge-carlo does not
  support, it is stored as unknown, the collection stays complete, and the commands print how many
  dismissals are affected. See [dismissed reviews](docs/feature-builder.md#dismissed-reviews).
- The [live workflow script](docs/live-workflow.md) can continue with `--resume` after an
  incomplete collection and after a finished run. Before, it stopped at the inspection or the
  calibration. The earlier model and experiment, with any files you added, move to a
  `replaced-1` directory, so they are not mistaken for results of the new dataset. See
  [what `--resume` replaces](docs/live-workflow.md#what---resume-replaces).
- The live workflow script no longer silently reuses a `default-scenarios.yaml` made for other
  dates. If a run with `--resume` has another cutoff, time zone or horizon than the file, it
  stops before any request and names the options to repeat, if it finds any. To use the file
  anyway, pass it with `--scenarios`; it must then exist. See
  [the default scenario file](docs/live-workflow.md#the-default-scenario-file).
- `collect` now repeats a request whose answer breaks off or times out midway, as it already
  did for a connection that failed earlier. One lost connection no longer leaves the collection
  incomplete. If the connection keeps failing, the reason is `network_error` instead of
  `invalid_response`. See [bounds and retries](docs/github-transport.md#bounds-and-retries).
- `collect` now respects the wait that GitHub asks for with its last refusal. Before, it gave up
  on that part and sent the next request at once. After a rate limit that names no time, or a `403`
  that breaks off, it waits one minute. A server error or a lost connection by itself adds no wait. See
  [bounds and retries](docs/github-transport.md#bounds-and-retries).
- `collect` now stops early if a rate limit ends three parts in a row, instead of trying every
  remaining part for hours. It saves what it has. `collect`, `inspect` and the live workflow script say how
  many parts were left out. Wait, then use `--resume`, which collects everything again. See
  [when GitHub keeps refusing](docs/cohort-collection.md#when-github-keeps-refusing).
- `collect` now records conversions to draft. GitHub's event name was not
  recognized, so they were dropped silently. Collect again to add them to an
  existing dataset.
- `simulate` loads a calibrated model whose history contains a review or merge in
  the same second as readiness.
- Simulation traces now agree with the reported merge count when fractional
  delays put a review completion at the cutoff. The review consumes service
  but remains unresolved.
- A simulation no longer stops with `review service must be finite and nonnegative`
  when two events during a review are almost at the same time. This was rare, and no
  saved result changes.
- Review utilization of pull requests can no longer be one rounding step above 1. If you simulate
  again, its last digits, and those of summaries and differences based on it, can differ from
  results you saved before. The simulated histories stay the same.
- A scenario with `bypass` but no `eligible_fraction` bypasses nothing, so every review takes
  place as without a bypass. `simulate` and the report now say this and name the scenarios. The
  file stays valid and its results do not change. **If you concluded from such a run that a
  bypass changes nothing**, set `eligible_fraction` and simulate again. A report that `report`
  writes for results you saved earlier has the message too. See
  [choose when work is reviewed](docs/configuration.md#choose-when-work-is-reviewed).
- `collect` and `scripts/run_live_workflow.py` now say when `GITHUB_TOKEN` holds a space, a line break or
  another character that is not allowed, and how to correct it. The script now exits 2 instead of 3 for such a
  token and creates nothing, so you can repeat the same command. See [access](docs/cohort-collection.md#access).

## [0.1.1] - 2026-10-31

First PyPI release. Version 0.1.0 was published on GitHub and TestPyPI only.

### Changed

- Start from package installation and an offline demo without cloning the
  repository. The PyPI README now links directly to versioned guides and
  examples, separates developer setup, and keeps unverified live-data behavior
  explicit.

### Fixed

- The collection date-window example now uses the supported `--end` option
  with a timezone-aware timestamp.

## [0.1.0] - 2026-10-31

Initial release of the offline-first scenario explorer.

### Added

- Run an offline synthetic demo to explore pull-request review workflows
  without GitHub access or an LLM.
- Compare reproducible scenarios for arrival volume, AI-origin work, reviewer
  schedules, absences, and hypothetical review bypass. Model revision loops,
  verification, and abandonment separately from active review effort.
- Collect GitHub review history read-only with resumable collection, then
  inspect data coverage and missingness before using it. Stored projections
  exclude bodies, patches, tokens, and email addresses; AI origin is never
  inferred from account type.
- Build and calibrate empirical models through the Python API, with explicit
  effort assumptions and parameter provenance. A [local authorized workflow](docs/live-workflow.md)
  documents collection through persisted simulation and reports blocked results
  when evidence is incomplete.
- Run saved models with `simulate`, check held-out evidence with `validate`,
  and generate Markdown reports from saved artifacts with `report`, without
  rerunning simulations. Reports show queueing, review latency, throughput,
  uncertainty, and fit diagnostics; truncated runs disable policy ranking.
- Automate workflows with JSON Lines console output (`--json`), stable exit
  codes, and configuration JSON Schema export (`schema`).

### Fixed

- Held-out validation measures first completed review decisions, not review
  starts; unfinished reviews provide no completion evidence. The elapsed-delay
  benchmark excludes completions at or after the replay end, matching FIFO's
  half-open horizon. Operational review-start latency is unchanged.
- Persisted simulation accepts valid calibrations with no descriptive review
  or merge observations while keeping active-effort inputs strictly validated.
- Invalid duration kinds, excessively nested inputs, and unrepresentable
  simulation dates return exit 2, including structured diagnostics under
  `--json`, without replacing an existing simulation bundle. Representable
  boundary dates no longer fail on unused calendar iteration dates.

### Limitations

- **Live GitHub integration has not been run.** No authorized dataset was
  collected, so live collection, real-team calibration, and real-data
  validation remain unverified. Demo results are synthetic, not measured team
  behavior.
- Scenario comparisons do not establish productivity gains, defect or security
  risk, or the safety of review bypass. See [model limitations](docs/limitations.md)
  for interpretation guidance and unsupported workflows.
- [Performance measurements](docs/performance.md) cover one synthetic workload
  on one machine, not a general runtime or scalability guarantee.

[Unreleased]: https://github.com/fmueller/merge-carlo/compare/v0.1.1...HEAD
[0.1.1]: https://github.com/fmueller/merge-carlo/releases/tag/v0.1.1
[0.1.0]: https://github.com/fmueller/merge-carlo/releases/tag/v0.1.0
