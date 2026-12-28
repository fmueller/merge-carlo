---
id: T-092-align-public-documentation-with-v0-2-0
title: Align public documentation with v0.2.0
status: todo
priority: low
spec_ref: specs/v0.2.0.md#goals
dependencies:
    - T-033-dataclass-mutation-coverage
    - T-048-prepare-end-to-end-held-out-validation
    - T-071-calibrate-a-collected-dataset-from-the-command
    - T-074-compare-added-arrivals-with-changed-effort-per
    - T-077-collect-merge-queue-history-read-only
    - T-081-compare-trunk-based-integration-scenarios-in-saved
    - T-083-describe-quality-signals-by-evidence-tier
    - T-091-integrate-batches-through-the-merge-queue-gate
    - T-087-calibrate-pipeline-timing-from-collected
    - T-084-retain-dismissed-review-decisions
    - T-095-build-features-in-linear-time
    - T-096-keep-reviews-observed-after-the-cutoff
    - T-097-make-the-documented-calibration-path-work
    - T-098-reject-duplicate-keys-and-oversized-configuration
    - T-099-name-reversals-for-measures-other-than-merges
    - T-100-exclude-weeks-after-collection
    - T-101-stamp-pull-request-lists-before-fetching
    - T-104-clarify-review-clock-tables
    - T-103-bound-weekly-mutation-runtime
    - T-105-refuse-evidence-without-usable-training
    - T-106-set-summary-size-cap
    - T-107-keep-review-service-from-failing-on-rounding
    - T-108-stop-queue-property-tests-timing-out
    - T-109-say-what-an-incomplete-collection-is-missing
    - T-110-save-review-queue-length-of-batch-runs
    - T-111-say-what-favors-batches-in-reports
    - T-112-say-when-a-bypass-has-no-eligible-work
    - T-113-keep-integration-results-at-the-deployment-limit
    - T-114-warn-about-reviewers-missing-from-dataset
    - T-115-ignore-pipeline-times-in-held-out-validation
    - T-116-close-gaps-in-configuration-file-checks
    - T-117-finish-weekly-mutation-run
    - T-118-resume-finished-live-workflow
    - T-119-retry-responses-that-break-off
    - T-120-leave-later-reopened-work-out-of-validation
    - T-121-fail-mutation-run-on-crashed-mutants
    - T-122-tell-ci-checks-apart
    - T-123-read-attempt-numbers-of-repeated-workflow-runs
    - T-124-explain-unreadable-development-datasets
    - T-125-say-to-upgrade-for-newer-datasets
    - T-126-count-retries-after-failed-deployments
    - T-127-keep-replication-values-in-less-memory
    - T-128-keep-review-utilization-at-or-below-one
    - T-129-stop-hung-build
    - T-130-readable-errors-for-odd-names-and-tags
    - T-131-honor-rate-limit-after-last-retry
    - T-132-refuse-stale-default-scenarios
    - T-133-say-which-permission-is-missing
    - T-134-say-when-the-token-is-malformed
    - T-135-stop-a-collection-that-github-keeps-refusing
    - T-136-keep-rate-limit-wait-between-repositories
    - T-137-keep-tests-off-the-network
    - T-138-say-how-to-continue-an-unreturned-repository
updated_at: "2026-12-23T20:29:44Z"
---

# T-092-align-public-documentation-with-v0-2-0 Align public documentation with v0.2.0

## Description

Compare the README, CHANGELOG.md, AGENTS.md, CONTRIBUTING.md, `docs/` and `examples/` with everything v0.2.0 adds, and correct what is outdated. Every other v0.2.0 task comes first, except T-036 and T-102, which wait for upstream releases.

## Acceptance

- Every new command, option, scenario field and artifact is documented, and every documented command runs as written.
- `docs/limitations.md` and `docs/implementation-status.md` match the implemented model, including trunk breakage, remediation and every excluded item.
- Statements that are no longer true, such as calibration having no CLI command, are gone. Release history and published version claims stay as they are.
- Each acceptance point in the spec maps to a task and its evidence. A missing one is filed as a task, not described as done.
- No version bump, tag, upload or release.

## Verification Notes

- Run the documented offline commands from a clean environment and inspect the packaged README.

## Implementation Notes

- `model-card.json` marks an override field `default` when it takes the shared value, even if the user's file declares that
  shared value under `loops`. The end-to-end check of T-073 read this as a built-in default. Explain it where the
  documentation describes provenance.
- The review of T-091 found two older sentences in `docs/limitations.md` to correct. "Friction measures" says that a zero means it
  could have happened, which is false for a declared probability of zero. "Merge queue" says that members that passed in one
  build merge together, but an earlier ejection can make them build again first.
- The report of T-134 found that `docs/github-transport.md` still says that there is no ingestion CLI yet.
