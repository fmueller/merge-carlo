---
id: T-137-keep-tests-off-the-network
title: Keep tests from reaching the network
status: completed
priority: medium
spec_ref: specs/v0.2.0.md#mutation-discovery
dependencies: []
updated_at: "2026-12-28T00:50:54Z"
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

- **An audit hook blocks the network.** `tests/conftest.py` installs it with `sys.addaudithook` when pytest imports it. Python calls it from C, so replacing `socket.socket` or `httpx.HTTPTransport` does not avoid it, and mutmut's forked workers inherit it. The standard library is enough, and production code is unchanged.
- **Only Unix sockets may exist.** The first version blocked `connect`, `sendto` and `sendmsg`. The review found that these look up a host name before Python raises their event: a local resolver in a namespace without a network got 90 queries, as many as without a guard. Now creating any other socket is blocked, and the resolver gets none on Python 3.12, 3.13 and 3.14.
- **Loopback is blocked too.** No test needs it, and a local resolver or proxy could pass a request on.
- **The failure is pytest's own.** It is a `BaseException`, so the transport does not retry it. If code catches it anyway, or it happens in a thread, a report hook fails the test.
- `GITHUB_TOKEN` and `GH_TOKEN` are removed when `tests/conftest.py` is imported, before the test modules.
- `docs/mutation-policy.md` lists what is not blocked, above all new programs that a test starts.
- Mutants 22 and 24 of `__init__` ignore the injected transport. Without a network, in mutmut's order and with `-x`, a run took 11.2 s and 10.9 s before and 2.0 s and 1.9 s now, start included. With all 312 covering tests, mutant 22 took 15 s now; the old run was stopped after about 16 minutes and 224 tests. In the mutation run they took 0.32 s and 0.31 s.
- All 39 mutants of `__init__` ran with `--max-children 1` in a namespace without a network: 34 killed (87.2%), 5 survived, none crashed. The survivors are 6 (host in capitals), 13 (also allows an X in the API version), 15 (error text), and 25 and 26 (`trust_env=None` and `True`). 6 and 25 are equivalent.
- 2026-12-28T00:50:54Z: verification pass
