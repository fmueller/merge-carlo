---
id: T-144-check-attribution-files-like-other-yaml
title: Check attribution files like other YAML files
status: completed
priority: medium
spec_ref: specs/v0.2.0.md#calibration-command
dependencies: []
updated_at: "2026-12-28T06:45:20Z"
---

# T-144-check-attribution-files-like-other-yaml Check attribution files like other YAML files

## Description

`AttributionConfig.from_yaml` uses plain `yaml.safe_load`, while the other configuration files go through the checked loader in `configuration.py`. Two faults follow, both also in 0.1.1:

- A key set twice keeps only the last value. With `actor_origins:` written twice, the first list of declared origins is dropped without a message, its pull requests become `unknown`, and simulated numbers change. The documentation says that a key must be written once at every level.
- Odd YAML ends in a traceback and exit code 1 instead of 2: `readiness_policy: !!bool maybe` (`KeyError`), `!!timestamp soon` (`AttributeError`), `!!int ""` (`IndexError`), and 3,000 nested lists (`RecursionError`). The nested file also stops `scripts/run_live_workflow.py`.

## Acceptance

- An attribution file is refused in the cases above, by `collect` and by the live script, with exit code 2 and without a traceback.
- The message names the file, and the repeated key and its lines where there is one. It does not print other content of the file.
- Valid files give the same declarations as before. An empty file still means the defaults.
- The documentation says that these rules cover this file, and what a user of 0.1.1 may have to change.

## Verification Notes

- Run `collect` with a mocked GitHub for each case and check that no request is sent.

## Main code

`src/merge_carlo/attribution.py`, and the loader at the end of `src/merge_carlo/configuration.py`.

## Implementation Notes

- Found by round 1 of the synthetic end-to-end QA of v0.2.0 on 2026-12-28, at commit `ab8fc9f`, and reproduced by the outer loop.
- 2026-12-28T06:45:20Z: verification pass
