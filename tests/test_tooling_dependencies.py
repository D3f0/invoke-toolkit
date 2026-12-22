import tomllib
from pathlib import Path

from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.version import Version

ROOT = Path(__file__).resolve().parents[1]
FILELOCK_MINIMUM = Version("4.3.0")


def test_filelock_constraint_rejects_affected_versions():
    """The tooling dependency update must keep future locks off affected versions."""
    with (ROOT / "pyproject.toml").open("rb") as file:
        constraints = tomllib.load(file)["tool"]["uv"]["constraint-dependencies"]
    (filelock,) = (
        requirement
        for requirement in map(Requirement, constraints)
        if requirement.name == "filelock"
    )

    assert filelock.specifier == SpecifierSet(f">={FILELOCK_MINIMUM}")


def test_locked_filelock_is_at_least_the_fixed_version():
    """Locked CI and developer installs must already use a fixed release."""
    with (ROOT / "uv.lock").open("rb") as file:
        packages = tomllib.load(file)["package"]
    (filelock,) = (package for package in packages if package["name"] == "filelock")

    assert Version(filelock["version"]) >= FILELOCK_MINIMUM
