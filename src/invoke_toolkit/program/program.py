"""
The Program class runs the CLI. It can load a single tasks.py file
using a filesystem loader or a base collection.
It allows three classes to be parametrized: Loader, Config and Executor
"""

__all__ = ["ToolkitProgram"]

# Leave logging setup and the plugin loader eager. These paths are opt-in.
__lazy_modules__ = {
    "invoke_toolkit.completion",
    "invoke_toolkit.program.task_changes",
}

import ast
import asyncio
import inspect
import os
import re
import sys
from collections.abc import Iterator, Sequence
from difflib import get_close_matches
from importlib import import_module, metadata
from importlib.util import module_from_spec
from logging import getLogger
from pathlib import Path
from typing import Any, Literal

from rich.table import Table
from rich.markup import escape

from invoke_toolkit.log.logger import setup_rich_logging, setup_traceback_handler
from invoke_toolkit.output import get_console


def env_enabled(value) -> bool:
    """Check if environment variable value evaluates to True."""
    try:
        evaluated = ast.literal_eval(value)
        return bool(evaluated)
    except Exception:  # pylint: disable=broad-exception-caught
        return False


if not env_enabled(os.getenv("DISABLE_RICH_TRACEBACK", "0")):
    setup_traceback_handler()
setup_rich_logging()
# To override the built-in logging settings from invoke
# we force rich to be installed first


from invoke.exceptions import CollectionNotFound, Exit, ParseError, UnexpectedExit
from invoke.parser import Argument
from invoke.program import (
    Program,
    print_completion_script,
)
from invoke.util import debug

from invoke_toolkit.collections import ToolkitCollection
from invoke_toolkit.completion import complete_with_choices
from invoke_toolkit.config import ToolkitConfig
from invoke_toolkit.executor import ToolkitExecutor
from invoke_toolkit.loader.entrypoint import EntryPointLoader
from invoke_toolkit.parser import ToolkitArgument
from invoke_toolkit.program.completion_scripts import print_cached_script
from invoke_toolkit.program.skill import render_skill
from invoke_toolkit.program.task_changes import Change, filter_changed, task_changes
from invoke_toolkit.tasks.tasks import _Condition

EMPTY_COLLECTION_NAME = "_empty"


def _task_bodies(items: Sequence[Any], seen: set[int]) -> Iterator[Any]:
    """Walk task dependencies and possible conditional branches without executing them."""
    for item in items:
        if isinstance(item, (list, tuple)):
            yield from _task_bodies(item, seen)
        elif isinstance(item, _Condition):
            yield from _task_bodies((item.left, item.right), seen)
        else:
            if id(item) in seen:
                continue
            seen.add(id(item))
            yield item.body
            yield from _task_bodies(item.pre, seen)
            yield from _task_bodies(item.post, seen)


class ToolkitProgram(Program):  # pylint: disable=too-many-instance-attributes
    """Invoke Toolkit program providing rich output, package versioning and other features"""

    def __init__(
        self,
        version=None,
        namespace=None,
        name=None,
        binary=None,
        loader_class=None,
        executor_class=ToolkitExecutor,
        config_class=ToolkitConfig,
        binary_names=None,
    ):
        super().__init__(
            version or self.get_version(),
            namespace,
            name,
            binary,
            loader_class,
            executor_class,
            config_class,
            binary_names,
        )
        # Names of sub-collections that were loaded from entry-point plugins.
        # Populated in load_collection(); used by --list-tasks / --list-plugins.
        self._plugin_collection_names: set[str] = set()
        self._task_source: Path | None = None
        self._task_changes: dict[str, Change] = {}

    def get_version(self) -> str:
        """Compute version

        [see more](https://adamj.eu/tech/2025/07/30/python-check-package-version-importlib-metadata-version/)
        """
        return metadata.version("invoke-toolkit")

    def run(self, argv: list[str] | None = None, exit: bool = True) -> None:
        """
        Execute main CLI logic, based on ``argv``.

        :param argv:
            The arguments to execute against. May be ``None``, a list of
            strings, or a string. See `.normalize_argv` for details.

        :param bool exit:
            When ``False`` (default: ``True``), will ignore `.ParseError`,
            `.Exit` and `.Failure` exceptions, which otherwise trigger calls to
            `sys.exit`.

            .. note::
                This is mostly a concession to testing. If you're setting this
                to ``False`` in a production setting, you should probably be
                using `.Executor` and friends directly instead!

        .. versionadded:: 1.0
        """
        try:
            # Create an initial config, which will hold defaults & values from
            # most config file locations (all but runtime.) Used to inform
            # loading & parsing behavior.
            self.create_config()
            # Parse the given ARGV with our CLI parsing machinery, resulting in
            # things like self.args (core args/flags), self.collection (the
            # loaded namespace, which may be affected by the core flags) and
            # self.tasks (the tasks requested for exec and their own
            # args/flags)
            self.parse_core(argv)
            # Handle collection concerns including project config
            self.parse_collection()
            # Parse remainder of argv as task-related input
            self.parse_tasks()
            # End of parsing (typically bailout stuff like --list, --help)
            self.parse_cleanup()
            # Apply runtime config and CLI-derived overrides before execution.
            self.update_config()
            if self._contains_async_task():
                asyncio.run(self._execute_async())
            else:
                self.execute()
        except (UnexpectedExit, Exit, ParseError) as e:
            debug(f"Received a possibly-skippable exception: {e!r}")
            # Print error messages from parser, runner, etc if necessary;
            # prevents messy traceback but still clues interactive user into
            # problems.
            print_err = get_console("err").print
            if isinstance(e, ParseError):
                print_err(e)
            if isinstance(e, Exit) and e.message:
                print_err(e.message)
            if isinstance(e, UnexpectedExit) and e.result.hide:
                print_err(e, end="")
            # Terminate execution unless we were told not to.
            if exit:
                if isinstance(e, UnexpectedExit):
                    code = e.result.exited
                elif isinstance(e, Exit):
                    code = e.code
                elif isinstance(e, ParseError):
                    code = 1
                sys.exit(code)
            else:
                debug("Invoked as run(..., exit=False), ignoring exception")
        except KeyboardInterrupt:
            sys.exit(1)  # Same behavior as Python itself outside of REPL

    def _contains_async_task(self) -> bool:
        """Return whether the requested task graph contains coroutine work."""
        requested = [context.name for context in self.tasks]
        if not requested and self.collection.default is not None:
            requested.append(self.collection.default)
        seen: set[int] = set()
        return any(
            inspect.iscoroutinefunction(body)
            for name in requested
            for body in _task_bodies((self.collection[name],), seen)
        )

    async def _execute_async(self) -> None:
        """Execute parsed tasks through the async executor path."""
        klass = self.executor_class
        config_path = self.config.tasks.executor_class
        if config_path is not None:
            module_path, _, class_name = config_path.rpartition(".")
            module = import_module(module_path)
            klass = getattr(module, class_name)
        executor = klass(self.collection, self.config, self.core)
        if not hasattr(executor, "execute_async"):
            raise TypeError("Async tasks require an executor with execute_async()")
        await executor.execute_async(*self.tasks)  # ty: ignore[not-callable]

    def setup_consoles(self):
        """Pre-populate the console objects"""
        patterns = self.args["redact_pattern"].value
        out, err = self.args.redact_stdout.value, self.args.redact_stderr.value
        enable_all = False
        if not patterns:
            if out or err:
                get_console("err").print(
                    "--redact-patter was not passed, no secret redactbing"
                )
            return
        if not out and not err:
            enable_all = True

        if out or enable_all:
            debug(f"Setting secret redactbing in stdout with {patterns=}")
            get_console("out").secret_patterns = patterns
        if err or enable_all:
            debug(f"Setting secret redactbing in stderr with {patterns=}")
            get_console("err").secret_patterns = patterns

    def parse_core(self, argv: list[str] | None) -> None:
        debug(f"argv given to Program.run: {argv!r}")  # pylint: disable=W1202
        self.normalize_argv(argv)

        # Obtain core args (sets self.core)
        self.parse_core_args()
        # Ensure the cache of consoles is pre-configured
        debug("Finished parsing core args")
        self.setup_consoles()

        # Update config with disable_status flag from CLI
        if self.args["disable_status"].value:
            debug("Disabling status context manager via CLI flag")
            self.config["disable_status"] = True  # ty: ignore[invalid-assignment]

        # Update config with show_command_output flag from CLI
        if self.args["show_command_output"].value:
            debug("Enabling command output display below status via CLI flag")
            self.config["show_command_output"] = True  # ty: ignore[invalid-assignment]

        # Update config with init_shell flag from CLI
        if self.args["init_shell"].value:
            debug("Initializing shell for runner via CLI flag")
            self.config["init_shell"] = True  # ty: ignore[invalid-assignment]
            # Set shell from $SHELL environment variable
            shell = os.environ.get("SHELL")
            if shell:
                debug(f"Setting shell to {shell} from $SHELL environment variable")
                self.config["run"]["shell"] = shell
            else:
                debug("$SHELL environment variable not set, using default shell")

        # Set interpreter bytecode-writing flag
        sys.dont_write_bytecode = not self.args["write-pyc"].value

        # Enable debugging from here on out, if debug flag was given.
        # (Prior to this point, debugging requires setting INVOKE_DEBUG).
        if self.args.debug.value:
            getLogger("invoke").setLevel("DEBUG")

        # Short-circuit if --version
        if self.args.version.value:
            debug("Saw --version, printing version & exiting")
            self.print_version()
            raise Exit

        if self.args["skill"].value:
            print(render_skill(self))
            raise Exit

        # Print (dynamic, no tasks required) completion script if requested
        if self.args["print-completion-script"].value:
            self._print_completion_script(self.args["print-completion-script"].value)
            raise Exit

    def _print_completion_script(self, shell: str) -> None:
        if shell == "fish":
            print_cached_script(shell, self.binary_names)
        else:
            print_completion_script(shell=shell, names=self.binary_names)

    def parse_collection(self):
        """
        Load a tasks collection & project-level config.

        .. versionadded:: 1.0
        """
        # When namespace is provided (e.g., via script()), we still need to load
        # the project configuration BEFORE calling super().parse_collection()
        # because super() won't call load_collection() when namespace is provided
        if self.namespace is not None:
            debug("Namespace provided, ensuring project config is loaded")
            # Use current working directory as the project location
            # since we don't have a loader to determine it
            self.config.set_project_location(".")
            self.config.load_project()

        super().parse_collection()

        if self.args["internal-col"].value:
            debug("Trying to load internal invoke-toolkit collections")
            ToolkitCollection.from_package(  # pylint: disable=unexpected-keyword-arg
                "invoke_toolkit.extensions.tasks",
                self.collection,  # ty: ignore[invalid-argument-type]
            )

    def _suggestion_names(self) -> list[str]:
        """Return runnable task names, aliases, and collection paths."""
        task_names = self.collection.task_names
        names = [
            *task_names,
            *(alias for aliases in task_names.values() for alias in aliases),
        ]
        pending = [("", self.collection)]
        while pending:
            prefix, collection = pending.pop()
            for name, child in collection.collections.items():
                qualified_name = f"{prefix}.{name}" if prefix else name
                names.append(qualified_name)
                pending.append((qualified_name, child))
        return names

    def _unknown_task_error(self, task_name: str) -> ParseError:
        """Build an unknown-task error with nearby task and collection names."""
        error = f"No idea what '{task_name}' is!"
        suggestions = get_close_matches(
            task_name, self._suggestion_names(), n=3, cutoff=0.6
        )
        if not suggestions:
            return ParseError(error)
        suggestion = ", ".join(f"'{name}'" for name in suggestions)
        return ParseError(f"{error} Did you mean {suggestion}?")

    def parse_tasks(self) -> None:
        """Parse tasks and suggest close names for unknown task tokens."""
        try:
            super().parse_tasks()
        except ParseError as error:
            match = re.fullmatch(r"No idea what '([^']+)' is!", str(error))
            if not match:
                raise
            raise self._unknown_task_error(match.group(1)) from error

    def print_columns(self, tuples, col_count: int | None = 2):
        print = get_console("out").print

        def escape_bool_flags(match: re.Match) -> str:
            prefix, suffix = match.groups()
            return f"{prefix}\\{suffix}"

        col_count = col_count or max(len(t) for t in tuples)
        grid = Table.grid(expand=True, padding=(0, 4))  # noqa: F821
        for _ in range(col_count):
            grid.add_column()
        for tup in tuples:
            # Escape Rich markup characters (e.g., square brackets) in tuple values
            first_part, *tail = tup

            first_part = re.sub(r"(--)(\[[\w\s#\/-]+])", escape_bool_flags, first_part)
            escaped_tup = [
                first_part,
            ] + tail
            # escaped_tup = tuple(escape(str(t)) for t in tup)
            grid.add_row(*escaped_tup)
        print(grid)

    def print_task_help(self, name: str) -> None:
        """
        Print help for a specific task, e.g. ``inv --help <taskname>``.

        .. versionadded:: 1.0
        """
        # Setup
        print = get_console("out").print  # pylint: disable=redefined-builtin
        ctx = self.parser.contexts[name]
        tuples = ctx.help_tuples()
        docstring = inspect.getdoc(self.collection[name])
        header = "Usage: {} [--core-opts] {} {}[other tasks here ...]"
        opts = "[--options] " if tuples else ""
        print(header.format(self.binary, name, opts))
        print("")
        print("[yellow]Docstring:[/yellow]")
        if docstring:
            # Really wish textwrap worked better for this.
            for line in docstring.splitlines():
                if line.strip():
                    print(self.leading_indent + line)
                else:
                    print("")
            print("")
        else:
            print(self.leading_indent + "none")
            print("")
        print("Options:")
        if tuples:
            self.print_columns(tuples)
        else:
            print(self.leading_indent + "none")
            print("")

    def core_args(self) -> list["Argument"]:
        """
        Return default core `.Argument` objects, as a list.

        .. versionadded:: 1.0
        """
        # Arguments present always, even when wrapped as a different binary
        args = super().core_args()
        toolkit_program_arguments = [
            ToolkitArgument(
                names=("skill",),
                kind=bool,
                default=False,
                help="Print the AI-agent skill card and exit",
            ),
            ToolkitArgument(
                names=("internal-col", "x"),
                kind=bool,
                default=False,
                help="Loads the internal invoke-toolkit collections",
            ),
            ToolkitArgument(
                names=("redact_stdout", "So"),
                kind=bool,
                default=False,
                help="Prevents console to print secrets to [green]stdout[/green]",
            ),
            ToolkitArgument(
                names=("redact_stderr", "Se"),
                kind=bool,
                default=False,
                help="Prevents console to print secrets to [yellow]stderr[/yellow]",
            ),
            ToolkitArgument(
                names=("redact_pattern", "Sp"),
                kind=list,
                default=[],
                help="Regex patterns to redact matching text on both [green]stdout[/green] and [yellow]stderr[/yellow], "
                "redactbing both for [green]stdout[/green] and [yellow]stderr[/yellow]",
            ),
            ToolkitArgument(
                names=("disable_status", "ds"),
                kind=bool,
                default=False,
                help="Disables the rich status context manager for debugging (useful when debugging breakpoints or using REPL)",
            ),
            ToolkitArgument(
                names=("show_command_output", "O"),
                kind=bool,
                default=False,
                help="Shows last few lines of command output below the status spinner",
            ),
            ToolkitArgument(
                names=("init_shell",),
                kind=bool,
                default=False,
                help="Initializes shell for runner via CLI flag",
            ),
            ToolkitArgument(
                names=("list-tasks", "lt"),
                kind=bool,
                default=False,
                help="List only the main tasks discovered in the current directory (excludes plugins)",
            ),
            ToolkitArgument(
                names=("list-plugins", "lp"),
                kind=bool,
                default=False,
                help="List only the plugin-provided task collections (excludes main tasks)",
            ),
            ToolkitArgument(
                names=("list-changed",),
                kind=bool,
                default=False,
                help="List only tasks created or updated in the task file since Git HEAD",
            ),
        ]
        args.extend(toolkit_program_arguments)
        return args

    def _handle_list_flags(self) -> None:
        """
        Handle --list, --list-tasks, --list-plugins and --list-changed flags.

        Sets ``list_format`` / ``list_depth`` / ``scoped_collection`` as needed
        and raises `Exit` when any listing flag is active.
        """
        self.list_format = self.args["list-format"].value
        self.list_depth = self.args["list-depth"].value
        self._task_changes = {}

        # --list [root]: standard task listing (optionally scoped to a sub-collection)
        list_root = self.args.list.value  # True or a string namespace
        if list_root:
            if isinstance(list_root, str):
                self.list_root = list_root
                try:
                    sub = self.collection.subcollection_from_path(list_root)
                    self.scoped_collection = sub
                except KeyError:
                    msg = "Sub-collection '{}' not found!"
                    raise Exit(msg.format(list_root))
            self.list_tasks()
            raise Exit

        # --list-tasks: show only main (non-plugin) tasks
        if self.args["list-tasks"].value:
            debug("Saw --list-tasks, listing main tasks only & exiting")
            self.scoped_collection = self._make_filtered_collection("tasks")
            self.list_tasks()
            raise Exit

        # --list-plugins: show only plugin-provided collections
        if self.args["list-plugins"].value:
            debug("Saw --list-plugins, listing plugin collections only & exiting")
            if not self._plugin_collection_names:
                raise Exit("No plugin collections found.")
            self.scoped_collection = self._make_filtered_collection("plugins")
            self.list_tasks()
            raise Exit

        if self.args["list-changed"].value:
            self.list_tasks()
            raise Exit

    def list_tasks(self) -> None:
        """Highlight source changes and optionally restrict the listing to them."""
        only_changed = self.args["list-changed"].value
        source = self._task_source
        if source is None:
            if only_changed:
                raise Exit("--list-changed requires a task source file.", code=1)
        elif only_changed or self.list_format != "json":
            try:
                self._task_changes = task_changes(self.scoped_collection, source)
            except Exit:
                if only_changed:
                    raise
        if only_changed:
            self.scoped_collection = filter_changed(
                self.scoped_collection, self._task_changes
            )
            if not self.scoped_collection:
                if self.list_format == "json":
                    self.list_json()
                else:
                    get_console("out").print("No new or updated tasks since Git HEAD.")
                return
        super().list_tasks()

    def _make_pairs(self, coll, ancestors=None):
        """Style task rows while leaving Invoke's namespace formatting intact."""
        pairs = super()._make_pairs(coll, ancestors)
        prefix = ".".join(ancestors or [])
        for index, name in enumerate(sorted(coll.tasks)):
            qualified = f"{prefix}.{name}" if prefix else name
            change = self._task_changes.get(qualified)
            if change:
                label, description = pairs[index]
                style = "bold green" if change == "new" else "bold yellow"
                pairs[index] = (f"[{style}]{escape(label)}[/{style}]", description)
        return pairs

    def _make_filtered_collection(
        self, mode: "Literal['tasks', 'plugins']"
    ) -> "ToolkitCollection":
        """
        Return a shallow copy of ``self.scoped_collection`` containing only
        the subset of tasks and sub-collections appropriate for *mode*.

        - ``'tasks'``   – direct tasks + non-plugin sub-collections only
        - ``'plugins'`` – plugin sub-collections only (no direct tasks)
        """
        source = self.scoped_collection
        filtered = ToolkitCollection(source.name or "")
        if mode == "tasks":
            # Include all direct tasks on the scoped collection
            for task_name, task in source.tasks.items():
                filtered.add_task(task, name=task_name)
            # Include sub-collections that are NOT from plugins
            for coll_name, coll in source.collections.items():
                if coll_name not in self._plugin_collection_names:
                    filtered.add_collection(coll, name=coll_name)
        else:  # mode == "plugins"
            # Include only the plugin sub-collections
            for coll_name, coll in source.collections.items():
                if coll_name in self._plugin_collection_names:
                    filtered.add_collection(coll, name=coll_name)
        # Preserve the default task pointer when it still makes sense
        if source.default and source.default in filtered.tasks:
            filtered.default = source.default
        return filtered

    def _load_entry_points_collection(self, start: str) -> "ToolkitCollection | None":
        """
        Load task collections from entry points.

        Args:
            start: Starting directory for entry point discovery

        Returns:
            ToolkitCollection with entry point tasks, or None if no entry points found
        """
        try:
            ep_loader = EntryPointLoader(config=self.config, start=start)
            spec = ep_loader.find(EMPTY_COLLECTION_NAME)
            if spec is not None and spec.loader is not None:
                debug("Loading collections from entry points")
                # Load the module from the spec
                ep_module = module_from_spec(spec)
                sys.modules[spec.name] = ep_module
                spec.loader.exec_module(ep_module)

                # For virtual modules (from entry points), use start dir
                # For real files, calculate parent like FilesystemLoader.load() does
                if spec.origin is not None:
                    source_file = Path(spec.origin)
                    enclosing_dir = source_file.parent
                    module_parent = enclosing_dir
                    if spec.parent:  # it's a package
                        module_parent = module_parent.parent
                    loaded_from = str(module_parent)
                else:
                    # Virtual module from entry points
                    loaded_from = start

                ep_collection = ToolkitCollection.from_module(
                    ep_module,
                    loaded_from=loaded_from,
                    auto_dash_names=self.config.tasks.auto_dash_names,
                )
                return ep_collection
        except Exception as ep_err:  # pylint: disable=broad-exception-caught
            debug(f"Could not load entry points: {ep_err}")

        return None

    def load_collection(self) -> None:
        """
        Load a task collection based on parsed core args, or die trying.

        Ensures that the type is ToolkitCollection for correctness.
        """
        self._task_source = None
        # NOTE: start, coll_name both fall back to configuration values within
        # Loader (which may, however, get them from our config.)
        start = self.args["search-root"].value
        # In completion mode, check if -r is in the completion context
        if self.args.complete.value and start is None:
            start = self._get_search_root_from_completion()
        loader = self.loader_class(
            config=self.config,
            start=start,  # ty: ignore[unknown-argument]
        )
        coll_name = self.args.collection.value
        try:
            module, parent = loader.load(coll_name)
            if getattr(module, "__file__", None):
                self._task_source = Path(module.__file__)  # ty: ignore[invalid-argument-type]
            # This is the earliest we can load project config, so we should -
            # allows project config to affect the task parsing step!
            # TODO: is it worth merging these set- and load- methods? May
            # require more tweaking of how things behave in/after __init__.
            self.config.set_project_location(parent)
            self.config.load_project()
            self.collection = ToolkitCollection.from_module(
                module,
                loaded_from=parent,
                auto_dash_names=self.config.tasks.auto_dash_names,
            )
            # Load local tasks if they exist
            self.collection.load_local_tasks(search_path=parent)
            # Also try to load entry points (merge with tasks.py), unless the
            # user opted out of plugin discovery for latency-sensitive completion.
            if not self._completion_plugins_disabled():
                ep_collection = self._load_entry_points_collection(parent)
                if ep_collection is not None:
                    debug("Merging entry point collections with tasks.py")
                    for name, collection in ep_collection.collections.items():
                        self.collection.add_collection(collection, name=name)
                        self._plugin_collection_names.add(name)
        except CollectionNotFound as e:
            start = start or "."
            # A missing tasks.py cannot provide the project location, so load
            # configuration from the resolved search root before deciding
            # whether completion should discover entry-point plugins.
            self.config.set_project_location(start)
            self.config.load_project()
            # First try entry points for packages without tasks.py. Completion
            # may explicitly skip this potentially expensive plugin discovery.
            ep_collection = (
                None
                if self._completion_plugins_disabled()
                else self._load_entry_points_collection(start)
            )
            if ep_collection is not None:
                debug("Loading collections from entry points")
                self.collection = ep_collection
                self._plugin_collection_names.update(ep_collection.collections.keys())
            else:
                # If entry points weren't found, try local_tasks or fail
                if not (Path(start) / "local_tasks.py").exists():
                    # Allow completion mode to proceed without raising error
                    # Core flags can still be completed even without a collection
                    is_completion_with_internal = (
                        self.args.complete.value
                        and self._has_internal_col_flag_in_completion()
                    )
                    is_completion_mode = self.args.complete.value
                    if (
                        not self.args["internal-col"].value
                        and not is_completion_with_internal
                        and not is_completion_mode
                    ):
                        raise Exit(
                            f"Can't find any collection named [red]{e.name!r}[/red].\n"
                            f"You can create a script with [yellow]{self.command_name} -x create.script --help[/yellow]\n"
                            f"You can create a script with [yellow]{self.command_name} -x create.package --help[/yellow]\n"
                        )
                    debug("No collection found, will checking for internal")
                else:
                    debug("No tasks.py found, but local_tasks.py exists, continuing...")
                self.collection = ToolkitCollection(EMPTY_COLLECTION_NAME)
                # Try to load local tasks if they exist
                self.collection.load_local_tasks(search_path=start)

        # if self.collection.name == EMPTY_COLLECTION_NAME:
        #     debug("Setting the list flag, as the desired collection name was not found")
        #     self.core_args()
        #     self.args["list"].set_value(True, cast=False)

    @property
    def command_name(self) -> str:
        """Command that was used to run the program"""
        assert self.argv
        command, *_ = self.argv
        cmd = Path(command).stem
        return cmd

    @property
    def flat_args(self) -> dict[str, bool | int | str | list[str]]:
        """Flat arguments"""
        return {name: arg.value for name, arg in self.args.items()}

    def _completion_plugins_disabled(self) -> bool:
        """Return whether this completion request excludes entry-point plugins."""
        if not self.args.complete.value:
            return False
        return bool(
            self.config.completion.disable_plugins
            or env_enabled(os.getenv("INVOKE_COMPLETION_DISABLE_PLUGINS", "0"))
        )

    def _has_internal_col_flag_in_completion(self) -> bool:
        """
        Check if -x or --internal-col flag is present in the completion context.

        When completion is triggered, we need to check if the command being
        completed includes the -x flag, so we can load internal collections
        for proper completion suggestions.
        """
        # Check if -x or --internal-col is in the argv (the command being completed)
        if hasattr(self, "argv") and self.argv:
            return "-x" in self.argv or "--internal-col" in self.argv
        return False

    def _get_search_root_from_completion(self) -> "str | None":
        """
        Extract the -r or --search-root value from the completion context.

        When completion is triggered, the -r flag value is in the remainder
        (after --), not in the parsed core args. We need to extract it to
        load the correct collection.
        """
        if not hasattr(self, "argv") or not self.argv:
            return None

        argv = self.argv
        for i, arg in enumerate(argv):
            if arg in ("-r", "--search-root") and i + 1 < len(argv):
                return argv[i + 1]
            # Handle --search-root=value format
            if arg.startswith("--search-root="):
                return arg.split("=", 1)[1]
            if arg.startswith("-r="):
                return arg.split("=", 1)[1]
        return None

    def parse_cleanup(self) -> None:
        """
        Post-parsing, pre-execution steps such as --help, --list, etc.
        Accept -x without any available tasks
        """

        halp = self.args.help.value

        # Core (no value given) --help output (only when bundled namespace)
        if halp is True:
            debug("Saw bare --help, printing help & exiting")
            self.print_help()
            raise Exit

        # Print per-task help, if necessary
        if halp:
            if halp in self.parser.contexts:
                msg = "Saw --help <taskname>, printing per-task help & exiting"
                debug(msg)
                self.print_task_help(halp)
                raise Exit
            else:
                # TODO: feels real dumb to factor this out of Parser, but...we
                # should?
                raise self._unknown_task_error(halp)

        # Handle --list / --list-tasks / --list-plugins (raises Exit if triggered)
        self._handle_list_flags()

        # Print completion helpers if necessary
        if self.args.complete.value:
            # Check if -x flag is in the completion context and load internal collections
            # This ensures completions for internal tasks work when -x is passed
            if self._has_internal_col_flag_in_completion():
                debug(
                    "Detected -x flag in completion context, loading internal collections"
                )
                if not self.args["internal-col"].value:
                    # Load internal collections for completion context
                    ToolkitCollection.from_package(  # pylint: disable=unexpected-keyword-arg
                        "invoke_toolkit.extensions.tasks",
                        self.collection,  # ty: ignore[invalid-argument-type]
                    )

            complete_with_choices(
                names=self.binary_names,
                core=self.core,
                initial_context=self.initial_context,
                collection=self.collection,
                # NOTE: can't reuse self.parser as it has likely been mutated
                # between when it was set and now.
                parser=self._make_parser(),
                config=self.config if isinstance(self.config, ToolkitConfig) else None,
            )

        # Fallback behavior if no tasks were given & no default specified
        # (mostly a subroutine for overriding purposes)
        # NOTE: when there is a default task, Executor will select it when no
        # tasks were found in CLI parsing.
        if not self.tasks and not self.collection.default:
            self.no_tasks_given()

    def display_with_columns(
        self, pairs: Sequence[tuple[str, str | None]], extra: str = ""
    ) -> None:
        print = get_console("out").print
        root = self.list_root
        print(f"{self.task_list_opener(extra=extra)}:\n")
        if self._task_changes:
            print(
                "[bold green]new[/bold green] / [bold yellow]updated[/bold yellow] since Git HEAD\n"
            )
        self.print_columns(pairs)
        # TODO: worth stripping this out for nested? since it's signified with
        # asterisk there? ugggh
        default = self.scoped_collection.default
        if default:
            specific = ""
            if root:
                specific = f" '{root}'"
                default = f".{default}"
            # TODO: trim/prefix dots
            print(f"Default{specific} task: [bold]{default}[bold]\n")
