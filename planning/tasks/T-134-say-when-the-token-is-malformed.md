---
id: T-134-say-when-the-token-is-malformed
title: Say when the GitHub token holds invalid characters
status: todo
priority: low
spec_ref: specs/v0.2.0.md#ci-enrichment
dependencies:
    - T-133-say-which-permission-is-missing
updated_at: "2026-12-27T16:44:56Z"
---

# T-134-say-when-the-token-is-malformed Say when the GitHub token holds invalid characters

## Description

If `GITHUB_TOKEN` holds a space, a line break or another character that no token has, `GitHubTransport` refuses it with "invalid GitHub credential" before it sends anything. `collect` drops this text and prints "Cannot collect: invalid input, unavailable repository, or inaccessible dataset/workspace." with exit code 2. The user is not told to look at the token. A trailing line break is easy to get when a token is read from a file with Windows line ends or set in a CI variable.

T-133 did not change this, because GitHub never sees such a token.

## Acceptance

- `collect` says that `GITHUB_TOKEN` holds a character that is not allowed, and what to do. The exit code stays 2.
- `scripts/run_live_workflow.py` says the same.
- No message contains the token or a part of it.
- An unset token still works for public repositories.

## Verification Notes

- Reproduced on 2026-12-27 with `GITHUB_TOKEN=$'abc\n'`. No request is sent.

## Main code

`GitHubTransport.__init__` in `src/merge_carlo/github.py`, `collect` in `src/merge_carlo/cli.py`.

## Implementation Notes
