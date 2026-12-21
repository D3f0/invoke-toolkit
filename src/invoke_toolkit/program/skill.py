"""Render the compact agent skill card for the installed Toolkit."""

import re
import shlex
import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from invoke_toolkit.program.program import ToolkitProgram

_REPOSITORY = "https://github.com/D3f0/invoke-toolkit/blob"

_CARD = """\
---
name: invoke-toolkit
description: Run and author invoke-toolkit tasks from a uv tool install or a
  PEP 723 script - discover, inspect and execute tasks, and create new ones
  with typed arguments.
---

# invoke-toolkit for agents (installed {version}, {mode})

## Run tasks

- Discover: `{command} --list --list-format json`
- Inspect: `{command} --help TASK`
- Execute: `{command} --disable-status TASK --flag value`
{standalone}- Scopes: `--list-tasks` (no plugins), `--list-plugins`,
  `--list-changed` (new or changed vs Git HEAD).
- Listing and help import Python modules: there is no sandbox.
  Task authors define their tasks' stdout contracts.
- Full agent guide: {docs}/docs/agents/index.md

## Create tasks

- Full authoring skill (@task parameters, typed arguments, Context helpers):
  {docs}/skills/invoke-toolkit-tasks/SKILL.md
- Shell calls: `ctx.run("cmd", **opts)`, not `subprocess` - it applies `[run]`
  config, status, redaction, PTY and async dispatch; quote with `shlex.quote`.
- Task files: `tasks.py` at the repo root; `local_tasks.py` for uncommitted tasks;
  plugin packages with a `[project.entry-points."invoke_toolkit.collection"]` entry;
  standalone PEP 723 scripts that call `script()` under an `if __name__ == "__main__":` guard.
- Typed-arguments guide: {docs}/docs/guides/typed-arguments.md

## Exact API of this install (works offline)

Use the interpreter that ran this command:

    {python} -m pydoc invoke_toolkit.tasks.tasks
    {python} -m pydoc invoke_toolkit.context.context
    {python} -m pydoc invoke_toolkit.context.types  # ctx.run keyword arguments
    {python} -m pydoc invoke_toolkit"""


def render_skill(program: "ToolkitProgram") -> str:
    """Describe task workflows without consulting the task collection."""
    version = program.get_version()
    ref = f"v{version}" if re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version) else "main"
    if program.namespace is None:
        mode = "uv tool"
        command = "intk"
        standalone = "- Standalone script: `intk --uv-script FILE TASK`\n"
    else:
        mode = "PEP 723 script"
        command = f"uv run --script {shlex.quote(str(program._task_source or 'FILE'))}"  # pylint: disable=protected-access
        standalone = ""
    return _CARD.format(
        version=version,
        mode=mode,
        docs=f"{_REPOSITORY}/{ref}",
        command=command,
        standalone=standalone,
        python=shlex.quote(sys.executable),
    )
