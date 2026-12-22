"""Tests for Fish completion help descriptions."""

import io
import os
import shutil
import subprocess
import sys
from pathlib import Path
from contextlib import redirect_stdout

import pytest
from invoke.exceptions import Exit

from invoke_toolkit import Context, task
from invoke_toolkit.collections import ToolkitCollection
from invoke_toolkit.completion import _strip_rich_markup
from invoke_toolkit.program.program import ToolkitProgram
from invoke_toolkit.testing import TestingToolkitProgram


def _build_collection() -> ToolkitCollection:
    collection = ToolkitCollection()

    @task(aliases=["d"])
    def deploy(ctx: Context) -> None:
        """Deploy [bold]builds[/bold] to production.

        Extra details here.
        """

    @task
    def plain(ctx: Context) -> None:
        """Plain task."""

    collection.add_task(deploy)  # type: ignore[arg-type]
    collection.add_task(plain)  # type: ignore[arg-type]
    return collection


def _run_completion(collection: ToolkitCollection, argv: list[str]) -> str:
    program = TestingToolkitProgram(namespace=collection)
    stdout = io.StringIO()
    with redirect_stdout(stdout):
        try:
            program.run(argv)
        except (SystemExit, Exit):
            pass
    return stdout.getvalue()


def _capture_script(shell: str) -> str:
    stdout = io.StringIO()
    with redirect_stdout(stdout):
        ToolkitProgram(binary_names=["intk"]).run(
            ["intk", "--print-completion-script", shell], exit=False
        )
    return stdout.getvalue()


def test_fish_task_completions_include_descriptions(monkeypatch):
    monkeypatch.setenv("INVOKE_COMPLETE_SHELL", "fish")
    collection = _build_collection()

    output = _run_completion(collection, ["intk", "--complete", "--", "intk", ""])

    assert "deploy\tDeploy builds to production. Extra details here." in output
    assert "d\tDeploy builds to production. Extra details here." in output
    assert "plain\tPlain task." in output


def test_other_shell_task_completions_stay_plain(monkeypatch):
    monkeypatch.delenv("INVOKE_COMPLETE_SHELL", raising=False)
    collection = _build_collection()

    output = _run_completion(collection, ["intk", "--complete", "--", "intk", ""])

    assert "deploy" in output.splitlines()
    assert "plain" in output.splitlines()
    assert "\t" not in output


def test_fish_flag_completions_include_help(monkeypatch):
    monkeypatch.setenv("INVOKE_COMPLETE_SHELL", "fish")

    output = _run_completion(
        ToolkitCollection(), ["intk", "--complete", "--", "intk", "--"]
    )

    assert "--disable-status\tDisables the rich status context manager" in output


@pytest.mark.skipif(shutil.which("fish") is None, reason="fish is not installed")
def test_fish_script_marks_completion_requests(tmp_path):
    """Issue #77: a Fish request does not change direct completion later in the shell."""
    script = tmp_path / "intk.fish"
    script.write_text(_capture_script("fish"), encoding="utf-8")
    (tmp_path / "tasks.py").write_text(
        "from invoke_toolkit import task\n\n"
        "@task\n"
        "def deploy(ctx):\n"
        '    """Deploy approved builds to production."""\n',
        encoding="utf-8",
    )
    result = subprocess.run(
        [
            "fish",
            "--no-config",
            "-c",
            'source "$argv[1]"; complete -C "intk "; intk --complete -- intk ""',
            str(script),
        ],
        cwd=tmp_path,
        env={
            "PATH": os.pathsep.join(
                (str(Path(sys.executable).parent), os.environ["PATH"])
            ),
            "HOME": str(tmp_path),
            "XDG_CONFIG_HOME": str(tmp_path / "config"),
            "INVOKE_COMPLETION_DISABLE_PLUGINS": "1",
        },
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.stdout.splitlines() == [
        "deploy\tDeploy approved builds to production.",
        "deploy",
    ]


def test_strip_rich_markup_preserves_literal_brackets():
    assert _strip_rich_markup("[bold]done[/bold] [not-a-style]") == "done [not-a-style]"


@pytest.mark.skipif(shutil.which("fish") is None, reason="fish is not installed")
def test_generated_fish_script_is_syntactically_valid(tmp_path):
    script = tmp_path / "intk.fish"
    script.write_text(_capture_script("fish"), encoding="utf-8")

    subprocess.run(["fish", "-n", str(script)], check=True)
