---
id: T-145-run-without-a-system-time-zone-database
title: Run without a system time-zone database
status: completed
priority: medium
spec_ref: specs/v0.2.0.md#goals
dependencies: []
updated_at: "2026-12-28T07:35:13Z"
---

# T-145-run-without-a-system-time-zone-database Run without a system time-zone database

## Description

Python reads time zones from the operating system, or from the package `tzdata` if the system has none. merge-carlo does not require that package. Where the system has no database, as with Python on Windows and in some minimal containers, `demo` fails with "unknown timezone: UTC" and `simulate` calls a valid scenario file invalid. The README promises an offline demo after installation alone, and the package declares that it does not depend on the operating system. The fault is also in 0.1.1.

To reproduce: `PYTHONTZPATH= merge-carlo demo --out d --replications 2`, in an environment without `tzdata`.

## Acceptance

- After a clean installation of the wheel, the demo and a scenario with a named time zone run where the system has no database.
- Results on systems with a database do not change.
- A name that is unknown everywhere is still refused.
- The pages about calendars and limitations say where time-zone rules come from.

## Verification Notes

- Install the wheel into a clean environment and run it with an empty `PYTHONTZPATH`.
- Real Windows is not available. Say so instead of claiming it.

## Main code

`pyproject.toml` and `uv.lock`. A required `tzdata` is the obvious fix: an implemented requirement needs it.

## Implementation Notes

- Found by round 1 of the synthetic end-to-end QA of v0.2.0 on 2026-12-28, at commit `ab8fc9f`, and reproduced by the outer loop.
- 2026-12-28T07:35:13Z: verification pass
