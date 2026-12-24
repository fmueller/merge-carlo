---
id: T-102-adopt-mutmut-decorated-functions
title: Cover decorated functions once mutmut releases support
status: blocked
priority: low
spec_ref: specs/v0.2.0.md#mutation-discovery
dependencies: []
updated_at: "2026-12-24T07:05:43Z"
---

# T-102-adopt-mutmut-decorated-functions Cover decorated functions once mutmut releases support

## Description

mutmut 3.10.0, the latest release on 2026-12-24, skips decorated functions. boxed/mutmut#623 (merge commit `54e62695cd68137cbe96b20a29cc1eed8e2f4b39`, 2026-12-14) mutates most of them, including `@property` methods, and closes boxed/mutmut#387. It is listed under "Unreleased" in the upstream changelog. The same changelog says a mutant will run only the tests that reach its changed line, which may shorten the full gate.

Wait for a PyPI release that contains the change. `test_mutation_discovery_limitations_are_explicit` fails on every mutmut upgrade until the "Discovery limitations" section of `docs/mutation-policy.md` is rechecked, so a Dependabot upgrade will point here.

## Acceptance

- The lock uses a released mutmut version that mutates `@property` methods and Pydantic validators, with an upper bound in `pyproject.toml`.
- The discovery limitations and the note printed by `scripts/check-mutation-floor.sh` name only what that version still skips.
- The full gate has run with that version. Its scores and runtime are recorded separately from the 3.10.0 results, because the mutated code differs.
- Survivors that show a real gap get behavioral tests. The floor changes only by a maintainer decision.

## Verification Notes

- Compare the discovered functions before and after the upgrade.
- Check that Pydantic and Typer still accept the rewritten decorated functions, because both inspect signatures.

## Implementation Notes

- 2026-12-24T07:05:43Z: Needs a PyPI mutmut release containing boxed/mutmut#623; 3.10.0 is the latest and does not have it.
