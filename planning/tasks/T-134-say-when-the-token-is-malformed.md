---
id: T-134-say-when-the-token-is-malformed
title: Say when the GitHub token holds invalid characters
status: completed
priority: low
spec_ref: specs/v0.2.0.md#ci-enrichment
dependencies:
    - T-133-say-which-permission-is-missing
updated_at: "2026-12-27T21:38:40Z"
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

- `github_token` in `github.py` reads and checks the variable. `CredentialError` is a `ValueError` with one fixed text, so it cannot depend on the token. `collect` prints it with exit code 2. The accepted characters stay the same.
- A value of only spaces or line breaks is refused, not taken for "no token". Whoever set it meant to pass a token, and a run without one would end in a misleading "not found" for a private repository.
- Nothing is stripped. The variable would then differ from what is sent, and the redaction of the script, which looks for the value of the variable, would miss the token.
- The script checks the token before its options and before it creates anything, as it did for an unset one. Before, it ended with exit code 3 and left an output directory that blocked the same command. It now exits 2. If an option is wrong too, the token is named first: the redaction of a token of one space would replace every space of the other error and so give the token away.
- A refused `collect` leaves a new workspace key and an empty output directory, as after other refusals. Neither blocks a repeat. A refused `--resume` changes no file; this was checked by hand for `collect` and the script and has no test.
- Quotation marks around a token are visible ASCII. They pass this check, and GitHub rejects the token.
- 2026-12-27T21:38:34Z: verification pass
