---
id: T-167-keep-test-repositories-apart
title: Keep test repositories apart from the real one
status: completed
priority: high
spec_ref: specs/v0.2.0.md#mutation-discovery
dependencies:
    - T-137-keep-tests-off-the-network
updated_at: "2026-12-31T17:36:57Z"
---

# T-167-keep-test-repositories-apart Keep test repositories apart from the real one

## Description

In a second worktree, git gives its hooks a `GIT_DIR` that names the real repository. The tests of `release_test.py` and
`scripts/check-push-messages-test.sh` build repositories of their own, and their git commands followed that variable.

This happened on 2026-12-30: a push from a second worktree ran the tests in `pre-push`. They added a commit to the branch
being pushed, and set `core.bare`, `user.name` and `user.email` in the real repository. The push failed, so nothing reached
GitHub. In a normal checkout, git gives `pre-push` no `GIT_DIR`, and CI runs no hooks.

## Acceptance

- Tests and guard suites that build a repository change only that one, also when git runs them from a hook in a second worktree.
- A test fails if a test run can see `GIT_DIR` again.

## Verification Notes

- Push and commit from a second worktree of a throwaway clone, with hooks that run both suites, before and after the change.

## Implementation Notes

- `tests/conftest.py` removes every `GIT_` variable, as it does for tokens. The shell suite unsets those that
  `git rev-parse --local-env-vars` names.
- Throwaway clone, before: 8 failed tests, `core.bare=true`, another `user`, a new commit on the branch. The shell suite
  passed, but added commits, turned signing off and moved `core.hooksPath`. After: both pass, and branches, tags and
  configuration are unchanged.
- The extended test in `conftest_test.py` fails with the old `conftest.py`.
- 2026-12-31T17:36:57Z: verification pass
