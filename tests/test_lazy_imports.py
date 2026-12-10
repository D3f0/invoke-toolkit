"""Exercise the lazy startup path and the first use of config schemas."""

import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.skipif(sys.version_info < (3, 15), reason="PEP 810 requires Python 3.15")
def test_completion_defers_schema_until_used(tmp_path: Path) -> None:
    env = {
        key: value for key, value in os.environ.items() if not key.startswith("INVOKE_")
    }
    env.update(HOME=str(tmp_path), USERPROFILE=str(tmp_path), NO_COLOR="1")
    (tmp_path / "tasks.py").write_text(
        "from invoke_toolkit import task\n\n@task\ndef deploy(ctx):\n    pass\n",
        encoding="utf-8",
    )
    result = subprocess.run(
        [
            sys.executable,
            "-E",
            "-c",
            """
import sys
from pathlib import Path
from invoke_toolkit.program.main import program

program.run(["intk", "--complete", "--", "intk", "de"], exit=False)
assert "cattrs" not in sys.modules, "completion loaded the schema converter"

from invoke_toolkit.config import config_schema, get_schema

@config_schema("lazy-test")
class Demo:
    root: Path

assert get_schema("lazy-test") is Demo
assert Demo.from_dict({"root": "project"}).root == Path("project")
assert Demo(root=Path("project")).to_dict() == {"root": "project"}
""",
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == ["deploy"]
