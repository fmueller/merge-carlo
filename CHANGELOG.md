# Changelog

Notable user-facing changes are recorded here using
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.2.0] - 2026-12-31

### Added

- Test how much a result depends on its assumptions: `simulate --assumptions` runs every named
  set of a file on the same pull requests and random draws. The report shows each set, names each
  measure whose direction reverses between sets, and says which inputs to measure first. The
  file's effort replaces the model's for every origin. See
  [named assumption sets](docs/configuration.md#simulate-named-assumption-sets).
- Assume different review effort or rework for human, AI, non-AI automation or unknown work with
  `origin_overrides` in an assumption set. Origins are never inferred, and fields you leave out
  keep the shared values. See
  [overrides by origin](docs/configuration.md#override-assumptions-by-declared-origin).
- Choose which runs are compared: a `comparisons` list in a scenario file pairs any two runs,
  across scenarios or assumption sets. It also shows differences in measures other than merges,
  and says why a pair is undefined. See
  [compare chosen runs](docs/configuration.md#compare-chosen-runs).
- See where simulated review time goes. The report splits the time to merge at the first review
  start, and lists checks, queue waits, active review, repeat visits and author response
  separately. It also shows open work, a work balance, demanded and received review service, and
  the merge difference per added pull request. Time after the review start is not review effort.
  Measures that a v0.1.1 bundle did not save show `not_recorded`. See
  [review clocks and open work](docs/limitations.md#review-clocks-and-open-work) and
  [added demand and changed effort](docs/configuration.md#cross-added-demand-with-changed-effort).
- Simulate a merge queue between approval and merge: `merge_queue` in a scenario declares group
  sizes, parallel speculative builds, failures, conflicts, flaky builds and how failing members
  are found. The report shows time in the queue, builds per merge, ejections by reason and entries
  left at the end. Trunk breakage is not modeled, so no comparison shows the main benefit of a
  queue. Start from [`examples/merge-queue.yaml`](examples/merge-queue.yaml); see
  [add a merge queue](docs/configuration.md#add-a-merge-queue).
- Compare how the same work reaches trunk: `integration` in a scenario groups arrivals into
  batches by count, age or cadence, for short-lived or long-lived pull requests or directly to
  trunk. Human review comes before integration, after it, or not at all, and batches can go through
  a merge queue. One table shows what each scenario costs, including unreviewed work, and names no
  winner. The policy names change nothing by themselves; the batching and review you declare do.
  Some rules of the model favor batches over single pull requests, and the report says which.
  Trunk breakage and the work after a finding are not modeled. See
  [integration policies](docs/configuration.md#compare-integration-policies),
  [when work is reviewed](docs/configuration.md#choose-when-work-is-reviewed) and
  [batches in a merge queue](docs/configuration.md#put-batches-through-a-merge-queue).
- Follow integrated work to production: `pipeline` beside `integration` declares when deployments
  start, how long they take, how often they fail and how long a failure blocks the next one. The
  report shows deployed and undeployed work, the time to deployment, failed runs and blocked time.
  No speed or failure rate is built in. A replication that reaches `max_deployment_attempts` lacks
  only its deployment measures and is counted, because the values that remain can look better than
  they are. Rollback, runner capacity and feature activation are not modeled. See
  [add a deployment pipeline](docs/configuration.md#add-a-deployment-pipeline).
- Add flaky verification and merge conflicts to batches: each value in `friction` can be fixed or
  a curve over branch age, batch size or the batches integrated in between. No value or relationship
  is built in, and the report says how often a value was extrapolated beyond its curve. See
  [verification retries and conflicts](docs/configuration.md#add-verification-retries-and-conflicts).
- Calibrate a collected dataset offline with `merge-carlo calibrate`, without writing Python.
  Coverage, active review effort and human reviewers stay explicit inputs, and the command says how
  many declared reviewers submitted no review. `inspect` now shows the dataset content hash that
  the coverage needs, and selects one of several extractions with `--extraction`. A
  [step-by-step guide](docs/calibration.md#from-a-collected-dataset-to-a-report) leads from a
  dataset to a report, with an example of every input file.
- Prepare held-out validation from a collected dataset with `merge-carlo prepare-validation`. It
  splits at an explicit cutoff, calibrates only on history dated before it, and writes evidence for
  `validate`. Pull requests it cannot replay are counted, and `validate` withholds a verdict when
  they exceed a fifth of the validation interval. If the evidence would be too large for `validate`,
  the command writes nothing and says to collect a shorter interval. `report` accepts the validation
  only for results of the prepared model. A result remains historical and descriptive. See
  [validation](docs/validation.md#prepare-evidence-from-a-collected-dataset).
- Collect more history when you ask for it. Missing data is unavailable, never a success or "none",
  and does not change the exit code. Repeat the options with `--resume`, or the stored data is
  removed. No model parameter uses CI checks or merge queue history.
  - `collect --ci-checks` reads the check runs and commit statuses of each pull request's head
    commit. Check names are stored only as codes. See [CI checks](docs/cohort-collection.md#ci-checks).
  - `collect --merge-queue` reads when pull requests entered and left GitHub's merge queue, its
    current settings, and the checks of merge groups. This needs a token. See
    [merge queue history](docs/cohort-collection.md#merge-queue-history).
  - `collect --delivery-history` reads deployments and changes of the default branch. Declare each
    production environment with `--production-environment`. GitHub deletes earlier deployment
    statuses after 90 days, so collect in time. See
    [delivery history](docs/cohort-collection.md#delivery-history).
- Use observed deployment times in a simulation: `calibrate` and `prepare-validation` measure how
  long successful production deployments ran, and `duration_seconds: calibrated` in a `pipeline`
  uses them. If the history does not allow it, the model gives the reason instead of a value.
  Everything else in the pipeline stays your declaration. See
  [deployment pipeline](docs/calibration.md#deployment-pipeline).
- Describe quality signals with `inspect --quality-signals`: list static-analysis findings,
  confirmed defects, production incidents, reverts and remediation changes in a file, and the
  report shows each kind on its own beside failed CI checks. Nothing is turned into a defect, a
  rate or a ranking, and a kind without evidence is unavailable, not zero. See
  [quality signals](docs/quality-signals.md).
- See what an incomplete collection is missing and what to do. `collect` and `inspect` name up to
  20 affected parts with their reasons, tell a rejected token from denied access, and name the
  permissions that each part needs. They suggest `--resume` only where a new attempt can help. If an
  existing dataset is incomplete with the reason `invalid_payload`, repeat `collect` with `--resume`
  once. See [incomplete collections](docs/cohort-collection.md#when-a-collection-is-incomplete) and
  [access](docs/cohort-collection.md#access).

### Changed

- merge-carlo now describes itself as a simulator for software delivery, from a finished change to
  production, because it covers more than review. Planning and coding are still not simulated.
- `simulate` refuses a run before it starts when its saved summary could become too large to read.
  A baseline and 1,000 scenarios still fit with one assumption set, 10-character names and 1,000
  replications. Several sets or longer names lower that number, and memory or the limit on
  simulation work can too. `report` now reads a `summary.json` of up to 96 MiB instead of 16 MiB.
  See [summary size limit](docs/artifacts.md#summary-size-limit).
- The scenario `extended-duty` in `examples/scenarios.yaml` is now `short-duty`, because it shortens
  duty. Its results are the same, and your own copy keeps working. The demo's `extended-duty` does
  extend duty and keeps its name.
- With `--json`, `collect`, `inspect` and `simulate` can print several objects, one per line. If you
  parse their output, read it line by line.
- The message about an invalid scenario or assumption file now names the file and its first problem.
  Before, it said only "invalid configuration".
- Scenario and assumption files that would lose a value, never finish or fail later are now refused.
  If yours is, change it as the message says. See
  [how a file is checked](docs/configuration.md#how-a-file-is-checked).
  - A key set twice in the same block: join both or delete one. Before, the last one won.
  - Two `<<` in one block: write one list, as in `<<: [*first, *second]`. If several blocks in
    it set the same key, the first one wins with every supported PyYAML version.
  - A quoted number, `yes` or `1e3` as a number in an assumption file: write the plain number, as the
    exported schema already required. In a scenario file, this now also holds for `eligible_fraction`
    and `audit_fraction` in `bypass`, `fraction` with `replacement_ai`, and `fixed_horizon_seconds`. Before,
    `eligible_fraction: yes` meant `1`, so every pull request skipped review unless it was audited. Write
    `1` if you meant that. The same holds for `trace_replications`: write `[1]`, not `[yes]` or `["1"]`.
  - Effort that overflows with its multiplier, or more than 100,000 empirical values: write smaller
    values or a shorter list. `calibrate` refuses these too.
  - `max_review_visits` or `max_verification_attempts` above 10,000: write `10000`.
  - Aliases that expand a file to more than 3,000,000 keys and values: shorten the repeated
    list or text, or split the file. A text of more than 100 characters counts as several values.
  - A name of more than 1,000 characters: write a shorter one.
  - A whole number of more than 4,300 digits, such as a `root_seed`: write a shorter one.
  - `start` or `end` of an absence given as a number: write a date and time.
  - A duty time with a comma, such as `"10:00:00,5"`: write a point.
  - A base-60 number, such as `1:30`, of more than 10,000 characters: write the plain number.
  - Some rare YAML forms, listed in
    [when a file version changes](docs/configuration.md#when-a-file-version-changes).
- The file for `collect --attribution-config` is now checked like the other YAML files. A key set
  twice, such as a second `actor_origins:`, is refused: join both or delete one. Before, the first
  list was dropped without a message, so its pull requests became `unknown`. If your file has two,
  correct it and repeat `collect` with `--resume`. Two `<<` in one block are refused as well. Write
  one list, and if its blocks set the same key, write that key beside `<<` with the value you want:
  the first block wins now, but which one won before depended on the PyYAML version. Messages now
  name the file and the problem, also for values that ended in a traceback, but no account ID. See
  [the attribution file](docs/cohort-collection.md#the-attribution-file).
- The live workflow script refuses an `--assumptions` file that sets a key twice in one object, such
  as `human`: delete one. Before, it used only the last value, without a message, so check which value
  you meant and repeat the run if it was the other one. A deeply nested `--assumptions` or
  `--human-reviewers` file no longer ends in a traceback. The new commands `calibrate` and
  `prepare-validation` check their JSON files in the same way. See
  [the input files](docs/calibration.md#prepare-the-input-files).
- **The live workflow script refuses a `--human-reviewer` or `--human-reviewers` entry that is not a
  pseudonym**, such as a GitHub login, with exit code 2 and without repeating it. Before, the entry had no
  effect and was saved in `inputs/human-reviewers.json`. If you passed a login, delete it from the outputs
  you keep, and repeat the run with the pseudonym. The script now also prints for each repository how many
  declared reviewers submitted no review, unless its collection is incomplete. See
  [the live workflow](docs/live-workflow.md).
- `validate` refuses evidence that sets a key twice in one object, such as `thresholds`: delete one.
  Before, it used only the last value, without a message. This can affect a file that you wrote by hand,
  so check which value you meant and validate again if it was the other one. See
  [the evidence contract](docs/validation.md#evidence-contract).
- A local time that a clock change skips or repeats is refused before the first run. The
  message names the duty calendar and reviewer, or the scenario with its pipeline.
- **`simulate --overwrite` now replaces only an experiment bundle**, also one from 0.1.1. Before, it
  deleted any directory that you named, with everything in it. Now it refuses a directory that holds
  anything else or only part of a bundle, so move files that you added to a bundle elsewhere first.
  The same check protects files that appear while `simulate`, `demo` or `write_experiment` runs.
  See [publication](docs/artifacts.md#publication).
- `report` refuses results whose `resolved-scenarios.json` is damaged and names that file. Results
  without the file still give a report.
- `build_features` in the Python API takes much less time on datasets with thousands of
  pull requests.

### Fixed

- Editors and checks that use the schemas from `merge-carlo schema` now find more mistakes before a
  run: an abandonment time in `elapsed_seconds` of zero or less, a negative index in
  `trace_replications`, a scenario named `baseline`, an empty `friction: {}`, a probability above 1 in
  a response curve, a `holdout_status` other than `pass`, and a UTC offset in `observation_start`.
  Files that merge-carlo accepts are not affected. Export the schemas again to get these checks. The
  configuration guide lists
  [the limits that the schemas do not hold](docs/configuration.md#limits-on-attempts-and-aliases).
- Editors that check the exported scenario schema no longer mark valid local times, such as
  `"09:00:00"` in a duty window, as errors. The schema asked for a UTC offset, which duty windows,
  pipeline times and `observation_start` must not have and absences may leave out. Export the schemas
  again to get this. What merge-carlo accepts is unchanged.
- merge-carlo now runs where the operating system has no time-zone database, such as Windows and
  some minimal containers. Before, `demo` stopped with `unknown timezone: UTC`, and `simulate`
  refused valid scenario files. The package `tzdata` is now installed with it and supplies only
  zones that the system does not have, so results on other systems stay the same. It was not
  tested on Windows. See
  [where time-zone rules come from](docs/calendars.md#where-time-zone-rules-come-from).
- **`report --overwrite` into a bundle no longer touches your own files there.** Before, it copied the
  whole bundle: a link became a copy of its target, a dangling link stopped the command, and a file
  added meanwhile could be lost. Ctrl+C at the wrong moment could delete the whole bundle. Now only
  `report.md` and `manifest.json` change. If one of them is a link, put a regular file there. See
  [rendering a report into its bundle](docs/artifacts.md#rendering-a-report-into-its-bundle).
- **`report --overwrite` no longer writes the report over its input files.** If `--out` leads to the
  `--validation` file, or to a file of the results bundle other than `report.md`, the command refuses,
  also through a link, and also if that bundle file is missing. Before, it wrote the report over the
  file. If this happened to you, run `simulate --overwrite` again, or `validate` into a new directory.
  See [where report can write](docs/artifacts.md#where-report-can-write).
- `report` refuses a named pipe in place of a results file instead of waiting forever.
- The message of `report` about a damaged `summary.json` is now one line that names the file and never
  repeats its content. Before, it showed unknown keys and refused values. In the Python API, `render_report`
  now raises a plain `ValueError` for such a file: if you catch Pydantic's `ValidationError`, catch
  `ValueError` instead. See [experiment artifacts](docs/artifacts.md#experiment-artifacts).
- `report` and `simulate` now say which file is invalid if `manifest.json`, `validation.json` or `model.json`
  holds a number of more than 4,300 digits.
- `calibrate`, `prepare-validation`, `simulate` and the live workflow script now name an unknown time
  zone when they refuse it.
- Calibrating a dataset collected after the training cutoff now uses its dated history from before
  the cutoff instead of finding no pull requests, and states this in its outputs. It fails without
  writing a model when no pull request is usable. This also holds for the Python API and the live
  workflow script. See
  [datasets collected after the cutoff](docs/feature-builder.md#datasets-collected-after-the-cutoff).
- Calibration no longer counts weeks that ended after the pull requests were collected. Their later
  arrivals were missing, which usually lowered the arrival rate and could hide
  `insufficient_complete_weeks`. **Calibrate again if your cutoff was later than the collection**:
  arrival rates can change, and evidence flags can appear. If no complete week is left, calibration
  now fails and says what to do. See
  [complete training weeks](docs/feature-builder.md#complete-training-weeks).
- Calibration no longer writes a model that `simulate` then refuses because it is too large, such as
  one with more than 100,000 reviewed pull requests. It writes nothing, names the limit and says what
  to change: choose an earlier cutoff or collect a shorter interval. This also holds for
  `prepare-validation`, the Python API and the live workflow script. See
  [size limits of a model](docs/calibration.md#size-limits-of-a-model).
- `collect` no longer lets a pull request that merged while the list was being read count as not
  merged. **Collect again if a training week, the validation interval or an outcome horizon you rely
  on ended while `collect` was running.** Existing datasets stay readable with the same results.
  Version 0.1.1 cannot read newly collected datasets. See
  [observation times](docs/cohort-collection.md#observation-times).
- Calibration now counts a dismissed review at its submission time instead of skipping to a later
  review, and a dismissal after the training cutoff no longer changes the fitted model. Repeat
  `collect` with `--resume` to add what a dismissed review had decided to an existing dataset. See
  [dismissed reviews](docs/feature-builder.md#dismissed-reviews).
- `collect` now records conversions to draft, which it dropped silently before. Collect again to add
  them to an existing dataset.
- A calibration coverage record may no longer carry an email address or a line break as its
  repository, or an unknown lifecycle exclusion, because the model card repeats them.
- `collect` handles lost connections and rate limits better. It repeats a request whose answer breaks
  off, waits as long as GitHub asks before its next request, and stops early when a rate limit ends
  three parts in a row. It then saves what it has and says how many parts it left out. See
  [when GitHub keeps refusing](docs/cohort-collection.md#when-github-keeps-refusing).
- `collect` and the live workflow script say when `GITHUB_TOKEN` holds a space, a line break or
  another character that is not allowed, and how to correct it. The script then exits 2 instead of 3
  and creates nothing. See [access](docs/cohort-collection.md#access).
- `collect`, `inspect` and `validate` now say what stopped them, such as an `--out` that is not empty, a
  date without a UTC offset or a file that `--resume` cannot accept, instead of one sentence for every
  cause.
- **`collect` now exits 3 instead of 2** when the disk is full, when it has no access to the dataset or
  another program is using it, when it cannot create the workspace directory, and when GitHub sends an
  invalid repository ID. You can still continue a stored extraction with `--resume`. See
  [when the dataset cannot be stored](docs/cohort-collection.md#when-the-dataset-cannot-be-stored).
- After a full disk or Ctrl+C stopped a first `collect` before it stored anything, you can repeat the same
  command. Before, an empty `dataset.sqlite` or an unfinished workspace could stay and had to be deleted by
  hand. If two first runs use the same `--out` at once, the second now stops instead of sharing the dataset.
  Before, one could delete the dataset of the other. See
  [when the dataset cannot be stored](docs/cohort-collection.md#when-the-dataset-cannot-be-stored).
- A damaged dataset no longer ends a command in a traceback or in a message that quotes it, and the messages
  name most damage as such. `inspect`, `calibrate` and `prepare-validation` also say if the
  dataset does not exist or if a local problem prevents reading it. **`collect --resume` now checks the stored
  dataset before the first request and refuses a damaged one unchanged.** Before, it could replace damaged
  records without a word, or change the file and then fail. It now also refuses a dataset of more than 1 GB or
  1,000,000 records, as the other commands do. The live workflow script does the same with `--resume`, for each
  repository. See
  [when the dataset cannot be stored](docs/cohort-collection.md#when-the-dataset-cannot-be-stored).
- **A number in place of a date and time, such as `1778500000` or `"1778500000"`, is no longer read as
  seconds since 1970.** `collect` treats such a record from GitHub as malformed and reports that part of
  the collection as incomplete. Before, it stored a time that GitHub did not state, or left out the pull
  request without a word. A dataset that you collected earlier can hold such a time; the same command
  with `--resume` replaces it, or reports the record if GitHub still sends a number. `validate --input`,
  `calibrate --coverage`, `simulate --model` and `report --validation` refuse such a number in their
  files. If you wrote one by hand, write the time with an offset, such as `2026-05-11T11:46:40Z`. Files
  that merge-carlo wrote are read as before. See
  [the evidence contract](docs/validation.md#evidence-contract).
- On Python 3.12, `collect` refuses an `--out` or `--workspace` symlink that points to itself with a message
  instead of a traceback.
- `simulate` and `prepare-validation` name the scenario and the calendar or reviewer that `execution`
  does not declare.
- The [live workflow script](docs/live-workflow.md) can continue with `--resume` after an incomplete
  collection and after a finished run. It moves the earlier model and experiment to a `replaced-1`
  directory. It refuses a `default-scenarios.yaml` made for other dates, waits between repositories
  when GitHub asks for a pause, and says how to collect a repository that GitHub did not return.
- Dates outside the years 1 to 9999 no longer end `collect`, `inspect`, `validate` or the live workflow
  script in a traceback. The exit code is 2, and except for `inspect`, the message says what to change.
  `collect` and the script refuse such options before they send a request or create anything. If only the
  dates of the pull requests rule out a horizon, the script blocks that repository and goes on with the
  next one.
  **Without `--scenarios`, the script now refuses `--horizon-days` above 1825 at once.** Before, it
  collected and calibrated, and then could not simulate. See
  [the live workflow](docs/live-workflow.md).
- A scenario with `bypass` but no `eligible_fraction` bypasses nothing. `simulate` and the report now
  say this and name the scenarios. **If you concluded from such a run that a bypass changes
  nothing**, set `eligible_fraction` and simulate again. See
  [choose when work is reviewed](docs/configuration.md#choose-when-work-is-reviewed).
- `simulate` loads a calibrated model whose history contains a review or merge in the same second as
  readiness, and no longer stops with `review service must be finite and nonnegative` when two events
  are almost at the same time.
- Simulation traces now agree with the reported merge count when fractional delays put a review
  completion at the cutoff. The review consumes service but remains unresolved.
- Review utilization of pull requests can no longer be one rounding step above 1. If you simulate
  again, its last digits, and those of values based on it, can differ from results you saved before.

### Limitations

- **The model is not validated for any team.** The one held-out validation with these commands, on the
  public repository `helm/helm`, failed four of five gates. See the
  [case study](docs/research/merge-carlo-helm-findings.md#second-exercise-with-prepare-validation).
- The optional history of `collect`, its messages about missing access and its handling of rate
  limits were tested only with synthetic GitHub answers.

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

[Unreleased]: https://github.com/fmueller/merge-carlo/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/fmueller/merge-carlo/releases/tag/v0.2.0
[0.1.1]: https://github.com/fmueller/merge-carlo/releases/tag/v0.1.1
[0.1.0]: https://github.com/fmueller/merge-carlo/releases/tag/v0.1.0
