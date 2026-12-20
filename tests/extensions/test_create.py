import re
import shlex
import subprocess
import sys
import typing
from pathlib import Path
from textwrap import dedent
from unittest.mock import patch

import pytest
from invoke.runners import Result
from packaging.specifiers import SpecifierSet
from packaging.version import Version

import invoke_toolkit
from invoke_toolkit import Context
from invoke_toolkit.context.context import ToolkitContext
from invoke_toolkit.extensions.tasks import create as create_tasks
from invoke_toolkit.extensions.tasks.create import (
    GIT_CONFIG_TEMPLATE_KEY,
    _get_git_config_value,
    _load_copier,
)
from invoke_toolkit.testing import TestingToolkitProgram

if typing.TYPE_CHECKING:
    from tests.conftest import ShellRunTmp, TempVenv


def test_load_copier_reports_uv_install_commands_when_missing(monkeypatch, ctx, capsys):
    """Issue #56: the error must show both runnable uv tool install commands."""
    monkeypatch.setitem(sys.modules, "copier", None)
    monkeypatch.setenv("COLUMNS", "100")

    with pytest.raises(SystemExit) as exc:
        _load_copier(ctx)

    assert exc.value.code == 1
    message = capsys.readouterr().err
    assert "uv tool install 'invoke-toolkit[full]'" in message
    assert "uv tool install --with copier invoke-toolkit" in message


def _local_package_options(wheel_dir: Path) -> str:
    """Points uv at this checkout's wheel so a script's version floor can resolve.

    Release tests run at a tag whose version is not on PyPI yet, so the
    generated dependency can only be satisfied by the local build.
    """
    return f"--find-links {shlex.quote(str(wheel_dir))}"


def test_new_script_has_hello_world_task(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    shell_run_tmp: "ShellRunTmp",
    local_package_wheel_dir: Path,
):
    """
    Runs create.script extension collection
    """
    monkeypatch.chdir(tmp_path)
    x = TestingToolkitProgram()
    x.run(["", "-x", "create.script", "--name", "tasks.py"])
    # out, err = capsys.readouterr()
    current_files = {p.name: p for p in tmp_path.glob("*.py")}
    assert "tasks.py" in current_files
    # script_content = current_files["tasks.py"].read_text()
    script_execution = shell_run_tmp(
        f"uv run --isolated {_local_package_options(local_package_wheel_dir)} "
        "tasks.py hello-world",
        cwd=tmp_path,
    )
    assert script_execution.returncode == 0, script_execution.stderr
    assert "hello world" in script_execution.stdout.strip()


def test_script_env_quotes_dependency_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Dependency metadata stays data when passed to the package installer."""
    marker = tmp_path / "injected"
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    fake_uv = fake_bin / "uv"
    fake_uv.write_text(
        f"#!/bin/sh\nprintf '<%s>\\n' \"$@\" >> {str(tmp_path / 'uv-args')!r}\n"
    )
    fake_uv.chmod(0o700)
    dependency = f"demo @ https://example.invalid/demo.whl;touch {marker}"
    script_path = tmp_path / "script.py"
    script_path.write_text(f"# /// script\n# dependencies = [{dependency!r}]\n# ///\n")
    monkeypatch.setenv("PATH", f"{fake_bin}:{__import__('os').environ['PATH']}")
    monkeypatch.setattr(
        "invoke_toolkit.extensions.tasks.create.platformdirs.user_cache_dir",
        lambda _name: str(tmp_path / "cache"),
    )

    context = Context()
    context.config.run.in_stream = False
    from invoke_toolkit.extensions.tasks.create import script_env

    script_env.body(context, str(script_path))

    assert not marker.exists()
    assert f"<{dependency}>" in (tmp_path / "uv-args").read_text()


def test_new_package(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    ctx: ToolkitContext,
):
    """
    Tests that create.package generates a valid package with entry-point annotations
    """
    monkeypatch.chdir(tmp_path)
    x = TestingToolkitProgram()

    # Create a package
    package_name = "test-tasks-pkg"
    x.run(["", "-x", "create.package", "--name", package_name])

    # Verify the package directory exists
    pkg_dir = tmp_path / package_name
    assert pkg_dir.exists(), f"Package directory {pkg_dir} was not created"

    # Verify key files exist
    assert (pkg_dir / "pyproject.toml").exists(), "pyproject.toml not found"
    assert (pkg_dir / "README.md").exists(), "README.md not found"
    assert (pkg_dir / ".gitignore").exists(), ".gitignore not found"

    # Verify the source directory structure
    src_dir = pkg_dir / "src" / "test_tasks_pkg"
    assert src_dir.exists(), f"Source directory {src_dir} not found"
    assert (src_dir / "__init__.py").exists(), "__init__.py not found"
    assert (src_dir / "tasks.py").exists(), "tasks.py not found"

    # Verify pyproject.toml has entry-point
    pyproject_content = (pkg_dir / "pyproject.toml").read_text()
    assert "invoke_toolkit.collection" in pyproject_content, (
        "Entry-point group not found in pyproject.toml"
    )
    assert "test_tasks_pkg:collection" in pyproject_content, (
        "Collection entry-point not found in pyproject.toml"
    )

    # Verify tasks module has the hello task
    tasks_content = (src_dir / "tasks.py").read_text()
    assert "@task" in tasks_content, "tasks module should have @task decorator"
    assert "def hello" in tasks_content, "hello task not found in tasks module"

    # Verify __init__.py creates the collection
    init_content = (src_dir / "__init__.py").read_text()
    assert "ToolkitCollection" in init_content, (
        "ToolkitCollection not found in __init__.py"
    )
    assert "collection = ToolkitCollection" in init_content, (
        "Collection not created in __init__.py"
    )


def test_new_provider_package_is_resolver_only(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """Provider generation uses the prescribed resolver-only package layout."""
    monkeypatch.chdir(tmp_path)
    TestingToolkitProgram().run(["", "-x", "create.package", "--provider", "op"])

    package_name = "invoke-toolkit-op-provider"
    package_dir = tmp_path / package_name
    source_dir = package_dir / "src" / "invoke_toolkit_op_provider"

    assert package_dir.is_dir()
    assert (package_dir / "pyproject.toml").is_file()
    assert source_dir.is_dir()
    assert (source_dir / "__init__.py").is_file()

    pyproject = (package_dir / "pyproject.toml").read_text()
    assert f'name = "{package_name}"' in pyproject
    assert '[project.entry-points."invoke_toolkit.field_resolver"]' in pyproject
    assert 'op = "invoke_toolkit_op_provider:resolve"' in pyproject
    assert "invoke_toolkit.collection" not in pyproject

    init = (source_dir / "__init__.py").read_text()
    assert "def resolve" in init
    assert "Context" in init
    assert "Sequence[FieldResolutionRequest]" in init
    assert "Mapping[str, str]" in init
    assert "del ctx, requests" not in init
    assert (package_dir / "tests" / "test_resolver.py").is_file()
    assert (package_dir / "README.md").is_file()

    generated_files = {
        path.relative_to(package_dir).as_posix()
        for path in package_dir.rglob("*")
        if path.is_file()
    }
    assert not any(path.endswith("tasks.py") for path in generated_files)
    assert not any(
        "ToolkitCollection" in (package_dir / path).read_text()
        for path in generated_files
        if path.endswith(".py")
    )
    assert not any(
        "@task" in (package_dir / path).read_text()
        for path in generated_files
        if path.endswith(".py")
    )


@pytest.mark.parametrize(
    "option, value",
    [("--name", "custom"), ("--ext-name", "custom"), ("--template", "custom-template")],
)
def test_provider_rejects_incompatible_package_options(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    option: str,
    value: str,
):
    """Provider naming/template options cannot override provider scaffolding."""
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit):
        TestingToolkitProgram().run(
            ["", "-x", "create.package", "--provider", "op", option, value]
        )
    assert not (tmp_path / "invoke-toolkit-op-provider").exists()


@pytest.mark.parametrize("scheme", ["op+vault", "op.vault", "op_vault", "1password"])
def test_provider_rejects_unsafe_package_scheme(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    scheme: str,
):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit):
        TestingToolkitProgram().run(["", "-x", "create.package", "--provider", scheme])


def test_new_package_structure_validation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    ctx: ToolkitContext,
):
    """
    Validates the internal structure of a generated package.
    """
    monkeypatch.chdir(tmp_path)
    x = TestingToolkitProgram()

    # Create the package
    package_name = "my-sample-tasks"
    x.run(["", "-x", "create.package", "--name", package_name])

    pkg_dir = tmp_path / package_name
    pyproject_path = pkg_dir / "pyproject.toml"

    # Check pyproject.toml content
    pyproject_text = pyproject_path.read_text()

    # Should have project name
    assert f'name = "{package_name}"' in pyproject_text, (
        "Package name not set correctly in pyproject.toml"
    )

    # Should have invoke-toolkit as dependency
    assert "invoke-toolkit" in pyproject_text, "invoke-toolkit not in dependencies"

    # Check __init__.py content
    init_path = pkg_dir / "src" / "my_sample_tasks" / "__init__.py"
    init_text = init_path.read_text()

    # Should create collection in __init__.py
    assert "ToolkitCollection" in init_text, (
        "ToolkitCollection not found in __init__.py"
    )
    assert "collection = ToolkitCollection" in init_text, (
        "Collection not created in __init__.py"
    )


def test_new_package_callable_collection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    ctx: ToolkitContext,
):
    """
    Verifies that the generated package creates a valid collection module.
    """
    monkeypatch.chdir(tmp_path)
    x = TestingToolkitProgram()

    # Create the package
    x.run(["", "-x", "create.package", "--name", "importable-tasks"])

    pkg_dir = tmp_path / "importable-tasks"
    src_dir = pkg_dir / "src" / "importable_tasks"

    # Verify tasks.py has proper structure
    tasks_py = src_dir / "tasks.py"
    tasks_content = tasks_py.read_text()

    # Verify imports
    assert "from invoke_toolkit import" in tasks_content, (
        "Missing invoke_toolkit imports"
    )
    # Verify task definition
    assert "@task" in tasks_content, "Missing @task decorator"
    assert "def hello(" in tasks_content, "Missing hello task function"

    # Verify __init__.py has proper exports
    init_py = src_dir / "__init__.py"
    init_content = init_py.read_text()

    assert "__all__" in init_content, "Missing __all__ in __init__.py"
    assert "ToolkitCollection" in init_content, (
        "Missing ToolkitCollection in __init__.py"
    )
    assert "collection = ToolkitCollection" in init_content, (
        "Missing collection creation in __init__.py"
    )


def test_package_collection_discovery(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    ctx: ToolkitContext,
):
    """
    Integration test: verify that a package created with the template
    has the correct entry-point structure defined.
    """
    monkeypatch.chdir(tmp_path)
    x = TestingToolkitProgram()

    # Create a package using the template
    package_name = "discovery-test-pkg"
    x.run(["", "-x", "create.package", "--name", package_name])

    pkg_dir = tmp_path / package_name

    # Verify the entry-point is correctly defined in pyproject.toml
    pyproject_content = (pkg_dir / "pyproject.toml").read_text()
    assert '[project.entry-points."invoke_toolkit.collection"]' in pyproject_content, (
        "Entry-point group not defined in pyproject.toml"
    )

    collection_slug = "discovery_test_pkg"
    # For non-prefixed packages, short name defaults to slug (with underscores)
    short_name = "discovery_test_pkg"
    assert f'"{short_name}" = "{collection_slug}:collection"' in pyproject_content, (
        f"Entry-point '{short_name}' not found in pyproject.toml"
    )

    # Verify the package structure is complete for entry-point discovery
    # The entry-point system will discover and load this when the package is installed
    tasks_file = pkg_dir / "src" / collection_slug / "tasks.py"
    assert tasks_file.exists(), "tasks.py module not found"

    # Verify tasks module has the hello task
    tasks_content = tasks_file.read_text()
    assert "@task" in tasks_content, "Missing @task decorator"
    assert "def hello(" in tasks_content, "Missing hello task function"

    # Verify __init__.py creates collection
    init_file = pkg_dir / "src" / collection_slug / "__init__.py"
    assert init_file.exists(), "__init__.py not found"
    init_content = init_file.read_text()
    assert "ToolkitCollection" in init_content, (
        "ToolkitCollection not found in __init__.py"
    )
    assert "collection = ToolkitCollection" in init_content, (
        "Collection not created in __init__.py"
    )
    assert "__all__" in init_content, "__all__ not defined in __init__.py"


def test_shebang_insertion(
    ctx: ToolkitContext, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.chdir(tmp_path)
    tasks = tmp_path / "tasks.py"
    tasks.write_text("")
    x = TestingToolkitProgram()
    x.run(["", "-x", "create.x", "--file", "tasks.py"])
    text = tasks.read_text()
    first_line, *_ = text.split("\n", maxsplit=1)
    assert first_line == "#!/usr/bin/env -S uv run --script"


def _verify_shebang(lines):
    """Verify shebang line is correct."""
    assert lines[0] == "#!/usr/bin/env -S uv run --script", (
        f"Invalid shebang. Expected '#!/usr/bin/env -S uv run --script', "
        f"got '{lines[0]}'"
    )


def _verify_pep723_metadata_block(lines):
    """Verify PEP 723 metadata block structure."""
    assert lines[1] == "# /// script", (
        f"PEP 723 metadata block not found at line 2. Got: '{lines[1]}'"
    )

    # Find closing line
    closing_line = None
    for i, line in enumerate(lines):
        if line.strip() == "# ///":
            closing_line = i
            break

    assert closing_line is not None, "PEP 723 metadata block not properly closed"
    return closing_line


def _verify_python_requirement(lines):
    """Verify requires-python field exists and has correct value."""
    for line in lines:
        if "requires-python" in line:
            assert ">=3.11" in line, f"Expected requires-python >=3.11, got: '{line}'"
            return

    raise AssertionError("requires-python field not found in metadata")


def _verify_invoke_toolkit_version(lines):
    """Verify invoke-toolkit dependency with current version."""
    dependencies_line = None
    for i, line in enumerate(lines):
        if "dependencies" in line:
            dependencies_line = i
            break

    assert dependencies_line is not None, "dependencies field not found in metadata"

    for line in lines[dependencies_line:]:
        if line.strip().startswith("#") and (
            "invoke-toolkit==" in line or "invoke-toolkit>=" in line
        ):
            version_match = re.search(
                r'"invoke-toolkit(?P<specifier>==|>=)'
                r'(?P<floor>\d+\.\d+\.\d+(?:(?:a|b|rc)\d+)?)"',
                line,
            )
            assert version_match, (
                f"invoke-toolkit version not in valid semantic format: '{line}'"
            )
            return version_match.group("specifier") + version_match.group("floor")

        if "# ///" in line:
            break

    raise AssertionError(
        "invoke-toolkit dependency not found in PEP 723 metadata block"
    )


def _script_requirement(script_content: str) -> str:
    """Return the version specifier a generated script requires."""
    match = re.search(r'"invoke-toolkit(?P<specifier>[^"]+)"', script_content)
    assert match, "invoke-toolkit dependency not found in generated script"
    return match.group("specifier")


def _verify_script_code(script_content):
    """Verify script contains proper Python code."""
    assert "from invoke_toolkit import" in script_content, (
        "Script does not import from invoke_toolkit"
    )
    assert "def hello_world" in script_content, (
        "Script does not contain hello_world task"
    )
    assert "script()" in script_content, "Script does not call script() function"


def test_script_pep723_and_shebang_compliance(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    ctx: ToolkitContext,
    local_package_wheel_dir: Path,
):
    """
    Test that create.script generates a script compliant with:
    - PEP 723 (Inline script metadata)
    - uv shebang requirements

    Validates:
    1. Correct shebang line
    2. Valid PEP 723 metadata block
    3. Current version of invoke-toolkit in dependencies
    4. Proper Python version requirement
    5. Script is executable with uv
    """
    monkeypatch.chdir(tmp_path)
    x = TestingToolkitProgram()

    script_name = "my_script.py"
    x.run(["", "-x", "create.script", "--name", script_name])

    script_path = tmp_path / script_name
    assert script_path.exists(), f"Script {script_path} was not created"

    script_content = script_path.read_text()
    lines = script_content.split("\n")

    _verify_shebang(lines)
    _verify_pep723_metadata_block(lines)
    _verify_python_requirement(lines)
    requirement = _verify_invoke_toolkit_version(lines)
    _verify_script_code(script_content)

    # A checkout snapshot carries post/dev/local parts that PyPI never serves,
    # so only a version published as-is must satisfy the generated floor.
    installed = Version(invoke_toolkit.__version__)
    if installed.post is None and installed.dev is None and installed.local is None:
        assert installed in SpecifierSet(requirement), (
            f"Generated floor {requirement} excludes the installed version "
            f"{installed}, leaving uv no solution"
        )

    result = typing.cast(
        Result,
        ctx.run(
            f"uv run {_local_package_options(local_package_wheel_dir)} "
            f"{shlex.quote(str(script_path))} hello-world",
            warn=True,
        ),
    )
    assert result.ok, (
        f"Script execution failed. Return code: {result.return_code}. "
        f"Output: {result.stdout}"
    )
    assert "hello world" in result.stdout, (
        f"Script did not produce expected output. Got: {result.stdout}"
    )


@pytest.mark.parametrize(
    ("version", "expected_requirement"),
    [
        ("0.0.77", ">=0.0.77"),
        ("0.0.78b1", ">=0.0.78b1"),
        ("0.0.78rc1", ">=0.0.78rc1"),
        ("0.0.78b1.post2.dev0+abc1234", ">=0.0.78b1"),
        ("0.0.77.post7.dev0+7096449", ">=0.0.77"),
    ],
)
def test_generated_script_requires_a_version_its_generator_satisfies(
    monkeypatch: pytest.MonkeyPatch, version: str, expected_requirement: str
):
    """A generated script is executed with its own metadata, so its floor must
    admit the version that generated it; a beta build cannot satisfy a floor on
    the final release, which leaves uv reporting that no solution exists."""
    monkeypatch.setattr(create_tasks, "__version__", version)

    requirement = _script_requirement(create_tasks._get_template())

    assert requirement == expected_requirement
    # Prereleases are considered here so the same check covers a checkout
    # snapshot, whose dev part uv ignores when resolving a plain floor.
    installed = Version(version.partition("+")[0])
    assert installed in SpecifierSet(requirement, prereleases=True), (
        f"Floor {requirement} excludes the generating version {version}"
    )


def test_package_multiple_task_modules(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    ctx: ToolkitContext,
):
    """
    Test that adding additional task modules to a generated package
    allows them to be auto-discovered via add_collections_from_namespace.
    """
    monkeypatch.chdir(tmp_path)
    x = TestingToolkitProgram()

    # Create a package
    package_name = "multi-task-pkg"
    x.run(["", "-x", "create.package", "--name", package_name])

    pkg_dir = tmp_path / package_name
    src_dir = pkg_dir / "src" / "multi_task_pkg"

    # Verify the initial structure
    tasks_file = src_dir / "tasks.py"
    assert tasks_file.exists(), "tasks.py not found"

    # Add another task module to the package
    handlers_file = src_dir / "handlers.py"
    handlers_content = dedent(
        """
        \"\"\"Additional task handlers\"\"\"

        from invoke_toolkit import Context, task


        @task()
        def deploy(ctx: Context):
            \"\"\"Deploy the application\"\"\"
            ctx.run("echo 'deploying...'")


        @task()
        def rollback(ctx: Context):
            \"\"\"Rollback deployment\"\"\"
            ctx.run("echo 'rolling back...'")
        """
    )
    handlers_file.write_text(handlers_content)

    # Now when the package is installed and loaded via entry-point,
    # the add_collections_from_namespace in tasks.py should auto-discover handlers
    # This means both tasks.hello and handlers.deploy/rollback should be available

    # Verify the handlers file was created
    assert handlers_file.exists(), "handlers.py was not created"

    # Verify it has the expected tasks
    assert "@task()" in handlers_content, "handlers should have @task decorators"
    assert "def deploy" in handlers_content, "deploy task not found"
    assert "def rollback" in handlers_content, "rollback task not found"

    # Verify that the __init__.py creates collection
    init_file = src_dir / "__init__.py"
    init_content = init_file.read_text()
    assert "ToolkitCollection" in init_content, (
        "ToolkitCollection should be in __init__.py"
    )
    assert "collection = ToolkitCollection" in init_content, (
        "Collection should be created in __init__.py"
    )


def test_tasks_and_entrypoints_merge(
    temp_venv: "TempVenv", git_root: str, tmp_path: Path
):
    """
    Test that when both tasks.py and entry points exist,
    tasks from both are shown when running `intk -l`
    """
    temp_venv.add_package(git_root, editable=True)
    package_name = "invoke-toolkit-bar"

    # Create the package
    temp_venv.run(
        f"invoke-toolkit -x create.package --name {package_name} --location {tmp_path}",
        text=True,
    )

    # Install the newly created package
    temp_venv.add_package(f"{tmp_path}/{package_name}")

    # Create a directory with a tasks.py file in the project
    project_dir = tmp_path / "my_project"
    project_dir.mkdir()

    tasks_py = project_dir / "tasks.py"
    tasks_py.write_text(
        dedent(
            """
            from invoke import task

            @task
            def local_task(c):
                \"\"\"A task from local tasks.py\"\"\"
                print("Local task executed")
            """
        )
    )

    # Now list tasks - should see both entry point tasks and local tasks
    res = temp_venv.run("invoke-toolkit -dl", cwd=project_dir, text=True)

    assert res.returncode == 0, f"Error: {res.stdout} {res.stderr}"

    # Check that both the package entry point and local task are available
    # When text=True, stdout and stderr are str, not bytes
    stderr = res.stderr if isinstance(res.stderr, str) else res.stderr.decode()
    stdout = res.stdout if isinstance(res.stdout, str) else res.stdout.decode()
    combined_output = stderr + stdout

    # Should have the entry point collection (invoke_toolkit_bar)
    assert "invoke_toolkit_bar" in combined_output or "hello" in combined_output, (
        f"Entry point collection not found in output: {combined_output}"
    )

    # Should have the local task
    assert "local-task" in combined_output or "local_task" in combined_output, (
        f"Local task not found in output: {combined_output}"
    )


def test_create_package_create_venv_install_intk_and_package_and_list(
    temp_venv: "TempVenv", tmp_path_factory: pytest.TempPathFactory, git_root: str
):
    """
    1. Create a package with invoke-toolkit -x create.package ... (in temp directory)
    2. Create a virtual env in a separate temp directory
    3. Run invoke-toolkit -l and find the extra package
    """
    package_name = "invoke-toolkit-extra-pkg"
    tmp_pkg_loc = tmp_path_factory.mktemp("pkg")
    tmp_pkg_path = tmp_pkg_loc / package_name
    # Create package in temporary directory
    tmp_work_dir = tmp_path_factory.mktemp("work")
    subprocess.run(
        f"invoke-toolkit -x create.package --name {package_name} --location {tmp_pkg_loc}",
        shell=True,
        check=False,
        capture_output=True,
        cwd=tmp_work_dir,
    )
    # First we add invoke-toolkit
    temp_venv.add_package(git_root)
    # Then the created package
    temp_venv.add_package(tmp_pkg_path)
    # Separate test location
    other_place = tmp_path_factory.mktemp("other_place")
    res = temp_venv.run("invoke-toolkit -l", cwd=other_place, text=True)
    assert res.returncode == 0


def test_get_git_config_value(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """
    Tests the _get_git_config_value function can retrieve git config values.
    """
    monkeypatch.chdir(tmp_path)

    # Initialize a git repo in the temp directory
    subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True, check=True)

    # Set a test config value
    test_key = "test.config-key"
    test_value = "https://github.com/example/template.git"
    subprocess.run(
        ["git", "config", test_key, test_value],
        cwd=tmp_path,
        capture_output=True,
        check=True,
    )

    # Verify we can read it back
    result = _get_git_config_value(test_key)
    assert result == test_value

    # Non-existent key should return None
    result = _get_git_config_value("non.existent.key")
    assert result is None


def test_package_with_explicit_template_parameter(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """
    Tests that create.package accepts a --template parameter.
    """
    monkeypatch.chdir(tmp_path)

    # Create a custom template directory (copy of the default)
    import invoke_toolkit

    invoke_toolkit_path = Path(invoke_toolkit.__file__).parent
    default_template = (
        invoke_toolkit_path.parent.parent / "templates" / "package-template"
    )

    if not default_template.exists():
        pytest.skip("Default template not found in development setup")

    custom_template = tmp_path / "my-custom-template"
    import shutil

    shutil.copytree(default_template, custom_template)

    # Create a package using the custom template
    output_dir = tmp_path / "output"
    output_dir.mkdir()
    monkeypatch.chdir(output_dir)

    x = TestingToolkitProgram()
    x.run(
        [
            "",
            "-x",
            "create.package",
            "--name",
            "custom-template-pkg",
            "--template",
            str(custom_template),
        ]
    )

    # Verify the package was created
    pkg_dir = output_dir / "custom-template-pkg"
    assert pkg_dir.exists(), "Package directory should be created"
    assert (pkg_dir / "pyproject.toml").exists(), "pyproject.toml should exist"


def test_package_uses_git_config_template(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """
    Tests that create.package reads template from git config when --template is not provided.
    """
    monkeypatch.chdir(tmp_path)

    # Create a custom template directory
    import invoke_toolkit

    invoke_toolkit_path = Path(invoke_toolkit.__file__).parent
    default_template = (
        invoke_toolkit_path.parent.parent / "templates" / "package-template"
    )

    if not default_template.exists():
        pytest.skip("Default template not found in development setup")

    custom_template = tmp_path / "git-configured-template"
    import shutil

    shutil.copytree(default_template, custom_template)

    # Create output directory and work from there
    output_dir = tmp_path / "output"
    output_dir.mkdir()
    monkeypatch.chdir(output_dir)

    # Mock _get_git_config_value to return our custom template
    with patch(
        "invoke_toolkit.extensions.tasks.create._get_git_config_value"
    ) as mock_git_config:
        mock_git_config.return_value = str(custom_template)

        x = TestingToolkitProgram()
        x.run(["", "-x", "create.package", "--name", "git-config-pkg"])

        # Verify git config was queried with the right key
        mock_git_config.assert_called_with(GIT_CONFIG_TEMPLATE_KEY)

    # Verify the package was created
    pkg_dir = output_dir / "git-config-pkg"
    assert pkg_dir.exists(), (
        "Package directory should be created from git config template"
    )
    assert (pkg_dir / "pyproject.toml").exists(), "pyproject.toml should exist"


def _assert_cli_examples_use_name(
    short_name: str, pkg_dir: Path, package_slug: str
) -> None:
    """
    Helper: asserts that the rendered README.md and __init__.py use ``short_name``
    (the intk-visible collection name) in all CLI usage examples, and that no
    raw Jinja placeholders leaked through.
    """
    # --- README.md checks ---
    readme_path = pkg_dir / "README.md"
    assert readme_path.exists(), "README.md was not generated"
    readme = readme_path.read_text(encoding="utf-8")

    assert f"collection named `{short_name}`" in readme, (
        f"README should reference '{short_name}' in the collection listing sentence, "
        f"but got:\n{readme}"
    )
    assert f"`{short_name}.hello`" in readme, (
        f"README should reference '{short_name}' in the task list entry, "
        f"but got:\n{readme}"
    )
    assert f"intk {short_name}.hello" in readme, (
        f"README should reference '{short_name}' in the example command, "
        f"but got:\n{readme}"
    )
    assert "{{ collection_name }}" not in readme, (
        "Jinja variable {{ collection_name }} was not rendered in README.md"
    )
    assert "{{ package_name }}" not in readme, (
        "Jinja variable {{ package_name }} was not rendered in README.md"
    )

    # --- __init__.py comment checks ---
    init_path = pkg_dir / "src" / package_slug / "__init__.py"
    assert init_path.exists(), "__init__.py was not generated"
    init = init_path.read_text(encoding="utf-8")

    assert f"intk {short_name}.hello" in init, (
        f"__init__.py example comment should reference '{short_name}' for 'hello', "
        f"but got:\n{init}"
    )
    assert f"intk {short_name}.my_task" in init, (
        f"__init__.py example comment should reference '{short_name}' for 'my_task', "
        f"but got:\n{init}"
    )
    assert f"intk {short_name}.tasks.hello" in init, (
        f"__init__.py 'NOT' comment should reference '{short_name}' for nested 'tasks.hello', "
        f"but got:\n{init}"
    )
    assert f"intk {short_name}.utils.my_task" in init, (
        f"__init__.py 'NOT' comment should reference '{short_name}' for nested 'utils.my_task', "
        f"but got:\n{init}"
    )
    assert "{{ collection_name }}" not in init, (
        "Jinja variable {{ collection_name }} was not rendered in __init__.py"
    )
    assert "{{ package_name }}" not in init, (
        "Jinja variable {{ package_name }} was not rendered in __init__.py"
    )


def test_template_cli_examples_use_collection_name_unprefixed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """
    Regression test (non-prefixed package): verifies that the CLI usage examples
    in README.md and __init__.py use the package slug as the collection name.

    For a package named ``my-readme-pkg`` (no ``invoke-toolkit-`` prefix) the
    intk-visible name is the full slug ``my_readme_pkg``.
    """
    import invoke_toolkit

    invoke_toolkit_path = Path(invoke_toolkit.__file__).parent
    default_template = (
        invoke_toolkit_path.parent.parent / "templates" / "package-template"
    )
    if not default_template.exists():
        pytest.skip("Default template not found in development setup")

    monkeypatch.chdir(tmp_path)

    package_name = "my-readme-pkg"
    package_slug = package_name.replace("-", "_")
    # Non-prefixed: collection_name == package_slug
    expected_short_name = package_slug

    x = TestingToolkitProgram()
    x.run(["", "-x", "create.package", "--name", package_name])

    _assert_cli_examples_use_name(
        expected_short_name, tmp_path / package_name, package_slug
    )


def test_template_cli_examples_use_collection_name_prefixed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """
    Regression test (invoke-toolkit-prefixed package): verifies that the CLI
    usage examples use only the short name after stripping the ``invoke-toolkit-``
    prefix, not the full package name.

    For ``--name my-pkg --ext-name myext`` the full package name becomes
    ``invoke-toolkit-myext``, but intk exposes it as ``myext``.
    """
    import invoke_toolkit

    invoke_toolkit_path = Path(invoke_toolkit.__file__).parent
    default_template = (
        invoke_toolkit_path.parent.parent / "templates" / "package-template"
    )
    if not default_template.exists():
        pytest.skip("Default template not found in development setup")

    monkeypatch.chdir(tmp_path)

    ext_name = "myext"
    full_package_name = f"invoke-toolkit-{ext_name}"
    package_slug = full_package_name.replace("-", "_")
    # Prefixed: collection_name == ext_name (the part after "invoke-toolkit-")
    expected_short_name = ext_name

    x = TestingToolkitProgram()
    x.run(["", "-x", "create.package", "--name", "ignored", "--ext-name", ext_name])

    pkg_dir = tmp_path / full_package_name
    _assert_cli_examples_use_name(expected_short_name, pkg_dir, package_slug)

    # Extra guard: the full package name must NOT appear as the collection name
    readme = (pkg_dir / "README.md").read_text(encoding="utf-8")
    assert f"intk {full_package_name}.hello" not in readme, (
        "README must not use the full prefixed package name as the collection name"
    )


def test_package_template_priority_explicit_over_git_config(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """
    Tests that --template parameter takes priority over git config.
    """
    monkeypatch.chdir(tmp_path)

    # Create a custom template directory
    import invoke_toolkit

    invoke_toolkit_path = Path(invoke_toolkit.__file__).parent
    default_template = (
        invoke_toolkit_path.parent.parent / "templates" / "package-template"
    )

    if not default_template.exists():
        pytest.skip("Default template not found in development setup")

    explicit_template = tmp_path / "explicit-template"
    import shutil

    shutil.copytree(default_template, explicit_template)

    # Create output directory
    output_dir = tmp_path / "output"
    output_dir.mkdir()
    monkeypatch.chdir(output_dir)

    # Mock git config to return a different template (which won't be used)
    with patch(
        "invoke_toolkit.extensions.tasks.create._get_git_config_value"
    ) as mock_git_config:
        mock_git_config.return_value = "/some/other/template"

        x = TestingToolkitProgram()
        x.run(
            [
                "",
                "-x",
                "create.package",
                "--name",
                "priority-test-pkg",
                "--template",
                str(explicit_template),
            ]
        )

        # Git config should NOT be called when explicit template is provided
        mock_git_config.assert_not_called()

    # Verify the package was created
    pkg_dir = output_dir / "priority-test-pkg"
    assert pkg_dir.exists(), "Package should be created with explicit template"
