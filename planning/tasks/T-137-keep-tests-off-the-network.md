---
id: T-137-keep-tests-off-the-network
title: Keep tests from reaching the network
status: todo
priority: medium
spec_ref: specs/v0.2.0.md#mutation-discovery
dependencies: []
updated_at: "2026-12-27T23:57:02Z"
---

# T-137-keep-tests-off-the-network Keep tests from reaching the network

## Description

The tests inject a transport, so they never call GitHub. Nothing enforces this. A mutation of the line in `GitHubTransport.__init__` that chooses between the injected and the real transport makes the tests use the real one.

This happened on 2026-12-27 during the differential mutation run of T-135. The mutants 22 and 24 of `__init__` ignored the injected transport, and mutant 24 had an open connection to `api.github.com` when the run was stopped. Each ran for about 170 seconds, because the real clock and the waits of the transport apply. No `GITHUB_TOKEN` was set in that environment. Some tests set a made-up token, so GitHub may have received it. The number of requests is not known.

The weekly run mutates the same line, so it can do the same. `AGENTS.md` forbids calls to live GitHub in normal CI.

## Acceptance

- A test that tries to open a network connection fails at once with a clear message, in a plain run and in a mutation run. Tests that need a local socket, if there are any, keep working.
- The mutants of `GitHubTransport.__init__` that ignore the injected transport are killed quickly and send nothing. This is shown without a network, for example with a blocked socket.
- No test sees a real `GITHUB_TOKEN` of the environment.
- No new dependency is added unless the task records why the standard library is not enough.

## Verification Notes

- Change `transport if transport is not None` to `transport if transport is None` in a copy, on a machine without network access, and run `tests/unit/github_test.py` and `tests/unit/cohort_test.py`.

## Main code

`GitHubTransport.__init__` in `src/merge_carlo/github.py`, a shared fixture for all tests, and `docs/mutation-policy.md`.

## Implementation Notes
