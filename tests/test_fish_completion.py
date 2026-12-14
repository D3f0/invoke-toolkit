"""Tests for Fish completion help descriptions."""

import io
import shutil
import subprocess
from contextlib import redirect_stdout

import pytest
from invoke.exceptions import Exit

from invoke_toolkit import Context, task
from invoke_toolkit.collections import ToolkitCollection
from invoke_toolkit.completion import _strip_rich_markup
from invoke_toolkit.program.program import _print_completion_script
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
        _print_completion_script(shell, ["intk"])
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


def test_fish_script_marks_completion_requests(monkeypatch):
    monkeypatch.delenv("INVOKE_COMPLETE_SHELL", raising=False)

    fish_script = _capture_script("fish")
    assert "env INVOKE_COMPLETE_SHELL=fish intk --complete --" in fish_script
    assert "--arguments '(__complete_intk)'" in fish_script

    bash_script = _capture_script("bash")
    assert "INVOKE_COMPLETE_SHELL" not in bash_script
    assert "complete -F _complete_intk -o default intk" in bash_script


def test_strip_rich_markup_preserves_literal_brackets():
    assert _strip_rich_markup("[bold]done[/bold] [not-a-style]") == "done [not-a-style]"


@pytest.mark.skipif(shutil.which("fish") is None, reason="fish is not installed")
def test_generated_fish_script_is_syntactically_valid(tmp_path):
    script = tmp_path / "intk.fish"
    script.write_text(_capture_script("fish"), encoding="utf-8")

    subprocess.run(["fish", "-n", str(script)], check=True)
