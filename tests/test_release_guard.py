import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml

REPOSITORY_ROOT = Path(__file__).parents[1]
GUARD = REPOSITORY_ROOT / "scripts" / "validate-release-tag.sh"


def run(command: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, cwd=cwd, check=True, capture_output=True, text=True)


@pytest.fixture
def release_repository(tmp_path: Path) -> Path:
    remote = tmp_path / "remote.git"
    repository = tmp_path / "repository"

    run(["git", "init", "--bare", str(remote)], tmp_path)
    run(["git", "clone", str(remote), str(repository)], tmp_path)
    run(["git", "config", "user.email", "test@example.com"], repository)
    run(["git", "config", "user.name", "Test User"], repository)
    (repository / "README").write_text("initial\n")
    run(["git", "add", "README"], repository)
    run(["git", "commit", "-m", "initial"], repository)
    run(["git", "branch", "-M", "main"], repository)
    run(["git", "push", "-u", "origin", "main"], repository)
    return repository


def guard(
    tag_name: str,
    repository: Path,
    *,
    prerelease: bool = False,
) -> subprocess.CompletedProcess[str]:
    output = repository / "github-output"
    env = {
        **os.environ,
        "TAG_NAME": tag_name,
        "GITHUB_OUTPUT": str(output),
        "PRERELEASE": str(prerelease).lower(),
    }
    return subprocess.run(
        [str(GUARD)],
        cwd=repository,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


# The approved beta path preserves stable publishing even when a release is marked prerelease.
@pytest.mark.parametrize("prerelease", [False, True], ids=["release", "prerelease"])
def test_accepts_canonical_stable_tag_at_origin_main(
    release_repository: Path, prerelease: bool
) -> None:
    run(["git", "tag", "v2027.1.5"], release_repository)

    result = guard("v2027.1.5", release_repository, prerelease=prerelease)

    assert result.returncode == 0, result.stderr
    assert (release_repository / "github-output").read_text().splitlines() == [
        "tag=v2027.1.5",
        "version=2027.1.5",
    ]


def test_rejects_noncanonical_uppercase_tag(release_repository: Path) -> None:
    run(["git", "tag", "V2027.1.5"], release_repository)
    run(["git", "push", "origin", "V2027.1.5"], release_repository)

    result = guard("V2027.1.5", release_repository)

    assert result.returncode != 0
    assert "canonical lowercase calendar tag" in result.stderr


# The approved beta path keeps the main-tip requirement for every accepted tag format.
@pytest.mark.parametrize(
    ("tag", "prerelease"),
    [("v2027.1.5", False), ("v2027.1.5b1", True)],
    ids=["stable", "beta"],
)
def test_rejects_tag_behind_updated_origin_main(
    release_repository: Path, tmp_path: Path, tag: str, prerelease: bool
) -> None:
    run(["git", "tag", tag], release_repository)

    updater = tmp_path / "updater"
    run(
        ["git", "clone", str(release_repository.parent / "remote.git"), str(updater)],
        tmp_path,
    )
    run(["git", "config", "user.email", "test@example.com"], updater)
    run(["git", "config", "user.name", "Test User"], updater)
    run(["git", "checkout", "main"], updater)
    (updater / "README").write_text("updated\n")
    run(["git", "commit", "-am", "advance main"], updater)
    run(["git", "push"], updater)

    result = guard(tag, release_repository, prerelease=prerelease)

    assert result.returncode != 0
    assert "does not point to origin/main" in result.stderr
    assert not (release_repository / "github-output").exists()


# The approved beta path keeps the beta suffix in both workflow outputs.
def test_accepts_beta_tag_for_prerelease_release(release_repository: Path) -> None:
    run(["git", "tag", "v2027.1.5b1"], release_repository)

    result = guard("v2027.1.5b1", release_repository, prerelease=True)

    assert result.returncode == 0, result.stderr
    assert (release_repository / "github-output").read_text().splitlines() == [
        "tag=v2027.1.5b1",
        "version=2027.1.5b1",
    ]


# The approved beta path requires explicit opt-in on the release, not just a beta tag.
def test_rejects_beta_tag_on_regular_release(release_repository: Path) -> None:
    run(["git", "tag", "v2027.1.5b1"], release_repository)

    result = guard("v2027.1.5b1", release_repository, prerelease=False)

    assert result.returncode != 0
    assert "not marked as a prerelease" in result.stderr
    assert not (release_repository / "github-output").exists()


@pytest.mark.parametrize(
    "tag", ["v0.0.79", "v2026.13.0", "v2027.0.0", "v2027.2.29", "v2027.01.5"]
)
def test_rejects_invalid_calendar_tags(release_repository: Path, tag: str) -> None:
    run(["git", "tag", tag], release_repository)

    result = guard(tag, release_repository)

    assert result.returncode != 0
    assert "not a canonical lowercase calendar tag" in result.stderr
    assert not (release_repository / "github-output").exists()


def test_accepts_leap_day(release_repository: Path) -> None:
    run(["git", "tag", "v2028.2.29"], release_repository)

    result = guard("v2028.2.29", release_repository)

    assert result.returncode == 0, result.stderr
    assert "version=2028.2.29" in (release_repository / "github-output").read_text()


@pytest.fixture
def release_steps() -> dict[str, str]:
    workflow = yaml.safe_load(
        (REPOSITORY_ROOT / ".github/workflows/releases.yaml").read_text()
    )
    return {
        step["name"]: step["run"]
        for job in workflow["jobs"].values()
        for step in job["steps"]
        if "run" in step
    }


@pytest.mark.parametrize(
    ("event", "message_field", "message", "requested"),
    [
        ("push", "COMMIT_MESSAGE", "Fix an issue [release patch]", True),
        ("push", "COMMIT_MESSAGE", "Fix an issue [bump patch]", True),
        ("push", "COMMIT_MESSAGE", "Add an option [release minor]", True),
        ("push", "COMMIT_MESSAGE", "Change an API [bump major]", True),
        ("pull_request", "PR_TITLE", "Add an option [bump minor]", True),
        ("pull_request", "PR_BODY", "Change an API [release major]", True),
        ("push", "COMMIT_MESSAGE", "Fix an issue", False),
        ("pull_request", "COMMIT_MESSAGE", "Fix an issue [release patch]", False),
    ],
)
def test_release_request(
    release_steps: dict[str, str],
    tmp_path: Path,
    event: str,
    message_field: str,
    message: str,
    requested: bool,
) -> None:
    output = tmp_path / "github-output"
    subprocess.run(
        ["bash", "-eu", "-c", release_steps["Check for a release request"]],
        env={
            **os.environ,
            "GITHUB_OUTPUT": str(output),
            "EVENT_NAME": event,
            "COMMIT_MESSAGE": "",
            "PR_TITLE": "",
            "PR_BODY": "",
            message_field: message,
        },
        check=True,
    )

    if requested:
        assert output.read_text() == "requested=true\n"
    else:
        assert not output.exists()


@pytest.mark.parametrize(
    "collision", [False, True], ids=["available-date", "tag-exists"]
)
def test_automatic_release_plan(
    release_steps: dict[str, str], release_repository: Path, collision: bool
) -> None:
    scripts = release_repository / "scripts"
    scripts.mkdir()
    (scripts / "release_version.py").symlink_to(
        REPOSITORY_ROOT / "scripts/release_version.py"
    )
    version = run(
        ["python3", "scripts/release_version.py"], release_repository
    ).stdout.strip()
    day = datetime.now(UTC).date()
    assert version == f"{day.year}.{day.month}.{day.day}"
    run(["git", "tag", "v0.0.78"], release_repository)
    if collision:
        run(["git", "tag", f"v{version}"], release_repository)
    output = release_repository / "github-output"
    tags_before = run(["git", "tag"], release_repository).stdout

    result = subprocess.run(
        ["bash", "-e", "-c", release_steps["Plan the calendar release"]],
        cwd=release_repository,
        env={**os.environ, "GITHUB_OUTPUT": str(output)},
        capture_output=True,
        text=True,
        check=True,
    )

    if collision:
        assert f"Tag v{version} already exists" in result.stdout
        assert not output.exists()
    else:
        assert output.read_text() == f"next-version={version}\n"
    assert run(["git", "tag"], release_repository).stdout == tags_before


def test_automatic_release_validates_before_pushing_tag(
    release_steps: dict[str, str], release_repository: Path
) -> None:
    scripts = release_repository / "scripts"
    scripts.symlink_to(REPOSITORY_ROOT / "scripts", target_is_directory=True)
    tag = "v2027.1.5"
    tag_step = ["bash", "-e", "-c", release_steps["Create and validate release tag"]]
    env = {**os.environ, "TAG_NAME": tag}
    (release_repository / "README").write_text("not on main yet\n")
    run(["git", "commit", "-am", "advance checkout"], release_repository)

    result = subprocess.run(
        tag_step, cwd=release_repository, env=env, capture_output=True, text=True
    )

    assert result.returncode != 0
    assert "does not point to origin/main" in result.stderr
    assert not run(["git", "ls-remote", "--tags", "origin"], release_repository).stdout

    run(["git", "tag", "-d", tag], release_repository)
    run(["git", "push", "origin", "main"], release_repository)
    subprocess.run(tag_step, cwd=release_repository, env=env, check=True)

    assert (
        f"refs/tags/{tag}"
        in run(["git", "ls-remote", "--tags", "origin"], release_repository).stdout
    )
