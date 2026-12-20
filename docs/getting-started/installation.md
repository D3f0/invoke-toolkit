# Installation

Invoke Toolkit is both a Python library and a CLI. Choose an environment that contains the tasks' imports and any plugins you intend to discover.

## Compatibility and release scope

The runtime requires **Python 3.11+**, **Invoke 3.0.3+** and **Rich 13+**. The [Invoke 3 compatibility change](https://github.com/D3f0/invoke-toolkit/pull/114) documents the Invoke version requirement.

CPython 3.15 runs the same package and uses [PEP 810 lazy imports](https://docs.python.org/3.15/reference/simple_stmts.html#compatibility-via-lazy-modules) to defer work that CLI startup and basic shell completion do not need.

These pages describe the source on current `main`. A previously installed PyPI release may not contain all recently merged changes. Check your installation with:

```sh
intk --version
```

Use the [improvement history](../reference/improvements.md) to find the originating changes, and the source-checkout option below when you need current-main behavior.

## Install a persistent CLI tool

For a CLI on your `PATH` with its own environment:

```sh
uv tool install invoke-toolkit
intk --version
```

[pipx](https://pipx.pypa.io/) is another installer for the CLI. The examples here use uv:

```sh
pipx install invoke-toolkit
intk --version
```

The package exposes `intk`, `invoke-toolkit` and `inv`. Prefer `intk` to avoid ambiguity with upstream Invoke's `inv` command.

A tool environment does **not** contain your project's Python dependencies. Supply additional packages with `uv tool install --with PACKAGE invoke-toolkit`, or run Toolkit in an environment that already contains them.

Reusable plugins are discovered from the environment running Toolkit. Built-in `plugin.add`, `plugin.link`, `plugin.remove`, `plugin.list` and `plugin.update` lifecycle commands require a persistent **`uv tool install`** environment. They reject transient `uvx`, project `uv run` and other installers; entry-point discovery is a separate feature ([PR #138](https://github.com/D3f0/invoke-toolkit/pull/138)). See the [plugins guide](../guides/plugins.md).

## Use a portable script

You do not need to install a global CLI to run a PEP 723 task file:

```sh
uv run --script portable_tasks.py --list
```

Create `portable_tasks.py` using the complete example in the [PEP 723 guide](../pep723/index.md). uv reads the file's inline dependency metadata and prepares its environment. When that metadata is present, uv ignores the surrounding project's dependencies; declare all script imports in the metadata.

## Optional dependencies

| Extra | Purpose | Origin |
| --- | --- | --- |
| `cache` | Persistent task-result and completion caches using diskcache | [#51](https://github.com/D3f0/invoke-toolkit/pull/51), [#76](https://github.com/D3f0/invoke-toolkit/pull/76) |
| `copier` or `templating` | Copier-based package creation | [#8](https://github.com/D3f0/invoke-toolkit/pull/8), [#144](https://github.com/D3f0/invoke-toolkit/pull/144) |
| `debug` | Optional debugging packages | [Project metadata](https://github.com/D3f0/invoke-toolkit/blob/main/pyproject.toml) |
| `full` | Copier, diskcache and the debug packages | [Project metadata](https://github.com/D3f0/invoke-toolkit/blob/main/pyproject.toml) |

Quote extras in shells that interpret square brackets. For a persistent CLI with
caching and package templating support:

```sh
uv tool install 'invoke-toolkit[cache,copier]'
```

To install every extra, use `uv tool install 'invoke-toolkit[full]'`.

Without diskcache, decorated callbacks and tasks can execute but do not get persistent caching. See [caching](../guides/caching.md). fzf is an external executable, not a Python extra; [interactive selection](../humans/interactive-selection.md) describes its reduced Rich fallback.

## Work from current source

Clone a Git checkout so Git-derived version metadata is available:

```sh
git clone https://github.com/D3f0/invoke-toolkit.git
cd invoke-toolkit
uv sync
uv run intk --version
```

For source installed in a separate activated virtual environment, from the cloned repository:

```sh
python -m pip install -e .
intk --version
```

Source-checkout execution is useful for checking current-main documentation. It is not the persistent uv tool environment required by plugin lifecycle commands. See [CONTRIBUTING](https://github.com/D3f0/invoke-toolkit/blob/main/CONTRIBUTING.md) for the full development and documentation workflow.

## Next steps

- [Write your first task](quickstart.md).
- [Migrate an Invoke task collection](from-invoke.md).
- [Install shell completion](../humans/completion.md).
- [Choose a portable PEP 723 file](../pep723/index.md).
- [Troubleshoot environments and discovery](../reference/troubleshooting.md).
