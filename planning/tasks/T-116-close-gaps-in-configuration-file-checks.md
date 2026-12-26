---
id: T-116-close-gaps-in-configuration-file-checks
title: Close gaps in configuration file checks
status: todo
priority: low
spec_ref: specs/v0.2.0.md#review-workload-sensitivity
dependencies:
    - T-098-reject-duplicate-keys-and-oversized-configuration
updated_at: "2026-12-26T00:29:00Z"
---

# T-116-close-gaps-in-configuration-file-checks Close gaps in configuration file checks

## Description

The end-to-end check of T-098 found no lost or changed value in accepted files. It found one way in which aliases still multiply memory, and gaps in messages, documentation and tests.

## Acceptance

- Reusing one long text through YAML aliases cannot multiply memory or saved file size far beyond the file's size. The limit is documented, stays far above normal use and follows point 4 of "When a file version changes" in `docs/configuration.md`.
- `docs/configuration.md` gives measured costs for the slowest and largest files known, or says that its figures are examples. That includes 20 pull requests that reach the bound through review visits.
- `docs/configuration.md` names every limit of the loader, including 100 keys per block, or points to the exported schema for those that the schema holds.
- The exported schema states the limit of 100,000 values for an empirical `active_service.seconds`, which the loader already applies.
- A `root_seed` too long to be written as a decimal number is refused with a message that names the file and the key. An empty key gets a message that says so.
- Tests fail when the number check on the `end` of an absence is removed, when `check_duty` ignores the absences of a scenario, when a merge treats `5` and `'5'` as the same value, when the limit on copied merges is removed, and when 101 keys in a block are accepted.
- Accepted files keep their results.

## Verification Notes

- A 547 KB scenario file has one window name of 500,000 characters and 990 calendars that share it through `windows: *w`. It loads, writes a `resolved-scenarios.json` of 495 MB and peaks at 1,015 MiB. With six scenarios that reuse the calendars, it ended in a `MemoryError` traceback under a limit of 2.6 GB. With a name of 5 characters it needs 93 MiB. `75528b4` behaves the same.
- On the check's machine, a 960 to 990 KB file without aliases took 13 to 14 s and up to 636 MiB, another of 975 KB took 19 s, and 20 pull requests at the bound took 53 s through review visits. The docs say 9 s, 328 MiB and 19 s.

## Main code

`_Loader` and `_load_config` in `src/merge_carlo/configuration.py`, `docs/configuration.md`.

## Implementation Notes

- The current code is correct at each named test gap.
- `_expand` counts a text as one value, whatever its length.
- Open question to the maintainer, asked on 2026-12-26: several mappings after `<<` that set one key. T-098 refuses them if the values differ. v0.1.1 with its locked PyYAML 6.0.3 accepts them and the first one wins, as YAML defines; PyYAML 6.0.4 lets the last one win. Do not change this before the answer is recorded here.
- T-098 also refuses these files that v0.1.1 accepted: equal lists or mappings from two merged blocks, equal numbers in different spellings such as `0` and `0.0`, and a block that merges itself.
