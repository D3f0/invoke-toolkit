import json
import re
import shlex
import subprocess
import sys
from pathlib import Path
from shutil import which
from typing import Annotated, Any, cast

from invoke.runners import Result
from invoke.util import debug
from rich.prompt import Prompt

from invoke_toolkit import Context, task
from invoke_toolkit.extensions.uv_tools import active_tool, installed_plugins

try:
    _repo_root = Path(
        subprocess.check_output("git rev-parse --show-toplevel", shell=True)
        .strip()
        .decode()
    )
except subprocess.SubprocessError:
    _repo_root = Path()

REPO_ROOT: Path = _repo_root


def _uv_tool_summary() -> str:
    tool = active_tool()
    if tool is None:
        return ""
    plugins = installed_plugins()
    plugin_text = (
        ", ".join(
            f"{plugin.name} {plugin.version or 'version unavailable'}"
            for plugin in plugins
        )
        or "no invoke-toolkit plugins"
    )
    return f" (uv tool; plugins: {plugin_text})"


@task(default=True, autoprint=True, aliases=["v"])
def version(
    ctx: Context,
):
    """Shows package version (git based), including uv tool plugins when detectable."""
    with ctx.cd(REPO_ROOT):
        with ctx.status("Computing version from SCM"):
            result = cast(
                Result,
                ctx.run(
                    "uvx --with uv-dynamic-versioning hatchling version",
                    hide=not ctx.config.run.echo,
                ),
            )
            version_text = result.stdout.strip()
    return version_text + _uv_tool_summary()


@task(autoprint=True)
def build(
    ctx: Context,
    target_: Annotated[list, "Target format"] = [],  # pylint: disable=dangerous-default-value
    output: Annotated[str, "Output directory, by default is ./dist/"] = "./dist/",
):
    """Builds distributable package"""
    with ctx.cd(REPO_ROOT):
        args = ""
        if isinstance(target_, list):
            target = " ".join(f"-t {t}" for t in target_)
            args = f"{args} {target}"
        elif target_:
            args = f"{args} -t {target_}"
        if output:
            args = f"{args} -d {output}"

        result = cast(
            Result,
            ctx.run(
                f"uvx --with uv-dynamic-versioning hatchling build {args}",
                hide=not ctx.config.run.echo,
            ),
        )
        return result.stderr.strip()


@task()
def clean(ctx: Context):
    """Cleans dist"""
    with ctx.cd(REPO_ROOT):
        ctx.run(r"rm -rf ./dist/*.{tar.gz,whl}")


@task()
def show_package_files(ctx: Context, file_type="whl"):
    """Shows the contents of the latest package"""
    with ctx.cd(REPO_ROOT / "dist"):
        ls = cast(
            Result,
            ctx.run(f"ls -t *.{file_type}", warn=True, echo=ctx.config.run.echo),
        )
        if not ls.ok:
            ctx.rich_exit(
                f"Couldn't find any package files of type [red]{file_type}[/red]"
            )
        newest_pkg, *_ = ls.stdout.splitlines()
        ctx.run(f"tar tvf {newest_pkg}")


@task(aliases=["t"])
def test(
    ctx: Context,
    debug_: Annotated[
        bool, "Uses [green]pdb[pp][/green] to debug tests, use [bold]sticky[/bold]"
    ] = False,
    verbose: Annotated[bool, "Run in verbose mode, shows output to stdout"] = False,
    capture_output: Annotated[bool, "Do not capture output"] = True,
    picked: Annotated[bool, "Run only changed tests in git"] = False,
    keyword: Annotated[list[str], ""] = [],  # pylint: disable=dangerous-default-value
    last_failed: Annotated[bool, ""] = False,
    fzf: Annotated[bool, "Uses fuzzy finder to select which tests to run"] = False,
    html: Annotated[bool, ""] = False,
):
    """Runs [green]pytest[/green] and exposes some commonly used flags"""
    with ctx.cd(REPO_ROOT):
        args = ""
        if debug_:
            args = f"{args} --pdb"
        if verbose:
            args = f"{args} -v"
        if not capture_output:
            args = f"{args} -s"
        # Run on tests of changed files
        if picked:
            args = f"{args} --picked"
        if keyword:
            kw = " ".join(f"-k {kw}" for kw in keyword)
            args = f"{args} {kw}"
        if last_failed:
            args = f"{args} --last-failed"
        if html:
            # addopts = "--html=report.html --self-contained-html"
            args = f"{args} --html=report.html --self-contained-html"
        if fzf:
            # Select the tests with fzf
            if not which("fzf"):
                ctx.rich_exit("[bold]fzf[/bold] not found")
            if which("bat"):
                debug("Running with bat")
                preview_cmd = r"bat --color always {}"
            else:
                debug("Preview with cat")
                preview_cmd = r"cat {}"
            result = cast(
                Result,
                ctx.run(
                    f"find ./tests/ -name 'test_*.py' | fzf --preview '{preview_cmd}'"
                ),
            )
            test_to_run = result.stdout.strip()
            if not test_to_run:
                ctx.rich_exit("No tests selected 😭")
            else:
                args = f"{args} {test_to_run}"

        run = cast(Result, ctx.run(f"uv run pytest {args}", pty=True, warn=True))
        if html:
            ctx.run("test -f report.html && open report.html")
        if not run.ok:
            ctx.rich_exit("test failed", exit_code=run.return_code)


@task()
def release(ctx: Context, skip_sync: bool = False) -> None:
    """
    Tags (if the git repo is [bold]clean[/bold]) proposing the next tag
    Pushes the tag to [bold]github[/bold]
    Creates a release
    """
    if not skip_sync:
        with ctx.status("Syncing tags 🏷️ "):
            ctx.run("git fetch --tags")

    with ctx.status("Getting existing tags 👀 "):
        git_status = cast(
            Result,
            ctx.run("git status --porcelain ", warn=True, hide=not ctx.config.run.echo),
        )
    if git_status.stdout:
        sys.exit(f"The repo has changes: \n{git_status.stdout}")
    tag_list = cast(
        Result,
        ctx.run(
            "git tag --sort=-creatordate | sed -e 's/^v//g' | sort -r",
            hide=not ctx.config.run.echo,
        ),
    )
    tags = [tag.strip("v") for tag in tag_list.stdout.splitlines()]

    def compare(dotted_version: str) -> tuple[int, int, int]:
        major, minor, patch, *_ = dotted_version.split(".")
        return int(major), int(minor), int(patch)

    tags.sort(key=compare, reverse=True)

    most_recent_tag, *_rest = tags
    major_minor, patch = most_recent_tag.rsplit(".", maxsplit=1)
    patch_integer = int(patch) + 1
    next_tag_version = f"v{major_minor}.{patch_integer}"

    while True:
        try:
            user_input = Prompt.ask(
                f"New tag [blue]{next_tag_version}[/blue] "
                + "[bold]Ctrl-C[/bold]/[bold]Ctrl-D[/bold] to cancel? "
            )
        except EOFError:
            sys.exit("User cancelled")
        if not user_input:
            break
        if re.match(r"v?\d\.\d+\.\d+", user_input):
            break

    ctx.print("[blue]Creating tag...")
    ctx.run(f"git tag {next_tag_version}")
    ctx.run("git push origin --tags")
    ctx.print("[blue]Pushing tag...[/blue]")
    ctx.print("[bold]OK[/bold]")
    clean(ctx)
    build(ctx, target_="wheel")  # ty: ignore[invalid-argument-type]

    ctx.print("Creating the release on github")

    subprocess.run(
        f"gh release create {next_tag_version} ./dist/*.whl",
        shell=True,
        check=True,
    )


@task()
def docs_build(ctx: Context) -> None:
    """Build the Zensical documentation with strict link validation."""
    with ctx.cd(REPO_ROOT):
        ctx.run("uv run --locked --group doc zensical build --clean --strict")


@task()
def docs_preview(ctx: Context) -> None:
    """Serve the Zensical documentation locally with live reload."""
    with ctx.cd(REPO_ROOT):
        ctx.run("uv run --locked --group doc zensical serve")


@task(autoprint=True)
def find_container_tool(ctx: Context) -> str:
    """Checks witch container tool is available (docker, podman, nerdctl)"""
    known_tools = ["docker", "podman", "nerdctl", "nerdctl.lima"]
    results: dict[str, Any] = {}
    for tool in known_tools:
        promise: Any = ctx.run(
            f"which {tool} && {tool} ps </dev/null",
            asynchronous=True,
            warn=True,
            in_stream=False,
            # timeout=5,
        )
        results[tool] = promise
    for tool, promise in results.items():
        result: Result = promise.join()
        debug(f"{tool}: {result}")

        if result.ok:
            return tool
    return ctx.rich_exit("No container tool found")


@task()
def run_in_container(  # pylint: disable=too-many-locals
    ctx: Context,
    image: Annotated[
        str, "Base image, should contain uv"
    ] = "ghcr.io/astral-sh/uv:trixie",
    container_tool: Annotated[str, "docker, podman, nerdctl or nerdctl.lima"] = "",
    command: Annotated[str, "The command to run, e.g. bash"] = "intk -l",
    rm: Annotated[bool, "Delete container at exit"] = True,
    interactive: Annotated[bool, "Run interactively"] = True,
    volumes: Annotated[list[str], "Extra list of volumes"] = [],
    tty: bool = True,
    workdir: Annotated[str, "Working directory"] = "/foo",
    with_: Annotated[list[str], "Extra packages to install with uv"] = [],
):
    """
    Runs [green]invoke-toolkit[/green] in a container.

    The command will be run with [bold]uv tool run --from /repo[/] [green]{command}[/green]
    """
    container_tool = container_tool or find_container_tool(ctx)
    volumes = ["$PWD:/repo:ro", "$PWD/tasks.py:/tasks.py"]
    flags = ""
    if rm:
        flags = f"{flags} --rm"
    if interactive:
        flags = f"{flags} -i"
    if tty:
        flags = f"{flags} -t"
    if workdir:
        flags = f"{flags} -w {workdir}"
    if volumes:
        cli_vol_args = " ".join(f"-v {vol_expr}" for vol_expr in volumes)
        flags = f"{flags}  {cli_vol_args}"

    uv_tool_flags = ""
    if with_:
        with_args = [f"--with {pkg}" for pkg in with_]
        uv_tool_flags = f"{uv_tool_flags} {' '.join(with_args)}"

    ctx.run(
        f"{container_tool} run {flags} {image} "
        + f"uv tool run {uv_tool_flags} --from /repo/ {command}",
        # pty=ctx.config.run.pty,
        pty=True,
    )


@task()
def uv_plugin_integration(
    ctx: Context,
    container_tool: Annotated[str, "docker, podman, nerdctl or nerdctl.lima"] = "",
    image: Annotated[str, "Base image containing uv"] = "ghcr.io/astral-sh/uv:trixie",
) -> None:
    """Exercise the uv tool plugin lifecycle in an isolated container."""
    runtime = container_tool or find_container_tool(ctx)
    ctx.run(
        f"{shlex.quote(runtime)} run --rm "
        f"-v {shlex.quote(f'{REPO_ROOT}:/repo:ro')} "
        f"{shlex.quote(image)} sh /repo/tests/integration/uv_tool_plugins.sh",
        pty=False,
    )


@task(pre=[clean, build])
def publish(ctx: Context):
    """
    Build and publish to PyPI using a token.

    [red]TODO:[/red] This should be a github action with trusted publishing
    """
    ctx.run(
        """
        test -n PYPI_PASSWORD && uv publish -t $PYPI_PASSWORD
        """
    )


@task(aliases=["env", "setup"])
def venv(ctx: Context, clear: bool = False) -> None:
    """([green]re[/green])creates the virtual environment (with [red]uv[/red])"""
    args = ""
    if clear:
        args = f"{args} --clear"
    ctx.run(f"uv venv {args}; uv sync --all-extras --all-groups", pty=True)


@task()
def type_check(ctx: Context, all_files: bool = False) -> None:
    """Run ty on staged Python files, or on the project with --all-files."""
    paths = []
    if not all_files:
        staged = subprocess.check_output(
            ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z"],
            text=True,
            cwd=REPO_ROOT,
        )
        paths = [
            path
            for path in staged.split("\0")
            if path.endswith((".py", ".pyi"))
            and not path.startswith("tests/original_invoke/")
        ]
    command = ["uv", "run", "--locked", "--group", "ci", "ty", "check", "--"]
    with ctx.cd(REPO_ROOT):
        ctx.run(shlex.join(command + paths), pty=True)


@task()
def plugin_clean(ctx: Context):
    """Cleans up packages used as plugins"""
    with ctx.cd(REPO_ROOT):
        result = cast(
            Result, ctx.run("uv pip list --format json", hide=not ctx.config.run.echo)
        )
        packages: list[dict[str, str]] = json.loads(result.stdout)
        editables = [
            package_info
            for package_info in packages
            if "editable_project_location" in package_info
            and not package_info["editable_project_location"] == str(REPO_ROOT)
        ]
        for pkg in editables:
            name = pkg["name"]
            ctx.run(f"uv pip uninstall {name}")
