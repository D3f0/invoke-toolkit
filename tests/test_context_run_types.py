"""The typed and documented forms of `ctx.run` keyword arguments."""

import inspect
import subprocess
import sys
import typing
from pathlib import Path

import invoke_toolkit
from invoke_toolkit.context.context import ToolkitContext
from invoke_toolkit.context.types import (
    AsyncContextRunProtocol,
    ContextRunProtocol,
    RunKwargs,
)


def _documented_options() -> dict[str, typing.Any]:
    """Return the protocol's documented keyword options."""
    hints = typing.get_type_hints(ContextRunProtocol.__call__, include_extras=True)
    params = inspect.signature(ContextRunProtocol.__call__).parameters
    return {
        name: hints[name]
        for name, param in params.items()
        if param.kind is inspect.Parameter.KEYWORD_ONLY
    }


def _unwrapped(annotation: typing.Any) -> typing.Any:
    """Strip `Annotated` metadata so types can be compared."""
    if typing.get_origin(annotation) is typing.Annotated:
        return typing.get_args(annotation)[0]
    return annotation


def test_run_kwargs_names_match_the_documented_protocol():
    assert set(RunKwargs.__annotations__) == set(_documented_options())


def test_run_kwargs_types_match_the_documented_protocol():
    mirrored = typing.get_type_hints(RunKwargs)
    for name, hint in _documented_options().items():
        assert _unwrapped(hint) == mirrored[name], name


def test_every_documented_option_carries_its_own_description():
    for name, hint in _documented_options().items():
        assert typing.get_origin(hint) is typing.Annotated, name
        assert typing.get_args(hint)[1].strip(), name


def test_ctx_run_and_run_async_use_the_typed_kwargs():
    for method in (ToolkitContext.run, ToolkitContext.run_async):
        annotation = inspect.signature(method).parameters["kwargs"].annotation
        assert typing.get_args(annotation) == (RunKwargs,), method.__name__


def test_module_level_run_uses_the_typed_kwargs():
    annotation = inspect.signature(invoke_toolkit.run).parameters["kwargs"].annotation
    assert typing.get_args(annotation) == (RunKwargs,)


def test_run_kwargs_is_public():
    assert invoke_toolkit.RunKwargs is RunKwargs
    assert "RunKwargs" in invoke_toolkit.__all__


def test_async_protocol_uses_the_typed_kwargs():
    annotation = (
        inspect.signature(AsyncContextRunProtocol.__call__)
        .parameters["kwargs"]
        .annotation
    )
    assert typing.get_args(annotation) == (RunKwargs,)


def test_run_documents_the_runner_as_the_shell_call_path():
    doc = inspect.getdoc(ToolkitContext.run) or ""
    assert "subprocess" in doc
    assert "python -m pydoc invoke_toolkit.context.types" in doc


def test_run_async_documents_its_rejected_options():
    doc = inspect.getdoc(ToolkitContext.run_async) or ""
    for rejected in ("asynchronous", "disown", "pty", "watchers", "echo_stdin"):
        assert rejected in doc


def test_wrong_option_value_type_is_rejected(tmp_path: Path):
    """The fixture proves the kwargs are checked, not `Any`."""
    source = Path(__file__).parent / "typecheck" / "run_kwargs_negative.py.fixture"
    target = tmp_path / "run_kwargs_negative.py"
    target.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-m", "ty", "check", "--python", sys.executable, str(target)],
        capture_output=True,
        text=True,
        check=False,
    )
    output = result.stdout + result.stderr
    assert result.returncode == 1, output
    assert "error[invalid-argument-type]" in output
