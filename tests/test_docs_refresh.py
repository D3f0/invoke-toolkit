import json
import subprocess
import sys
from pathlib import Path

import pytest

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = REPOSITORY_ROOT / "scripts"

PYPROJECT = """\
[project]
name = "invoke-toolkit"
requires-python = ">=3.11"

[project.optional-dependencies]
cache = ["diskcache>=5.6.0"]
copier = ["copier>=9.16.0"]
full = ["copier>=9.16.0", "diskcache>=5.6.0"]
"""

INDEX = """\
# Improvements over Invoke

This index covers **2 merged pull requests through #2**.

| Merged PR | Scope | Documentation |
| --- | --- | --- |
| [#2: second](https://github.com/example/invoke-toolkit/pull/2) | Second | [Details](../guides/installation.md) |
| [#1: first](https://github.com/example/invoke-toolkit/pull/1) | First | [Details](../guides/installation.md) |
"""

SHIPPED_CHANGELOG = """\
# Changelog

## Unreleased

### Added

- First shipped entry
  with a wrapped line.

- Second shipped entry

### Fixed

- A fix shipped in the release
"""


def run(
    arguments: list[str], cwd: Path, check: bool = True
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        arguments, cwd=cwd, capture_output=True, text=True, check=check
    )


def git(root: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return run(["git", *arguments], root)


def commit(root: Path, message: str = "update") -> None:
    git(root, "add", "-A")
    git(root, "commit", "-qm", message)


def script(name: str, *arguments: str, root: Path) -> subprocess.CompletedProcess[str]:
    """Run a helper the way the workflow runs it: from the repository root."""
    return run([sys.executable, str(SCRIPTS / name), *arguments], root, check=False)


def snapshot(tmp_path: Path, *pulls: tuple[int, str]) -> Path:
    path = tmp_path / "merged-prs.json"
    path.write_text(
        json.dumps(
            [
                {
                    "number": number,
                    "title": title,
                    "merged_at": "2026-12-20T06:17:00Z",
                }
                for number, title in pulls
            ]
        ),
        encoding="utf-8",
    )
    return path


def report(
    root: Path, merged: Path, summary: Path | None = None
) -> subprocess.CompletedProcess[str]:
    arguments = ["report", "--merged-prs", str(merged)]
    if summary is not None:
        arguments += ["--summary", str(summary)]
    return script("check_docs_freshness.py", *arguments, root=root)


def release_section(changelog: Path, heading: str) -> str:
    """The text between one ``##`` heading and the next."""
    lines = changelog.read_text(encoding="utf-8").splitlines()
    start = lines.index(f"## {heading}")
    end = next(
        (
            position
            for position in range(start + 1, len(lines))
            if lines[position].startswith("## ")
        ),
        len(lines),
    )
    return "\n".join(lines[start:end])


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    root = tmp_path / "repository"
    (root / "docs/reference").mkdir(parents=True)
    (root / "docs/guides").mkdir(parents=True)
    (root / "pyproject.toml").write_text(PYPROJECT, encoding="utf-8")
    (root / "CHANGELOG.md").write_text(SHIPPED_CHANGELOG, encoding="utf-8")
    (root / "docs/reference/improvements.md").write_text(INDEX, encoding="utf-8")
    (root / "docs/guides/installation.md").write_text(
        "Install `invoke-toolkit[cache]`.\n", encoding="utf-8"
    )
    (root / "README.md").write_text("# Project\n", encoding="utf-8")
    run(["git", "init", "-q", "-b", "main"], root)
    git(root, "config", "user.email", "test@example.com")
    git(root, "config", "user.name", "Test User")
    commit(root, "initial")
    git(root, "tag", "v2026.12.20")
    return root


# The captain asked for a sanity check of the documentation; a merged pull
# request without an index row is the drift the audit found and must be reported.
def test_freshness_report_names_a_merged_pull_request_without_an_index_row(
    repository: Path, tmp_path: Path
) -> None:
    merged = snapshot(tmp_path, (1, "first"), (2, "second"), (3, "third"))
    summary = tmp_path / "summary.md"

    result = report(repository, merged, summary)

    assert result.returncode == 0, result.stderr
    assert "1 merged pull request(s) have no row: #3" in result.stdout
    assert "#3" in summary.read_text(encoding="utf-8")
    assert "third" not in result.stdout, "the report repeats numbers, never titles"


def test_freshness_report_lists_duplicate_rows_and_rows_for_unmerged_pulls(
    repository: Path, tmp_path: Path
) -> None:
    index = repository / "docs/reference/improvements.md"
    index.write_text(
        INDEX
        + "| [#2: again](https://github.com/example/invoke-toolkit/pull/2) | Again | [Details](../guides/installation.md) |\n"
        + "| [#9: closed](https://github.com/example/invoke-toolkit/pull/9) | Closed | [Details](../guides/installation.md) |\n",
        encoding="utf-8",
    )
    merged = snapshot(tmp_path, (1, "first"), (2, "second"))

    result = report(repository, merged)

    assert result.returncode == 0, result.stderr
    assert "#2" in result.stdout
    assert "more than one row: #2" in result.stdout
    assert "does not list as merged: #9" in result.stdout
    assert "covers" not in result.stdout


# A row whose pull request was never merged documents work that does not exist
# yet, so the audit names it on its own rather than trusting the index.
def test_freshness_report_flags_a_row_for_an_unmerged_pull_request(
    repository: Path, tmp_path: Path
) -> None:
    index = repository / "docs/reference/improvements.md"
    index.write_text(
        INDEX
        + "| [#9: closed](https://github.com/example/invoke-toolkit/pull/9) | Closed | [Details](../guides/installation.md) |\n",
        encoding="utf-8",
    )
    merged = snapshot(tmp_path, (1, "first"), (2, "second"))

    result = report(repository, merged)

    assert result.returncode == 0, result.stderr
    assert "does not list as merged: #9" in result.stdout


def test_freshness_report_never_fails_on_stale_documentation(
    repository: Path, tmp_path: Path
) -> None:
    (repository / "docs/guides/installation.md").write_text(
        'Use `invoke-toolkit[missing]` and `requires-python = ">=3.10"`.\n',
        encoding="utf-8",
    )
    summary = tmp_path / "summary.md"
    before = git(repository, "status", "--porcelain").stdout

    result = report(
        repository, snapshot(tmp_path, (1, "first"), (2, "second")), summary
    )

    assert result.returncode == 0, result.stderr
    assert "### Findings" in summary.read_text(encoding="utf-8")
    assert git(repository, "status", "--porcelain").stdout == before


def test_freshness_report_flags_a_python_floor_below_the_project_requirement(
    repository: Path, tmp_path: Path
) -> None:
    page = repository / "docs/agents/index.md"
    page.parent.mkdir(exist_ok=True)
    page.write_text('# requires-python = ">=3.10"\n', encoding="utf-8")

    result = report(repository, snapshot(tmp_path, (1, "first"), (2, "second")))

    assert result.returncode == 0, result.stderr
    assert (
        "docs/agents/index.md:1 requires Python 3.10, below the project's "
        "requires-python (>=3.11)" in result.stdout
    )


def test_freshness_report_flags_an_extra_pyproject_does_not_define(
    repository: Path, tmp_path: Path
) -> None:
    (repository / "docs/guides/installation.md").write_text(
        "Install `invoke-toolkit[cache,missing]`.\n", encoding="utf-8"
    )

    result = report(repository, snapshot(tmp_path, (1, "first"), (2, "second")))

    assert result.returncode == 0, result.stderr
    assert "'missing'" in result.stdout
    assert "does not define" in result.stdout


def test_freshness_report_flags_entries_the_latest_release_already_shipped(
    repository: Path, tmp_path: Path
) -> None:
    (repository / "CHANGELOG.md").write_text(
        SHIPPED_CHANGELOG + "\n- A later entry\n", encoding="utf-8"
    )

    result = report(repository, snapshot(tmp_path, (1, "first"), (2, "second")))

    assert result.returncode == 0, result.stderr
    assert "there is no '## 2026.12.20' section" in result.stdout
    assert (
        "3 entries released in v2026.12.20 still sit under 'Unreleased'"
        in result.stdout
    )


def test_rollover_moves_released_entries_and_keeps_later_entries(
    repository: Path,
) -> None:
    changelog = repository / "CHANGELOG.md"
    changelog.write_text(
        SHIPPED_CHANGELOG
        + "\n- A later entry\n\n### Changed\n\n- Nothing shipped here\n",
        encoding="utf-8",
    )

    result = script("roll_changelog.py", root=repository)

    assert result.returncode == 0, result.stderr
    unreleased = release_section(changelog, "Unreleased")
    released = release_section(changelog, "2026.12.20")
    assert "A later entry" in unreleased
    assert "Nothing shipped here" in unreleased
    assert "First shipped entry" not in unreleased
    assert "First shipped entry\n  with a wrapped line." in released
    assert "Second shipped entry" in released
    assert "A fix shipped in the release" in released
    assert "### Fixed" in released
    assert "Nothing shipped here" not in released


def test_rollover_changes_nothing_when_the_release_section_exists(
    repository: Path,
) -> None:
    changelog = repository / "CHANGELOG.md"
    assert script("roll_changelog.py", root=repository).returncode == 0
    rolled = changelog.read_text(encoding="utf-8")

    result = script("roll_changelog.py", root=repository)

    assert result.returncode == 0, result.stderr
    assert changelog.read_text(encoding="utf-8") == rolled
    assert "already carries a section for v2026.12.20" in result.stdout


def test_rollover_leaves_a_v_prefixed_release_section_alone(repository: Path) -> None:
    # The report reads either spelling of the release heading, so the rollover
    # must agree: a section spelled v2026.12.20 is that release, already rolled.
    changelog = repository / "CHANGELOG.md"
    changelog.write_text(
        SHIPPED_CHANGELOG + "\n## v2026.12.20\n", encoding="utf-8"
    )
    before = changelog.read_text(encoding="utf-8")

    result = script("roll_changelog.py", root=repository)

    assert result.returncode == 0, result.stderr
    assert changelog.read_text(encoding="utf-8") == before
    assert "already carries a section for v2026.12.20" in result.stdout


def test_rollover_does_not_backfill_an_older_release(repository: Path) -> None:
    # The latest release is written down but an older tag never was: the approved
    # rollover covers the latest release, not the history before it.
    changelog = repository / "CHANGELOG.md"
    git(repository, "commit", "-q", "--allow-empty", "-m", "an older release")
    git(repository, "tag", "v2026.12.19")
    changelog.write_text(
        SHIPPED_CHANGELOG + "\n## 2026.12.20\n\n- Shipped already\n",
        encoding="utf-8",
    )
    before = changelog.read_text(encoding="utf-8")

    result = script("roll_changelog.py", root=repository)

    assert result.returncode == 0, result.stderr
    assert changelog.read_text(encoding="utf-8") == before
    assert "already carries a section for v2026.12.20" in result.stdout


def test_rollover_ignores_a_heading_that_names_no_release(repository: Path) -> None:
    # A numeric heading for something that was never tagged must not be read as
    # proof that the release has been rolled.
    changelog = repository / "CHANGELOG.md"
    changelog.write_text(
        SHIPPED_CHANGELOG + "\n## 2030.1.1\n\n- A roadmap entry\n", encoding="utf-8"
    )

    result = script("roll_changelog.py", root=repository)

    assert result.returncode == 0, result.stderr
    released = release_section(changelog, "2026.12.20")
    assert "First shipped entry" in released
    assert "A roadmap entry" in release_section(changelog, "2030.1.1")


def test_rollover_refuses_a_renamed_entry_and_writes_nothing(repository: Path) -> None:
    changelog = repository / "CHANGELOG.md"
    changelog.write_text(
        SHIPPED_CHANGELOG.replace(
            "Second shipped entry", "Second shipped entry, reworded"
        ),
        encoding="utf-8",
    )
    before = changelog.read_text(encoding="utf-8")

    result = script("roll_changelog.py", root=repository)

    assert result.returncode != 0
    assert changelog.read_text(encoding="utf-8") == before
    assert "roll the changelog by hand" in result.stderr


def test_rollover_reports_a_prerelease_without_moving_entries(repository: Path) -> None:
    changelog = repository / "CHANGELOG.md"
    changelog.write_text(SHIPPED_CHANGELOG + "\n- A beta entry\n", encoding="utf-8")
    commit(repository, "beta entry")
    git(repository, "tag", "v2026.12.21b1")
    before = changelog.read_text(encoding="utf-8")

    result = script("roll_changelog.py", root=repository)

    assert result.returncode == 0, result.stderr
    assert changelog.read_text(encoding="utf-8") == before
    assert "prerelease" in result.stdout


def test_rollover_defers_on_an_entry_repeated_under_unreleased(repository: Path) -> None:
    # The release published the entry once; the changelog now holds it twice, and
    # moving both would credit a later copy to the release.
    changelog = repository / "CHANGELOG.md"
    changelog.write_text(
        SHIPPED_CHANGELOG.replace(
            "- Second shipped entry\n",
            "- Second shipped entry\n\n- Second shipped entry\n",
        ),
        encoding="utf-8",
    )
    before = changelog.read_text(encoding="utf-8")

    result = script("roll_changelog.py", root=repository)

    assert result.returncode != 0
    assert changelog.read_text(encoding="utf-8") == before
    assert "more often than v2026.12.20 shipped" in result.stderr


def test_rollover_defers_when_two_stable_releases_are_unrolled(
    repository: Path,
) -> None:
    # Two releases in one week publish the same Unreleased entries; rolling them
    # under the newer one would credit the older release's work to it.
    changelog = repository / "CHANGELOG.md"
    git(repository, "commit", "-q", "--allow-empty", "-m", "second release")
    git(repository, "tag", "v2026.12.21")
    before = changelog.read_text(encoding="utf-8")

    result = script("roll_changelog.py", root=repository)

    assert result.returncode != 0
    assert changelog.read_text(encoding="utf-8") == before
    assert "Several stable releases (v2026.12.20, v2026.12.21)" in result.stderr


def test_freshness_report_matches_entries_inside_their_release_group(
    repository: Path, tmp_path: Path
) -> None:
    # An entry moved to another group is not counted as the release's own: the
    # rollover stops for a person instead of crediting it to the release.
    (repository / "CHANGELOG.md").write_text(
        SHIPPED_CHANGELOG.replace(
            "### Fixed\n\n- A fix shipped in the release\n", ""
        ).replace(
            "- Second shipped entry\n",
            "- Second shipped entry\n\n- A fix shipped in the release\n",
        ),
        encoding="utf-8",
    )

    result = report(repository, snapshot(tmp_path, (1, "first"), (2, "second")))

    assert result.returncode == 0, result.stderr
    assert "2 entries released in v2026.12.20 still sit under 'Unreleased'" in result.stdout


def test_only_canonical_calendar_tags_are_read() -> None:
    # The helpers read tags by name, so only the spelling release_version.py
    # produces may become a release; a padded or impossible date is no release.
    sys.path.insert(0, str(SCRIPTS))
    try:
        import docs_refresh_common as common
    finally:
        sys.path.remove(str(SCRIPTS))

    assert common.parse_tag("v2026.12.20").name == "v2026.12.20"
    assert common.parse_tag("v2026.12.21b1").beta is True
    assert common.parse_tag("v2026.12.20b0") is None
    assert common.parse_tag("v2026.2.05") is None
    assert common.parse_tag("v2026.02.30") is None
    assert common.parse_tag("v0.0.78") is None


# The approved pipeline may write only documentation; every other path must be refused.
@pytest.mark.parametrize(
    "path", ["docs/index.md", "docs/guides/plugins.md", "README.md", "CHANGELOG.md"]
)
def test_write_gate_accepts_documentation_paths(tmp_path: Path, path: str) -> None:
    changed = tmp_path / "changed.txt"
    changed.write_text(path + "\n", encoding="utf-8")

    result = script(
        "check_docs_freshness.py",
        "gate-paths",
        "--paths-from",
        str(changed),
        root=tmp_path,
    )

    assert result.returncode == 0, result.stderr


def test_write_gate_reads_a_null_delimited_path_list(tmp_path: Path) -> None:
    # git writes the list NUL-delimited so a rename keeps both sides; the gate
    # must read every entry, not the first line.
    changed = tmp_path / "changed.txt"
    changed.write_bytes(b"CHANGELOG.md\0docs/guides/renamed.md\0")

    result = script(
        "check_docs_freshness.py",
        "gate-paths",
        "--paths-from",
        str(changed),
        root=tmp_path,
    )

    assert result.returncode == 0, result.stderr


def test_write_gate_refuses_the_removed_side_of_a_rename(tmp_path: Path) -> None:
    changed = tmp_path / "changed.txt"
    changed.write_bytes(
        b"docs/guides/old.md\0src/invoke_toolkit/program/program.py\0"
    )

    result = script(
        "check_docs_freshness.py",
        "gate-paths",
        "--paths-from",
        str(changed),
        root=tmp_path,
    )

    assert result.returncode == 1
    assert "src/invoke_toolkit/program/program.py" in result.stderr


@pytest.mark.parametrize(
    "path",
    [
        "src/invoke_toolkit/program/program.py",
        "pyproject.toml",
        ".github/workflows/docs-refresh.yaml",
        "scripts/roll_changelog.py",
        "docs/../src/invoke_toolkit/program/program.py",
    ],
)
def test_write_gate_refuses_paths_outside_the_documentation(
    tmp_path: Path, path: str
) -> None:
    changed = tmp_path / "changed.txt"
    changed.write_text(f"docs/index.md\n{path}\n", encoding="utf-8")

    result = script(
        "check_docs_freshness.py",
        "gate-paths",
        "--paths-from",
        str(changed),
        root=tmp_path,
    )

    assert result.returncode == 1
    assert path in result.stderr


# A release keyword anywhere in a pull request title or body tags and publishes on
# merge, so the gate must refuse both.
@pytest.mark.parametrize(
    ("field", "words"),
    [
        ("title", "docs: refresh [release patch]"),
        ("body", "This refresh needs a [bump major] afterwards."),
        ("body", "Mention [Release Minor] in passing."),
    ],
)
def test_release_keyword_gate_refuses_the_keyword_in_title_or_body(
    tmp_path: Path, field: str, words: str
) -> None:
    title = tmp_path / "title.txt"
    body = tmp_path / "body.md"
    title.write_text(words if field == "title" else "docs: refresh\n", encoding="utf-8")
    body.write_text(
        words if field == "body" else "Review the changelog.\n", encoding="utf-8"
    )

    result = script(
        "check_docs_freshness.py",
        "gate-text",
        "--title-file",
        str(title),
        "--body-file",
        str(body),
        root=tmp_path,
    )

    assert result.returncode == 1
    assert field in result.stderr


def test_generated_pull_request_text_passes_the_release_keyword_gate(
    repository: Path, tmp_path: Path
) -> None:
    # A merged pull request title may carry a release keyword; the generated text
    # must not repeat titles, or the bot would request a release on merge.
    merged = snapshot(
        tmp_path,
        (1, "first"),
        (2, "second"),
        (3, "third [bump patch]"),
    )
    changed = tmp_path / "changed.txt"
    changed.write_text("CHANGELOG.md\n", encoding="utf-8")
    output = tmp_path / "pr"

    composed = script(
        "check_docs_freshness.py",
        "pr-text",
        "--merged-prs",
        str(merged),
        "--changed-paths",
        str(changed),
        "--output-dir",
        str(output),
        root=repository,
    )

    assert composed.returncode == 0, composed.stderr
    title = output / "pr-title.txt"
    body = output / "pr-body.md"
    assert "bump patch" not in body.read_text(encoding="utf-8")
    assert "#3" in body.read_text(encoding="utf-8")
    result = script(
        "check_docs_freshness.py",
        "gate-text",
        "--title-file",
        str(title),
        "--body-file",
        str(body),
        root=repository,
    )
    assert result.returncode == 0, result.stderr
