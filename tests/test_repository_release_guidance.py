import os
import subprocess
import sys
from pathlib import Path

import pytest

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    ("command", "guidance"),
    [
        ("release", "Create releases through GitHub"),
        ("publish", "GitHub Actions publishes to PyPI"),
    ],
)
def test_legacy_repository_task_redirects_to_calendar_workflow(
    tmp_path: Path, command: str, guidance: str
) -> None:
    """The docs audit found obsolete local tagging and token publishing commands."""
    # A regression must not give the obsolete commands a publishing checkout.
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "tasks.py").write_bytes((REPOSITORY_ROOT / "tasks.py").read_bytes())

    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "from invoke_toolkit.program.main import program; program.run()",
            command,
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
        env={**os.environ, "COLUMNS": "120"},
    )

    assert result.returncode == 1, result.stderr
    assert guidance in result.stderr
    assert "CONTRIBUTING.md#release-workflow" in result.stderr
