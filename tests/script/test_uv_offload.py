"""Exercise the installed intk CLI with synthetic task scripts."""

import importlib.util
import json
import os
import select
import shutil
import signal
import subprocess
import sys
import sysconfig
from pathlib import Path
from textwrap import dedent
from zipfile import ZipFile

import pytest

import invoke_toolkit

INTK = Path(sysconfig.get_path("scripts")) / "intk"
MODULE = "intk_fixture_dependency"


@pytest.fixture
def script_env(tmp_path):
    # Use the Toolkit code and runtime dependencies already installed for the
    # test suite; uv only needs to install the synthetic wheel under test.
    return {
        **{
            key: value
            for key, value in os.environ.items()
            if not key.startswith(("UV_", "INVOKE_")) and key != "VIRTUAL_ENV"
        },
        "UV_OFFLINE": "1",
        "UV_NO_INDEX": "1",
        "UV_NO_CONFIG": "1",
        "UV_PYTHON_DOWNLOADS": "never",
        "UV_PYTHON": sys.executable,
        "UV_CACHE_DIR": str(tmp_path / "uv-cache"),
        "PYTHONPATH": os.pathsep.join(
            (
                str(Path(invoke_toolkit.__file__).parent.parent),
                sysconfig.get_path("purelib"),
            )
        ),
        "DISABLE_RICH_TRACEBACK": "1",
        "NO_COLOR": "1",
    }


@pytest.fixture
def wheel(tmp_path):
    dist_info = f"{MODULE}-1.0.dist-info"
    files = {
        f"{MODULE}.py": 'GREETING = "from the wheel"\n',
        f"{dist_info}/METADATA": f"Metadata-Version: 2.1\nName: {MODULE}\nVersion: 1.0\n",
        f"{dist_info}/WHEEL": "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
    }
    record = f"{dist_info}/RECORD"
    files[record] = "".join(f"{name},,\n" for name in (*files, record))
    path = tmp_path / f"{MODULE}-1.0-py3-none-any.whl"
    with ZipFile(path, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return path


def _invoke(*args, cwd, env, stdin=None):
    return subprocess.run(
        [str(INTK), *args],
        cwd=cwd,
        env=env,
        input=stdin,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )


def _script(path, *, dependencies=(), code):
    path.write_text(
        f"# /// script\n# dependencies = {json.dumps(dependencies)}\n# ///\n"
        + dedent(code),
        encoding="utf-8",
    )
    return path


@pytest.fixture
def uv_available():
    if shutil.which("uv") is None:
        pytest.skip("uv is required to exercise a script environment")


def test_offload_lists_helps_and_runs_without_host_dependency(
    tmp_path, script_env, wheel, uv_available
):
    assert importlib.util.find_spec(MODULE) is None
    script_dir = tmp_path / "task files"
    script_dir.mkdir()
    path = _script(
        script_dir / "tasks.py",
        dependencies=[f"{MODULE} @ {wheel.as_uri()}"],
        code="""
            import sys
            from pathlib import Path

            from intk_fixture_dependency import GREETING
            from invoke_toolkit import script as run_tasks, task

            with Path('imports').open('a', encoding='utf-8') as log:
                log.write('imported\\n')

            @task
            async def greet(ctx, name):
                '''Read a greeting from the local wheel.'''
                print(GREETING, name, ctx.demo.greeting, input(), sep='|')
                print('task stderr', file=sys.stderr)
                raise SystemExit(23)

            if __name__ == '__main__':
                run_tasks()
        """,
    )
    (script_dir / "invoke.yaml").write_text("demo:\n  greeting: script directory\n")
    (tmp_path / "invoke.yaml").write_text("demo:\n  greeting: caller directory\n")
    (script_dir / "local_tasks.py").write_text(
        "raise AssertionError('not standalone')\n"
    )
    selector = ("--uv-script", str(path.relative_to(tmp_path)))

    host = _invoke("--list", cwd=script_dir, env=script_env)
    assert host.returncode != 0
    assert f"No module named '{MODULE}'" in host.stderr

    listing = _invoke(
        *selector, "--list", "--list-format", "json", cwd=tmp_path, env=script_env
    )
    assert listing.returncode == 0, listing.stderr
    assert [task["name"] for task in json.loads(listing.stdout)["tasks"]] == ["greet"]
    help_result = _invoke(*selector, "--help", "greet", cwd=tmp_path, env=script_env)
    assert help_result.returncode == 0, help_result.stderr
    assert "Read a greeting from the local wheel." in help_result.stdout
    assert "--name" in help_result.stdout
    core_help = _invoke(*selector, "--help", cwd=tmp_path, env=script_env)
    assert core_help.returncode == 0, core_help.stderr
    assert "Read a greeting from the local wheel." in core_help.stdout
    assert "--uv-script" not in core_help.stdout

    result = _invoke(
        f"--uv-script={path}",
        "greet",
        "--name",
        "A B; $HOME",
        cwd=tmp_path,
        env=script_env,
        stdin="from stdin\n",
    )
    assert result.returncode == 23, result.stderr
    assert result.stdout == "from the wheel|A B; $HOME|caller directory|from stdin\n"
    assert "task stderr" in result.stderr
    assert (tmp_path / "imports").read_text() == "imported\n" * 4
    host_after = _invoke("--list", cwd=script_dir, env=script_env)
    assert f"No module named '{MODULE}'" in host_after.stderr


@pytest.mark.parametrize(
    ("source", "diagnostic"),
    [
        ("# /// script\n# dependencies = [\n# ///\n", "invalid PEP 723"),
        ("# /// script\n# dependencies = [42]\n# ///\n", "invalid PEP 723"),
        (
            "# /// script\n# dependencies = []\n# ///\n\n# /// script\n# dependencies = []\n# ///\n",
            "invalid PEP 723",
        ),
        ("# /// script\n# dependencies = []\n", "no PEP 723"),
        ('DOC = """\n# /// script\n# dependencies = []\n# ///\n"""\n', "no PEP 723"),
    ],
    ids=["invalid-toml", "invalid-type", "duplicate", "unclosed", "string"],
)
def test_invalid_or_absent_metadata_is_reported_before_uv(
    tmp_path, script_env, source, diagnostic
):
    path = tmp_path / "tasks.py"
    path.write_text(
        source + "\nraise AssertionError('must not execute')\n", encoding="utf-8"
    )
    result = _invoke(
        "--uv-script", str(path), "--list", cwd=tmp_path, env={**script_env, "PATH": ""}
    )
    assert result.returncode == 1
    assert diagnostic in result.stderr
    assert "must not execute" not in result.stderr


def test_reports_missing_standalone_entry_without_importing(tmp_path, script_env):
    path = _script(
        tmp_path / "tasks.py",
        code="""
            from pathlib import Path
            from invoke_toolkit import script
            Path('imported').touch()

            def helper():
                script()
        """,
    )
    result = _invoke("--uv-script", str(path), "--list", cwd=tmp_path, env=script_env)
    assert result.returncode == 1
    assert "standalone" in result.stderr and "script()" in result.stderr
    assert not (tmp_path / "imported").exists()


def test_reports_missing_uv(tmp_path, script_env):
    path = _script(
        tmp_path / "tasks.py", code="from invoke_toolkit import script\nscript()\n"
    )
    empty = tmp_path / "bin"
    empty.mkdir()
    result = _invoke(
        "--uv-script",
        str(path),
        "--list",
        cwd=tmp_path,
        env={**script_env, "PATH": str(empty)},
    )
    assert result.returncode == 1
    assert "uv was not found" in result.stderr and "PATH" in result.stderr


def test_uv_resolution_failure_does_not_import_script(
    tmp_path, script_env, uv_available
):
    path = _script(
        tmp_path / "tasks.py",
        dependencies=[f"{MODULE}==1.0"],
        code="""
            from pathlib import Path
            from invoke_toolkit import script
            Path('imported').touch()
            script()
        """,
    )
    result = _invoke("--uv-script", str(path), "--list", cwd=tmp_path, env=script_env)
    assert result.returncode != 0
    assert "No solution found" in result.stderr
    assert not (tmp_path / "imported").exists()


def test_script_import_error_is_not_retried(tmp_path, script_env, uv_available):
    path = _script(
        tmp_path / "tasks.py",
        code="""
            from pathlib import Path
            from invoke_toolkit import script
            with Path('imports').open('a', encoding='utf-8') as log:
                log.write('attempt\\n')
            import intk_fixture_undeclared
            script()
        """,
    )
    result = _invoke("--uv-script", str(path), "--list", cwd=tmp_path, env=script_env)
    assert result.returncode != 0
    assert "No module named 'intk_fixture_undeclared'" in result.stderr
    assert (tmp_path / "imports").read_text() == "attempt\n"


def test_recursive_offload_is_rejected(tmp_path, script_env, uv_available):
    path = _script(
        tmp_path / "tasks.py",
        code=f"""
            import subprocess
            from pathlib import Path
            from invoke_toolkit import script, task

            @task
            def nested(ctx):
                path = Path('visits')
                if path.exists():
                    raise AssertionError('unexpected nested execution')
                path.touch()
                raise SystemExit(subprocess.call([{str(INTK)!r}, '--uv-script', __file__, 'nested']))

            script()
        """,
    )
    result = _invoke("--uv-script", str(path), "nested", cwd=tmp_path, env=script_env)
    assert result.returncode == 1
    assert "recursive uv delegation" in result.stderr
    assert "unexpected nested execution" not in result.stderr


def test_plain_collection_and_completion_do_not_need_uv(tmp_path, script_env):
    path = _script(
        tmp_path / "tasks.py",
        dependencies=[f"{MODULE}==1.0"],
        code="""
            from invoke_toolkit import script, task

            @task
            def regular(ctx):
                print('from the host')

            if __name__ == '__main__':
                script()
        """,
    )
    env = {**script_env, "PATH": ""}
    result = _invoke("regular", cwd=tmp_path, env=env)
    assert result.returncode == 0, result.stderr
    assert result.stdout == "from the host\n"
    complete = _invoke("--complete", "--", "intk", cwd=tmp_path, env=env)
    assert complete.returncode == 0, complete.stderr
    assert "regular" in complete.stdout.splitlines()
    opted_in = _invoke(
        "--uv-script", str(path), "--complete", "--", "intk", cwd=tmp_path, env=env
    )
    assert opted_in.returncode == 0, opted_in.stderr
    assert not opted_in.stdout
    assert not opted_in.stderr


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX process signals")
def test_interrupt_reaches_the_running_script(tmp_path, script_env, uv_available):
    path = _script(
        tmp_path / "tasks.py",
        code="""
            import time
            from pathlib import Path
            from invoke_toolkit import script, task

            @task
            def block(ctx):
                try:
                    print('ready', flush=True)
                    time.sleep(30)
                finally:
                    Path('stopped').touch()

            script()
        """,
    )
    with subprocess.Popen(
        [str(INTK), "--uv-script", str(path), "block"],
        cwd=tmp_path,
        env=script_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    ) as child:
        try:
            assert child.stdout is not None
            assert select.select([child.stdout], [], [], 10)[0], (
                "task never became ready"
            )
            assert child.stdout.readline() == b"ready\n"
            child.send_signal(signal.SIGINT)
            assert child.wait(timeout=5) != 0
            assert (tmp_path / "stopped").exists()
        finally:
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGKILL)
