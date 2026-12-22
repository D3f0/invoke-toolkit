"""Exercise the generated scripts for the task-name completion speedup."""

import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from textwrap import dedent

import pexpect
import pytest


TASKS = dedent("""\
    from typing import Annotated, Literal
    from invoke_toolkit import Context, task

    def environments(ctx: Context, prefix: str) -> list[str]:
        names = ctx.get_config_value('deploy.environments', default=['staging'])
        return [name for name in names if name.startswith(prefix)]

    @task(aliases=['release'])
    def deploy(ctx, target: Annotated[str, environments] = 'staging'):
        '''Deploy [bold]approved builds[/bold] to production.'''

    @task
    def diagnose_network(ctx):
        pass

    @task(positional=['region'])
    def inspect(ctx, region: Literal['east', 'west']):
        pass
""")
PLUGIN = dedent("""\
    from invoke_toolkit import Collection, task

    @task
    def check(ctx):
        pass

    ns = Collection(check)
""")
BASH = """
source "$1"
COMP_LINE=$2
COMP_POINT=${#COMP_LINE}
read -ra COMP_WORDS <<< "$COMP_LINE"
cur=${COMP_LINE##* }
COMP_CWORD=$((${#COMP_WORDS[@]} - ( ${#cur} > 0 )))
_complete_intk intk "$cur" intk
if (( ${#COMPREPLY[@]} )); then printf '%s\\n' "${COMPREPLY[@]}"; fi
"""
ZSH = """
functions[_invoke_completion]=$functions[_complete_intk]
function _complete_intk {
    _invoke_completion
    print -r -- "@""@${(j:,:)reply}@""@"
}
"""


class ShellProject:
    """Run a disposable project through the installed CLI and shell adapter."""

    def __init__(self, shell: str, tmp: Path):
        command = shutil.which(shell)
        if command is None:
            pytest.skip(f"{shell} is not available")
        self.command = command
        self.shell = shell
        self.root = tmp / "project with spaces"
        self.root.mkdir()
        self.tasks = self.root / "tasks.py"
        self.tasks.write_text(TASKS)
        self.cwd = self.root / "child"
        self.cwd.mkdir()
        home = tmp / "home"
        home.mkdir()
        self.plugins = tmp / "plugins"
        self.plugins.mkdir()
        self.cache = tmp / "cache"
        self.env = {
            **{
                k: v
                for k, v in os.environ.items()
                if not k.startswith(("INVOKE_", "PYTHON"))
            },
            "HOME": str(home),
            "ZDOTDIR": str(home),
            "XDG_CACHE_HOME": str(self.cache),
            "XDG_CONFIG_HOME": str(home / "config"),
            "PATH": os.pathsep.join(
                (str(Path(sys.executable).parent), os.environ["PATH"])
            ),
            "PYTHONPATH": str(self.plugins),
            "PYTHONDONTWRITEBYTECODE": "1",
            "TERM": "dumb",
            "PS1": "INTK-TEST> ",
        }
        self.script = self.script_for(shell)

    def script_for(self, shell: str) -> Path:
        script = self.root.parent / f"completion.{shell}"
        script.write_text(self.run(["intk", "--print-completion-script", shell]))
        return script

    def run(self, args: list[str]) -> str:
        return subprocess.run(
            args,
            cwd=self.cwd,
            env=self.env,
            text=True,
            capture_output=True,
            check=True,
            timeout=15,
        ).stdout

    def complete(self, line: str) -> list[str]:
        if self.shell == "bash":
            return self.run(
                [
                    self.command,
                    "--noprofile",
                    "--norc",
                    "-c",
                    BASH,
                    "bash",
                    str(self.script),
                    line,
                ]
            ).splitlines()
        # Exercise the inherited words-based fallback directly for multiword
        # requests; compctl supplies cursor state for the first-word cases.
        tokens = line.split()
        if len(tokens) > 2 or (len(tokens) == 2 and tokens[1].startswith("-")):
            return self.run(
                [
                    self.command,
                    "-f",
                    "-c",
                    'source "$1"; shift; words=("$@"); _complete_intk; '
                    'for candidate in "${reply[@]}"; do print -r -- "$candidate"; done',
                    "zsh",
                    str(self.script),
                    *line.split(),
                ]
            ).splitlines()
        with pexpect.spawn(
            self.command,
            ["-f", "-i"],
            cwd=str(self.cwd),
            env=self.env,
            encoding="utf-8",
            timeout=30,
        ) as child:
            child.delaybeforesend = None
            child.setecho(False)
            child.expect_exact(self.env["PS1"])
            child.sendline("source " + shlex.quote(str(self.script)) + "; " + ZSH)
            child.expect_exact(self.env["PS1"])
            child.send(line + "\t")
            child.expect(r"@@([^@]*)@@")
            return child.match[1].split(",") if child.match[1] else []

    def entry(self) -> Path:
        entries = list(self.cache.glob("invoke-toolkit/shell-v1/*"))
        assert len(entries) == 1
        return entries[0]


@pytest.fixture(params=["bash", "zsh"])
def project(request, tmp_path: Path) -> ShellProject:
    return ShellProject(request.param, tmp_path)


def test_plain_names_are_cached_with_exact_candidate_parity(project: ShellProject):
    """Blank and partial first words retain aliases and nested task names."""
    (project.root / "local_tasks.py").write_text(PLUGIN)
    all_names = ["deploy", "diagnose-network", "inspect", "local.check", "release"]
    assert sorted(project.complete("intk ")) == all_names
    entry = project.entry()
    stat = entry.stat()
    assert sorted(project.complete("intk ")) == all_names
    expected = all_names if project.shell == "zsh" else ["deploy"]
    assert entry.stat().st_mtime_ns == stat.st_mtime_ns
    assert sorted(project.complete("intk de")) == expected
    expected = all_names if project.shell == "zsh" else []
    assert sorted(project.complete("intk nonexistent")) == expected


def test_fish_descriptions_ignore_cold_and_warm_plain_name_cache(tmp_path: Path):
    """Issue #77: Fish shows help without replacing the shipped shell-v1 entry."""
    fish = shutil.which("fish")
    if fish is None:
        pytest.skip("fish is not available")
    project = ShellProject("bash", tmp_path)
    script = project.script_for("fish")

    def complete(line: str) -> list[str]:
        return project.run(
            [
                fish,
                "--no-config",
                "-c",
                'source "$argv[1]"; complete -C "$argv[2]"',
                str(script),
                line,
            ]
        ).splitlines()

    expected = [
        "deploy\tDeploy approved builds to production.",
        "diagnose-network",
        "inspect",
        "release\tDeploy approved builds to production.",
    ]
    assert sorted(complete("intk ")) == expected
    assert not list(project.cache.glob("invoke-toolkit/shell-v1/*"))
    assert sorted(project.complete("intk ")) == [
        "deploy",
        "diagnose-network",
        "inspect",
        "release",
    ]
    entry = project.entry()
    original = entry.read_bytes()
    original_mtime = entry.stat().st_mtime_ns
    assert sorted(complete("intk ")) == expected
    assert complete("intk de") == expected[:1]
    assert complete("intk --disable-s") == [
        "--disable-status\tDisables the rich status context manager for debugging "
        "(useful when debugging breakpoints or using REPL)"
    ]
    assert complete("intk inspect ") == ["east", "west"]
    assert entry.stat().st_mtime_ns == original_mtime
    assert entry.read_bytes() == original


def test_edits_and_project_switch_invalidate_names(project: ShellProject):
    """An ancestor task/config edit must not serve yesterday's task names."""
    assert "diagnose-network" in project.complete("intk ")
    project.tasks.write_text(TASKS.replace("diagnose_network", "validate_network"))
    assert sorted(project.complete("intk ")) == [
        "deploy",
        "inspect",
        "release",
        "validate-network",
    ]
    config = project.root / "invoke.yaml"
    config.write_text("tasks:\n  auto_dash_names: false\n")
    assert "validate_network" in project.complete("intk ")
    config.unlink()
    assert "validate-network" in project.complete("intk ")
    sibling = project.root.parent / "other project"
    sibling.mkdir()
    (sibling / "tasks.py").write_text(PLUGIN)
    project.cwd = sibling
    assert project.complete("intk ") == ["check"]


def test_plugin_toggle_and_expiry(project: ShellProject):
    """A plugin toggle is a different key; installation changes are bounded by TTL."""
    metadata = project.plugins / "health-1.0.dist-info"
    metadata.mkdir()
    (metadata / "METADATA").write_text("Name: health\nVersion: 1.0\n")
    entries = metadata / "entry_points.txt"
    entries.write_text("[invoke_toolkit.collection]\nhealth = health:ns\n")
    (project.plugins / "health.py").write_text(PLUGIN)
    assert "health.check" in project.complete("intk ")
    entry = project.entry()
    project.env["INVOKE_COMPLETION_DISABLE_PLUGINS"] = "1"
    assert sorted(project.complete("intk ")) == [
        "deploy",
        "diagnose-network",
        "inspect",
        "release",
    ]
    del project.env["INVOKE_COMPLETION_DISABLE_PLUGINS"]
    entries.unlink()
    signature, _, names = entry.read_text().split("\n", 2)
    entry.write_text(f"{signature}\n1\n{names}")
    assert sorted(project.complete("intk ")) == [
        "deploy",
        "diagnose-network",
        "inspect",
        "release",
    ]


def test_dynamic_contexts_keep_using_the_real_completer(project: ShellProject):
    """Flags, callback values, an exact first word and -c never use cached names."""
    project.complete("intk ")
    config = project.root / "invoke.yaml"
    calls = [
        ("intk --vers", ["--version"]),
        ("intk deploy --target ", ["production", "staging"]),
        ("intk inspect", ["east", "west"]),
        ("intk -c alternate ", ["check"]),
    ]
    config.write_text("deploy:\n  environments: [staging, production]\n")
    (project.root / "alternate.py").write_text(PLUGIN)
    # Capture the unwrapped upstream adapter as the parity oracle. Its shell
    # filtering and collection selection differ between Bash, Zsh and Fish.
    before = project.run(
        [
            sys.executable,
            "-c",
            "from invoke.completion.complete import print_completion_script; "
            f'print_completion_script({project.shell!r}, ["intk"])',
        ]
    )
    after = project.script.read_text()
    for line, backend in calls:
        # The backend supplies positional values even on this exact first word.
        if " -c " not in line:
            assert set(backend) <= set(
                project.run(["intk", "--complete", "--", *line.split()]).splitlines()
            )
        project.script.write_text(before)
        expected = project.complete(line)
        if line == "intk deploy --target ":
            assert sorted(expected) == backend
        project.script.write_text(after)
        assert sorted(project.complete(line)) == sorted(expected)


def test_malformed_cache_is_not_shell_code(project: ShellProject):
    """A malformed cache must fall back without evaluating stored strings."""
    project.complete("intk ")
    entry = project.entry()
    marker = project.cwd / "not-a-task"
    with entry.open("a") as stream:
        stream.write("$(touch not-a-task)\n")
    assert sorted(project.complete("intk ")) == [
        "deploy",
        "diagnose-network",
        "inspect",
        "release",
    ]
    assert not marker.exists()
