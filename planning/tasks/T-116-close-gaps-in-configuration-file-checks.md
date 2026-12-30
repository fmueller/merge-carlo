---
id: T-116-close-gaps-in-configuration-file-checks
title: Close gaps in configuration file checks
status: completed
priority: low
spec_ref: specs/v0.2.0.md#review-workload-sensitivity
dependencies:
    - T-098-reject-duplicate-keys-and-oversized-configuration
updated_at: "2026-12-27T12:04:13Z"
---

# T-116-close-gaps-in-configuration-file-checks Close gaps in configuration file checks

## Description

The end-to-end check of T-098 found no lost or changed value in accepted files. It found one way in which aliases still multiply memory, and gaps in messages, documentation and tests.

## Acceptance

- Reusing one long text through YAML aliases cannot multiply memory or saved file size far beyond the file's size. The limit is documented, stays far above normal use and follows point 4 of "When a file version changes" in `docs/configuration.md`.
- `docs/configuration.md` gives measured costs for the slowest and largest files known, or says that its figures are examples. That includes 20 pull requests that reach the bound through review visits.
- `docs/configuration.md` names every limit of the loader, including 100 keys per block, or points to the exported schema for those that the schema holds.
- The exported schema states the limit of 100,000 values for an empirical `active_service.seconds`, which the loader already applies.
- When several blocks after `<<` set one key to different values, the first block wins, with every PyYAML version that the
  project allows. Files that v0.1.1 accepted for this reason load again with the same meaning. A key beside `<<` still wins
  over all of them.
- Three rare forms that v0.1.1 accepted stay refused: a `!!binary` duty time, extra keys in `!!str {=: ...}`, and a merged
  block that is replaced although it has a key that is not text or more than 100 keys. Point 4 of "When a file version
  changes" in `docs/configuration.md` names this exception.
- Duty times with more than six decimals stay valid, and the extra digits are ignored. A test pins this.
- `docs/configuration.md`, the exported schema and `CHANGELOG.md` no longer say that conflicting merged blocks are refused.
- A `root_seed` too long to be written as a decimal number is refused with a message that names the file and the key. An empty key gets a message that says so.
- Tests fail when the number check on the `end` of an absence is removed, when `check_duty` ignores the absences of a scenario, when a merge treats `5` and `'5'` as the same value, when the limit on copied merges is removed, and when 101 keys in a block are accepted.
- Accepted files keep their results.

## Verification Notes

- A 547 KB scenario file has one window name of 500,000 characters and 990 calendars that share it through `windows: *w`. It loads, writes a `resolved-scenarios.json` of 495 MB and peaks at 1,015 MiB. With six scenarios that reuse the calendars, it ended in a `MemoryError` traceback under a limit of 2.6 GB. With a name of 5 characters it needs 93 MiB. `998a4e5` behaves the same.
- On the check's machine, a 960 to 990 KB file without aliases took 13 to 14 s and up to 636 MiB, another of 975 KB took 19 s, and 20 pull requests at the bound took 53 s through review visits. The docs say 9 s, 328 MiB and 19 s.
- After the change, the 547 KB file is refused in 0.3 s with 60 MiB. The largest files below the limit saved a `resolved-scenarios.json` of 53 MB and needed 465 MiB. A 982 KB file without aliases still loads in 11 to 13 s.
- A file that reused long names in `comparisons` wrote a `paired-deltas.jsonl` of 2.7 GB, because each replication repeats them. With the limit of 1,000 characters, long names double that file, and before it was seven times as large.
- Random files with merges give the same values and key order as PyYAML 6.0.3 with its own loader, or are refused as point 4 of "When a file version changes" says. The result is the same with PyYAML 6.0.3 and 6.0.4.
- Every file that the shipped examples write is byte-identical to the one from `355e75b`.

## Main code

`_Loader` and `_load_config` in `src/merge_carlo/configuration.py`, `docs/configuration.md`.

## Implementation Notes

- The current code is correct at each named test gap.
- Before this task, `_expand` counted a text as one value, whatever its length.
- Decided by the maintainer on 2026-12-26: among several mappings after `<<` that set one key, the first one wins. T-098 refuses them if the values differ. v0.1.1 with its locked PyYAML 6.0.3 lets the first one win, as YAML defines, while PyYAML 6.0.4 lets the last one win.
- Decided by the maintainer on 2026-12-26: duty times with more than six decimals stay valid, with the extra digits ignored.
- T-098 also refuses these files that v0.1.1 accepted, which the first decision settles where it applies: equal lists or mappings from two merged blocks, equal numbers in different spellings such as `0` and `0.0`, and a block that merges itself.
- Texts count by their length in the saved JSON toward the limit of 3,000,000 values: up to 100 characters as one value, and four further characters as one more.
- Names have at most 1,000 characters, in the loader and the schema.
- Two more forms that v0.1.1 accepted stay refused, because their meaning would depend on the order in which PyYAML builds blocks or because they hold themselves: a block that has a block around it as a value or merges it there, and an alias that repeats a block which merges a block around it. A merged `!!set` of numbers with `true` beside `1` is refused as well, depending on their order.
- The limit on names and the additional refused forms were chosen while implementing this task. The maintainer accepted both on 2026-12-27.
- 2026-12-27T12:04:13Z: verification pass
