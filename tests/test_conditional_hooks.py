import asyncio
from io import StringIO
from pathlib import Path

import pytest
from invoke.exceptions import Exit
from rich.live import Live

from invoke_toolkit import Context, Field, call, task
from invoke_toolkit.collections import ToolkitCollection
from invoke_toolkit.config import ToolkitConfig
from invoke_toolkit.executor import ToolkitExecutor
from invoke_toolkit.output import get_console
from invoke_toolkit.testing import TestingToolkitProgram


def test_default_cli_task_awaits_nested_conditional_hooks():
    events = []

    @task
    def local(ctx: Context):
        events.append("local")
        return False

    @task
    async def remote(ctx: Context, server: str):
        await asyncio.sleep(0)
        events.append(server)
        return True

    @task(pre=[local | call(remote, "remote")])
    def prepare(ctx: Context):
        events.append("prepare")

    @task(default=True, pre=[prepare])
    def deploy(ctx: Context):
        events.append("deploy")

    TestingToolkitProgram(namespace=ToolkitCollection("test", deploy)).run(["intk"])
    assert events == ["local", "remote", "prepare", "deploy"]


def test_short_circuit_does_not_resolve_fields_or_seed_dedupe():
    events = []

    def resolve(ctx):
        events.append("resolve")
        return "value"

    @task
    def skipped(ctx: Context, value: str = Field(default_factory=resolve)):
        events.append(value)
        return True

    @task
    def yes(ctx: Context):
        events.append("yes")
        return True

    @task
    def no(ctx: Context):
        events.append("no")
        return False

    @task(pre=[(no & skipped) | (yes & (yes | skipped))], post=[skipped, skipped])
    def main(ctx: Context):
        events.append("main")

    ToolkitExecutor(ToolkitCollection("test", main)).execute("main")
    assert events == ["no", "yes", "yes", "main", "resolve", "value"]


@pytest.mark.parametrize("phase", ["pre", "post"])
def test_false_group_fails_invocation_at_hook_position(phase, capsys):
    events = []

    @task
    def no(ctx: Context):
        events.append("no")
        return False

    @task
    def unreachable(ctx: Context):
        pytest.fail("AND evaluated its right side after False")

    condition = no & unreachable

    @task(
        pre=[condition] if phase == "pre" else None,
        post=[condition] if phase == "post" else None,
    )
    def main(ctx: Context):
        events.append("main")

    with pytest.raises(SystemExit) as error:
        program = TestingToolkitProgram(namespace=ToolkitCollection("test", main))
        program.run(["intk", "main"], exit=True)
    assert isinstance(error.value, SystemExit)
    assert error.value.code == 1
    assert f"{phase} condition" in capsys.readouterr().err
    assert events == (["no"] if phase == "pre" else ["main", "no"])


@pytest.mark.parametrize("left_result", [True, False])
def test_checks_isolate_nested_config_on_success_and_fallback(left_result):
    @task
    def mutate(ctx: Context):
        ctx.config.extra = True
        ctx.config.data.rows[0]["value"] = "changed"
        return left_result

    @task
    def read(ctx: Context):
        assert "extra" not in ctx.config
        assert ctx.config.data.rows == [{"value": "original"}]
        # The implicit None return also counts as success.

    condition = mutate & read if left_result else mutate | read

    @task(pre=[condition])
    def main(ctx: Context):
        read(ctx)

    config = ToolkitConfig(overrides={"data": {"rows": [{"value": "original"}]}})
    ToolkitExecutor(ToolkitCollection("test", main), config).execute("main")
    assert config.data.rows == [{"value": "original"}]


def test_parameterized_checks_and_ordinary_hooks_keep_separate_dedupe():
    events = []

    @task
    def check(ctx: Context, label: str, *, accepted: bool = False):
        events.append(label)
        return accepted

    ordinary = call(check, "ordinary", accepted=False)

    @task(
        pre=[ordinary, call(check, "left") | call(check, "right", accepted=True)],
        post=[ordinary],
    )
    def main(ctx: Context):
        events.append("main")

    ToolkitExecutor(ToolkitCollection("test", main)).execute("main")
    assert events == ["ordinary", "left", "right", "main"]


@pytest.fixture
def terminal(monkeypatch):
    output = StringIO()
    # Use the actual toolkit consoles with terminal streams and real Rich Live rendering.
    for console, file in [
        (get_console("err"), output),
        (get_console("out"), StringIO()),
    ]:
        monkeypatch.setattr(console, "_file", file)
        monkeypatch.setattr(console, "_force_terminal", True)
        monkeypatch.setattr(console, "is_interactive", True)
        monkeypatch.setattr(console, "no_color", False)
        monkeypatch.setattr(console, "_environ", {"TERM": "xterm"})
    return output


@pytest.mark.parametrize("failure", ["false", "exception", "cancelled"])
def test_failed_checks_close_terminal_status_and_clean_pipeline(failure, terminal):
    paths = []

    def resolve(ctx, requests):
        return {request.parameter: "value" for request in requests}

    @task
    async def check(
        ctx: Context,
        resolved: Path = Field(default="test://resolve", resolver=resolve),  # ty: ignore[no-matching-overload]
    ):
        paths.append(resolved)
        assert resolved.read_text() == "value"
        ctx.print_err("after entering check")
        if failure == "cancelled":
            worker = asyncio.current_task()
            assert worker is not None
            worker.cancel()
            await asyncio.sleep(0)
        if failure == "exception":
            raise RuntimeError("check failed")
        return False

    @task
    def fallback(ctx: Context):
        pytest.fail("failure must not run the other branch")

    condition = check & fallback if failure == "false" else check | fallback

    @task(pre=[condition])
    def main(ctx: Context):
        pytest.fail("failure must stop the main task")

    executor = ToolkitExecutor(ToolkitCollection("test", main))
    errors = {
        "false": Exit,
        "exception": RuntimeError,
        "cancelled": asyncio.CancelledError,
    }
    with pytest.raises(errors[failure]):
        asyncio.run(executor.execute_async("main"))
    assert paths and not paths[0].exists()
    assert "Checking check" in terminal.getvalue()
    assert "\x1b[?25h" in terminal.getvalue()
    get_console().print("after invocation")
    assert terminal.getvalue().endswith("after invocation\n")


@pytest.mark.parametrize("external_live", [False, True])
def test_rich_condition_progress_coexists_with_check_status(external_live, terminal):
    @task
    def check(ctx: Context):
        with ctx.status("inner status"):
            ctx.print_err("inside check")
        return True

    @task
    def ready(ctx: Context):
        ctx.print_err("inside ready")
        return True

    @task(pre=[check & ready])
    def main(ctx: Context):
        ctx.print_err("after checks")

    config = ToolkitConfig(overrides={"show_command_output": True})
    executor = ToolkitExecutor(ToolkitCollection("test", main), config)
    if external_live:
        with Live("existing display", console=get_console("out")):
            executor.execute("main")
    else:
        executor.execute("main")
    text = terminal.getvalue()
    assert "inside check" in text and "after checks" in text
    if external_live:
        assert "Checking" not in text
        assert "\x1b[?25l" not in text
    else:
        assert "Checking check" in text and "Checking ready" in text
        assert "inner status" in text
        assert text.count("\x1b[?25l") == text.count("\x1b[?25h") == 1


@pytest.mark.parametrize("mode", ["redirected", "disabled"])
def test_conditional_progress_does_not_pollute_stdout(mode, request, capsys):
    output = request.getfixturevalue("terminal") if mode == "disabled" else None

    @task
    def check(ctx: Context):
        return True

    @task(pre=[check & check], autoprint=True)
    def main(ctx: Context):
        return '{"ready": true}'

    args = (
        ["intk", "--disable-status", "main"] if mode == "disabled" else ["intk", "main"]
    )
    TestingToolkitProgram(namespace=ToolkitCollection("test", main)).run(args)
    assert capsys.readouterr() == ('{"ready": true}\n', "")
    if output is not None:
        assert output.getvalue() == ""
