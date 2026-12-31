# Releasing

## Current candidate and authorization boundary

**Version `0.2.0` is prepared but not published.** Its package version, README and
[release notes](release-notes-v0.2.0.md) are ready. Before you tag it, make the
[changes of the release day](#changes-of-the-release-day).

Version `0.1.1` is the first PyPI release, published and verified on 2026-10-31
under T-067. Its TestPyPI rehearsal, PyPI distribution checks, clean installation,
offline demo and actual package-page rendering passed. The v0.1.0 GitHub release
and TestPyPI files remain available; its PyPI workflow
was cancelled before upload and T-064 is superseded. Do not rewrite that tag
or reuse its immutable distribution filenames. Neither release has evidence from an
authorized live GitHub dataset, a real team or real-data validation.
See [implementation status](implementation-status.md) for the evidence, including that for
v0.2.0.

Trusted publishers and protected environments are configured for both indexes.
Each future candidate still needs its own TestPyPI and PyPI checks.
Preparation alone never authorizes creating tags or releases, dispatching
publishers, or changing shared environments. Each environment approval remains
a maintainer action. Keep changes under Unreleased during preparation and
record index-install evidence only after it succeeds. The procedure below is
written for v0.2.0.

The release uses two top-level GitHub Actions workflows:

- `test-index.yml` is manually dispatched and publishes the exact selected
  release tag to TestPyPI.
- `release.yml` runs only for a published GitHub release and publishes the
  matching tag to PyPI.

Both workflows build and metadata-check the distributions before handing the
same files to the publish job. The publish jobs verify a SHA-256 manifest and
use PyPI trusted publishing through GitHub OIDC. There is no PyPI API token or
password in repository secrets or workflow configuration. The only job with
`id-token: write` is the job that uploads the already-reviewed distributions.

## One-time trusted-publisher setup

Register the following publishers independently on PyPI and TestPyPI before
dispatching either workflow. The workflow filename and environment name are
part of the identity; they must match exactly.

| Index | Owner | Repository | Workflow | Environment |
| --- | --- | --- | --- | --- |
| PyPI | `fmueller` | `merge-carlo` | `release.yml` | `pypi` |
| TestPyPI | `fmueller` | `merge-carlo` | `test-index.yml` | `testpypi` |

Create or select the `merge-carlo` project on each index according to that
index's trusted-publisher flow. Configure the `pypi` and `testpypi` GitHub
environments with maintainer approval and deployment rules for release tags or
manual tag runs. This provides a second review boundary after the workflow's
tag/version checks. Do not replace this setup with `PYPI_TOKEN`,
`TEST_PYPI_TOKEN`, `username`, or `password` values.

## Checks and publication order

Run the full local gate and package checks first. Use a fresh disposable output
directory rather than deleting any existing distribution evidence:

```bash
mise run check
dist_dir="$(mktemp -d)"
uv build --out-dir "$dist_dir"
uv run twine check "$dist_dir"/*
```

Review README and affected public documentation as part of independent candidate
review. Check the packaged long description, clean-install and first-run
commands, CLI options, links/images outside GitHub, status accuracy, and
synthetic/live-integration caveats. The README names one version and links to its tag, so both
change with each release. Inspect the rendered description locally
and again on TestPyPI before publishing to PyPI. A metadata check alone does
not verify readable output or working resource links.

After preparation is reviewed and landed, fetch `origin/main` and verify the
exact candidate commit and its passing Build CI evidence. Mutation testing runs
asynchronously in its weekly workflow and is not a release gate; do not dispatch
or wait for a fresh mutation run to publish a release. During
the authorized release, finalize and land the dated changelog and release-note
wording before tagging, using the actual publication date and reviewed tag/link
targets, never a preparation date. Keep installation claims unverified until
the index checks succeed. If publication slips to another date, reconcile the
changelog and candidate before proceeding; do not rewrite a published tag.
Both publish workflows require the release tag to point at current `origin/main`;
do not advance main between rehearsal and publication. With explicit release
authorization, create and push `v0.2.0` at that reviewed commit. Do not create a
published GitHub release yet: that event starts the PyPI workflow.

Once the tag exists and the trusted TestPyPI publisher is configured, dispatch
and watch the test-index workflow under the same publication authorization:

```bash
gh workflow run test-index.yml --repo fmueller/merge-carlo -f tag=v0.2.0
gh run list --repo fmueller/merge-carlo --workflow test-index.yml --limit 1
gh run watch <run-id> --repo fmueller/merge-carlo --exit-status
python -m pip index versions merge-carlo --index-url https://test.pypi.org/simple
```

Verify TestPyPI metadata and install the exact version in an isolated
environment; exercise `--version`, `--help`, and the offline demo. Index
visibility alone is not installation evidence. Only after that rehearsal
succeeds should a maintainer create the published GitHub release using the
existing tag. The release body needs the two lines described in
[Evidence lines in the release notes](#evidence-lines-in-the-release-notes).
Use the release wording finalized before tagging, without upgrading the model
evidence claims:

```bash
gh release create v0.2.0 --repo fmueller/merge-carlo --verify-tag \
  --title "v0.2.0" --notes-file docs/release-notes-v0.2.0.md
```

`release.yml` then requires the release tag to match the package version, point
at the current `main` commit, be stable rather than a prerelease, and contain
both evidence lines before PyPI trusted publishing can start.

After the PyPI workflow succeeds, verify both published distributions and their
metadata, install `merge-carlo==0.2.0` from PyPI in a clean environment, and run
`merge-carlo --version`, `merge-carlo --help`, and the documented offline demo.
Record the release/tag target, workflow runs, index URLs, and installation/demo
outcomes in a task for the publication. Only then describe the package install instructions as
verified and confirm that the dated changelog's release/tag links resolve.

## Changes of the release day

Land these together on `main`, and tag that commit:

1. In `CHANGELOG.md`, put `## [0.2.0] - YYYY-MM-DD` with the date of publication below an empty
   `## [Unreleased]`. At the end of the file, let `[Unreleased]` compare `v0.2.0...HEAD` and add
   `[0.2.0]` with the link to its GitHub release.
2. In `README.md`, delete the note that 0.2.0 is not on PyPI yet.
3. On this page, delete the paragraph that 0.2.0 is not published.
4. In `tests/unit/release_test.py`, update `test_initial_release_changelog_retains_evidence_limits` to the
   new heading and links.

If other commits reached `main` in the meantime, check whether the changelog and the README are still right.

## Evidence lines in the release notes

The notes must state what live evidence and what held-out validation the release has. `release.yml`
looks for one line for each, starting with a fixed label that contains the release tag. For v0.2.0
these lines would be true:

```markdown
- **Live evidence for v0.2.0:** A development version collected core data of one public repository,
  `helm/helm`, with a token on 2026-12-23. Later changes to collection, and all collection of CI
  checks, merge queue history and delivery history, were tested only with synthetic GitHub answers.
- **Held-out validation for v0.2.0:** One run with that development version, against
  `helm/helm`, failed four of five gates.
```

The statement must begin on the same line as its label. A `-` or `*` list marker and `**` bold are optional,
and a heading does not count. If a release has no such evidence, say so after the label, for example "None."
or "Not run."

**The workflow cannot check that a statement is true. A person must compare both lines with
[implementation status](implementation-status.md) before publishing the release.** Labels
copied from an earlier version do not pass, but they do once the version in them is changed, so
read the statements again for each release. The published notes of v0.1.0 and v0.1.1 stay as they are.

## Failure and rollback behavior

Build, metadata, tag/version, evidence, checksum, environment-approval, or
trusted-publisher failures stop before a package upload. PyPI versions are
immutable once uploaded: deleting a GitHub release or tag does not retract a
published distribution. Treat an upload as permanent, investigate the failed
release, and publish a corrected higher version rather than reusing an uploaded version.
TestPyPI is a rehearsal, not evidence that live GitHub integration or the model
has been validated.
