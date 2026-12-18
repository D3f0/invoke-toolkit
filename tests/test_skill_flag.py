"""Issue #174: compact agent guidance without importing project task files."""

import os
import shlex
import subprocess
import sys
import sysconfig
from pathlib import Path

import pytest

from invoke_toolkit.program import ToolkitProgram

INTK = Path(sysconfig.get_path("scripts")) / "intk"


def test_tool_card_is_plain_markdown_without_a_collection(tmp_path):
    env = {**os.environ, "FORCE_COLOR": "1", "COLUMNS": "25"}
    empty = subprocess.run(
        [str(INTK), "--skill"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert empty.returncode == 0, empty.stderr
    assert not empty.stderr
    card = empty.stdout
    assert card.startswith("---\nname: invoke-toolkit\ndescription: ")
    assert "\n---\n\n# invoke-toolkit for agents" in card
    assert len(card.splitlines()) <= 40
    assert "\x1b" not in card
    assert "## Run tasks" in card
    assert "## Create tasks" in card
    assert "## Exact API of this install (works offline)" in card
    assert "- Discover: `intk --list --list-format json`" in card.splitlines()
    for target in (
        "invoke_toolkit.tasks.tasks",
        "invoke_toolkit.context.context",
        "invoke_toolkit",
    ):
        assert (
            f"    {shlex.quote(sys.executable)} -m pydoc {target}" in card.splitlines()
        )

    (tmp_path / "tasks.py").write_text(
        'raise RuntimeError("--skill must not import this task file")\n',
        encoding="utf-8",
    )
    with_tasks = subprocess.run(
        [str(INTK), "--skill"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert (with_tasks.returncode, with_tasks.stdout, with_tasks.stderr) == (
        0,
        card,
        "",
    )


@pytest.mark.parametrize(
    ("version", "ref"),
    [("0.0.77", "v0.0.77"), ("0.0.77.post4.dev0", "main"), ("0.0.77.post4", "main")],
)
def test_card_links_follow_installed_version(
    version, ref, monkeypatch, capsys, tmp_path
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(ToolkitProgram, "get_version", lambda self: version)
    with pytest.raises(SystemExit) as result:
        ToolkitProgram().run(["intk", "--skill"])
    assert result.value.code == 0
    urls = [
        word for word in capsys.readouterr().out.split() if word.startswith("https://")
    ]
    root = f"https://github.com/D3f0/invoke-toolkit/blob/{ref}"
    assert urls == [
        f"{root}/docs/agents/index.md",
        f"{root}/skills/invoke-toolkit-tasks/SKILL.md",
        f"{root}/docs/guides/typed-arguments.md",
    ]
