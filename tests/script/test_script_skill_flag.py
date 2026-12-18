"""Issue #174: both PEP 723 entry points teach the selected script's commands."""

import json
import os
import shlex
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path
from textwrap import dedent

import pytest

INTK = Path(sysconfig.get_path("scripts")) / "intk"


@pytest.mark.skipif(shutil.which("uv") is None, reason="uv runs PEP 723 scripts")
def test_skill_examples_point_to_the_selected_script(tmp_path, git_root):
    script = tmp_path / "release tasks.py"
    dependency = f"invoke-toolkit @ {Path(git_root).as_uri()}"
    script.write_text(
        f"# /// script\n# dependencies = [{json.dumps(dependency)}]\n# ///\n"
        + dedent('''\
            from invoke_toolkit import script, task

            @task
            def build_release(ctx):
                """Build the release artifacts."""
                ctx.run("python -m build")

            if __name__ == "__main__":
                script()
            '''),
        encoding="utf-8",
    )
    env = {**os.environ, "UV_PYTHON": sys.executable, "UV_NO_CONFIG": "1"}
    env.pop("VIRTUAL_ENV", None)
    for launcher in (["uv", "run", "--script"], [str(INTK), "--uv-script"]):
        result = subprocess.run(
            [*launcher, str(script), "--skill"],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        assert result.returncode == 0, result.stderr
        prefix = f"uv run --script {shlex.quote(str(script))}"
        assert "PEP 723 script)" in result.stdout
        assert (
            f"- Discover: `{prefix} --list --list-format json`"
            in result.stdout.splitlines()
        )
        assert f"- Inspect: `{prefix} --help TASK`" in result.stdout.splitlines()
        assert (
            f"- Execute: `{prefix} --disable-status TASK --flag value`"
            in result.stdout.splitlines()
        )
