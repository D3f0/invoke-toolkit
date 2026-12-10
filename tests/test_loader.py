from pathlib import Path
from textwrap import dedent
from typing import cast

import pytest
from invoke.runners import Result
from pytest import TempPathFactory

from invoke_toolkit import Context
from invoke_toolkit.loader.entrypoint import COLLECTION_ENTRY_POINT
from tests.conftest import add_entrypoint


@pytest.mark.skip(reason="API not yet defined")
def test_loader_from_entrypoints(
    package_in_venv, ctx: Context, tmp_path_factory: TempPathFactory
):
    """
    Checks that the project that have a pyproject.toml with some collections
    are loaded in the namespace
    """
    ctx.run("uv pip list | grep invoke-toolkit")
    plugin_src_root = tmp_path_factory.mktemp("package_1")
    name = "a_plugin"
    with ctx.cd(plugin_src_root):
        ctx.run(f"uv init --package {name} --python 3.11")
        result = cast(
            Result, ctx.run(f"find {plugin_src_root} -type f -name __init__.py")
        )
        plugin__init__loc = result.stdout.strip()
        plugin_package_path = plugin_src_root / name
        plugin__init__ = Path(plugin__init__loc)
        plugin__init__.write_text(
            dedent(
                """
                from invoke_toolkit import task, Context

                @task()
                def hello(ctx: Context):
                    ctx.run("echo hello")
                """
            ),
            encoding="utf-8",
        )

        plugin_toml_path = Path(plugin_package_path / "pyproject.toml")
        add_entrypoint(plugin_toml_path, COLLECTION_ENTRY_POINT, {name: name})

        with ctx.cd(plugin_package_path):
            res = cast(Result, ctx.run("uv venv && uv pip install -e .", warn=True))
            assert res.ok, res.stderr
        # import os

        # os.system(f"yazi {plugin_toml_path.parent}")
    result = cast(
        Result, ctx.run(f"uv pip install -e {plugin_package_path}", warn=True)
    )
    assert result.ok, "Failed to install editable plugin package"
    res = cast(Result, ctx.run("it -l", pty=False, warn=True))
    assert res.ok, res.stderr


def test_script_does_not_call_execute_again_when_called_from_entrypoint(
    tmp_path: Path, ctx
):
    tasks_py = tmp_path / "tasks.py"
    tasks_py.write_text(
        dedent("""
        from invoke_toolkit import Context, task, script

        @task()
        def foo(ctx: Context):
            ctx.run("echo hello")

        script()
        """)
    )
    with ctx.cd(tmp_path):
        result: Result = ctx.run("uv run intk foo 2>/dev/null", hide=True)
        assert result.stdout.strip() == "hello"
