# Contributing to invoke-toolkit

This document provides guidelines and information about our development workflow.

## Documentation

The documentation is Markdown in `docs/`, built with Zensical. Keep examples
runnable and link canonical guides rather than duplicating feature manuals.
Use Python 3.11 or newer for the library and documentation tooling.

```console
uv sync --python 3.13 --group doc
uv run --group doc intk docs-build
uv run --group doc intk docs-preview
```

The build uses strict internal-link and anchor validation. Preview serves the
site locally with live reload. Edit `zensical.toml` when adding navigation pages;
keep PEP 723 between the human and AI-agent entrypoints. Update the
[improvement index](docs/reference/improvements.md) when documenting merged
features. The checked-in `uv.lock` pins the generator and dependencies.

### GitHub Pages

`.github/workflows/docs.yaml` builds every pull request and push to `main`.
Only successful `main` builds, including manual runs on `main`, upload and deploy
a Pages artifact. Pull requests never receive deployment permissions.

Before the first deployment, a repository administrator must select
**Settings → Pages → Build and deployment → Source → GitHub Actions** and enable
the site. Keep the `github-pages` environment's deployment policy restricted to
`main`. The expected project URL is
<https://d3f0.github.io/invoke-toolkit/>; there is no generated source branch to
maintain. The workflow does not enable Pages automatically or require a personal
access token.

### Scheduled documentation refresh

`.github/workflows/docs-refresh.yaml` keeps the source documentation current. It
runs every Monday at 06:17 UTC and on manual dispatch, and it is a separate
workflow so the Pages deployment tokens never reach a job that can write.

The `check` job is read-only: it holds `contents: read` and `pull-requests: read`,
the second for the merged pull-request snapshot it compares the index against. It
writes no repository data. It reports documentation drift to the run summary and
to the proposed pull request body, rolls the changelog, and runs the strict build
and the spelling check on the tree the pull request would contain. That ordering
matters: a pull request opened with `GITHUB_TOKEN` does not start its own
`pull_request` workflows until a maintainer approves the run, so `docs.yaml`
cannot be its only check. Drift on its own never fails the job: a stale index row
or a version floor is a line in the report. The job fails only when one of its own
checks fails — the strict build, the spelling check, a changed path outside
`docs/`, `README.md` and `CHANGELOG.md`, pull request text carrying a `[release …]`
or `[bump …]` keyword (which would request a release when the pull request
merges), or a changelog the rollover will not rewrite without a person.

The `propose` job runs only for `main` and only when a change is available. It
holds `contents: write` and `pull-requests: write`. It applies the patch to the
exact commit the check job built and refuses a base that moved since; it repeats
both gates; and it opens or updates its own single pull request with `gh`. It
never rewrites `bot/docs-refresh`. When the branch already holds the tree this
run verified, it changes nothing and the open pull request keeps its commit,
title and body. Otherwise it pushes that tree as one more commit on top of
whatever the branch holds. Nothing a token writes proves who wrote a commit — an
author string, the account GitHub links to a commit address, and a note in the
pull request body are all the pusher's to set — so the workflow discards no
commit at all. A commit somebody else pushed stays in the branch's history while
the reviewed tree replaces its content, and a push that races another fails the
fast-forward instead of overwriting it. It uses no third-party action or Pages,
PyPI or personal token for its writes. Opening the pull request depends on the
repository-wide setting **Settings → Actions → General → Allow GitHub Actions to create and
approve pull requests**, which covers creation and approval in one switch. It is
off here: until a repository administrator turns it on, once the safeguards above
are in place and are the reason to turn it on, the `propose` job stops with that
message and the run summary still carries the report.

The helper scripts are standard-library Python and run from the repository root:

```console
python3 scripts/roll_changelog.py
python3 scripts/check_docs_freshness.py report --merged-prs merged-prs.json
```

`roll_changelog.py` moves exactly the entries the latest stable tag shipped under
its `## YYYY.M.D` heading and leaves later entries under `Unreleased`. An entry
matches only inside its own `###` group and only as often as the release shipped
it. It writes nothing when the section already exists, and exits non-zero without
writing when it cannot tell an entry's release: a renamed entry, an entry repeated
more often than the release shipped it, or two stable releases still waiting for a
heading. A prerelease newer than the latest stable release only postpones the
roll: the script says so and exits zero.
`check_docs_freshness.py report` compares the improvement index with a merged
pull-request snapshot and checks changelog coverage, documented extras and version
floors; it reports drift and never fails on it. Its `gate-paths` and `gate-text`
subcommands are the two gates above and can be run by hand.

## Release Workflow

Since `v2026.12.20`, releases use calendar versions: `YYYY.M.D`, with no
leading zeros in the month or day. For example, a release on January 5,
2027 uses tag `v2027.1.5` and package version `2027.1.5`.

### Automatic releases

Use `[release patch]` in the head commit message of a push to `main`, or in
the title or description of a pull request merged into `main`. All six existing
keywords (`[release patch]`, `[release minor]`, `[release major]`, `[bump patch]`,
`[bump minor]`, and `[bump major]`) now request the same calendar version.

After tests pass, the workflow takes the current UTC date and checks whether
its tag already exists. If it does, the workflow creates and publishes nothing;
it does not choose another version. Otherwise, it verifies that the tested
commit is still the tip of `main`, creates the tag and GitHub Release, and
builds and publishes the matching package to PyPI.

### Manual releases

Use the [release skill](.agents/skills/release-invoke-toolkit/SKILL.md) to
prepare a GitHub Release at the tip of `main`. Publishing it runs tests and
builds and publishes the package for the validated tag. A beta tag appends
`bN` (for example, `v2027.1.5b1`) and requires the GitHub prerelease flag.

### Testing

To run the test suite locally:
```bash
uv run pytest
```

You can run specific tests by providing the file path or using the `-k` flag:
```bash
uv run pytest tests/test_specific.py
uv run pytest -k test_name
```

Dependency groups separate the CI runner (`ci`), the test suite (`test`, which
includes `typing` for the typing fixtures), public API typing checks (`typing`),
developer tooling (`dev`, which includes `test`), and documentation (`doc`).
GitHub Actions installs only the Nox runner; each Nox session synchronizes the
package and `test` group for its declared Python version, without developer or
documentation tooling:
```bash
uv sync --locked --only-group ci
uv run --locked --only-group ci nox
```
For a single test environment without developer tooling:
```bash
uv run --locked --no-default-groups --group test pytest
```

### Static typing

[ty](https://docs.astral.sh/ty/) 1.0.0 is the project's Python type checker. Run
the full check with either command:

```bash
uv run --locked intk type-check --all-files
hatch run types:check
```

Without `--all-files`, `intk type-check` checks staged Python files if there are
any; otherwise it runs the full check. The full check covers package source,
project tests and typing fixtures, and the repository's task and Nox files. The
vendored upstream Invoke tests are run by pytest but are outside the typing scope.

GitHub Actions checks the package-root API with just the `typing` group:
```bash
uv run --locked --no-default-groups --group typing ty check tests/typecheck/public_api.py
```

Reference: [Python Bytes Podcast Ep. 508](https://youtu.be/ePzz6xOOqtA?t=634).

### Development Setup

Declare changes to the project’s dependencies in `pyproject.toml`. Run
`uv lock` and commit the updated `uv.lock` alongside the metadata change.

### Pre-commit Hooks

This project uses pre-commit hooks to maintain code quality. To set up the hooks using `uvx`:

```bash
uvx pre-commit install
```

This will automatically run checks on staged files before each commit, including:
- Linting and formatting with Ruff
- Secret detection
- Spell checking
- YAML validation
- Trailing whitespace removal

To manually run the pre-commit hooks on all files:
```bash
uvx pre-commit run --all-files
```

## Code Style

Please follow the existing code style and comment conventions in the project. Make minimal modifications focused on the specific changes you're implementing.
