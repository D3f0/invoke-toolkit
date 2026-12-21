"""Package namespace imports"""

import sys
from importlib import metadata
from typing import Any, Unpack

# Keep this import in the top
from invoke_toolkit.collections import ToolkitCollection as Collection  # noqa
from invoke_toolkit.config.config import ToolkitConfig as Config  # noqa
from invoke_toolkit.context import ToolkitContext as Context  # noqa
from invoke_toolkit.context.types import RunKwargs  # noqa
from invoke_toolkit.parser import ToolkitArgument  # noqa
from invoke_toolkit.scripts.loader import script  # noqa
from invoke_toolkit.tasks import (  # noqa
    CacheConfig,
    cache_stats,
    cached,
    Field,
    FieldResolutionRequest,
    FieldResolver,
    call,
    clear_task_cache,
    task,
)
from invoke_toolkit.tasks.types import (
    DirPath as DirPath,
)
from invoke_toolkit.tasks.types import (
    DirPathStr as DirPathStr,
)
from invoke_toolkit.tasks.types import (
    FilePath as FilePath,
)
from invoke_toolkit.tasks.types import (
    FilePathStr as FilePathStr,
)
from invoke_toolkit.tasks.types import (
    FilePattern as FilePattern,
)
from invoke_toolkit.tasks.types import (
    FilePatternStr as FilePatternStr,
)

# Ugly hack to prevent auto-sorting of imports preventing the logging setup
_KEEP_IMPORTS_SORTED = None

from invoke.context import MockContext  # noqa
from invoke.exceptions import (  # noqa
    AmbiguousEnvVar,
    AuthFailure,
    CollectionNotFound,
    CommandTimedOut,
    Exit,
    ParseError,
    PlatformError,
    ResponseNotAccepted,
    SubprocessPipeError,
    ThreadException,
    UncastableEnvVar,
    UnexpectedExit,
    UnknownFileType,
    UnpicklableConfigMember,
    WatcherError,
)
from invoke.executor import Executor  # noqa
from invoke.loader import FilesystemLoader  # noqa
from invoke.parser import Argument, Parser, ParserContext, ParseResult  # noqa
from invoke.program import Program  # noqa
from invoke.runners import Failure, Local, Promise, Result, Runner  # noqa

from invoke.tasks import Call, Task  # noqa
from invoke.terminals import pty_size  # noqa
from invoke.watchers import FailingResponder, Responder, StreamWatcher  # noqa

__version__ = metadata.version("invoke_toolkit")


__all__ = [
    "__version__",
    # Toolkit API
    "task",
    "Context",
    "Collection",
    "Config",
    "script",
    "ToolkitArgument",
    "Field",
    "FieldResolver",
    "FieldResolutionRequest",
    "cached",
    "call",
    "CacheConfig",
    "cache_stats",
    "clear_task_cache",
    "global_context",
    "run",
    "sudo",
    # Typed `ctx.run` keyword arguments
    "RunKwargs",
    # Typed path and pattern helpers
    "DirPath",
    "DirPathStr",
    "FilePath",
    "FilePathStr",
    "FilePattern",
    "FilePatternStr",
    # Upstream Invoke API
    "MockContext",
    "AmbiguousEnvVar",
    "AuthFailure",
    "CollectionNotFound",
    "CommandTimedOut",
    "Exit",
    "ParseError",
    "PlatformError",
    "ResponseNotAccepted",
    "SubprocessPipeError",
    "ThreadException",
    "UncastableEnvVar",
    "UnexpectedExit",
    "UnknownFileType",
    "UnpicklableConfigMember",
    "WatcherError",
    "Executor",
    "FilesystemLoader",
    "Argument",
    "Parser",
    "ParserContext",
    "ParseResult",
    "Program",
    "Failure",
    "Local",
    "Promise",
    "Result",
    "Runner",
    "Call",
    "Task",
    "pty_size",
    "FailingResponder",
    "Responder",
    "StreamWatcher",
]

# Global storage for the context instance
_global_context_instance: Any = None


def _config() -> "Config":
    """Creates a configuration suitable for top-level usage"""
    if hasattr(sys.stdin, "isatty") and not sys.stdin.isatty():
        overrides = {"run": {"in_stream": False}}
    else:
        overrides = {}
    config = Config(overrides=overrides)
    return config


def global_context() -> "Context":
    """
    Exposes the global context for run and sudo, for REPL
    Do not use this function in tasks, only for global access

    Returns a singleton ToolkitContext instance, creating it on first call.
    Subsequent calls return the same instance.
    """
    global _global_context_instance  # noqa: PLW0603
    if _global_context_instance is None:
        _global_context_instance = Context(config=_config())
    return _global_context_instance


def run(command: str, **kwargs: Unpack[RunKwargs]) -> "Result| None":
    """
    Run `command` in a subprocess and return a `.Result` object.

    See `.Runner.run` for API details.


    > This function is a convenience wrapper around Invoke's `.Context` and
    > `.Runner` APIs.

    > Specifically, it uses the global context singleton and calls its
    > `~.Context.run` method, which in turn defaults to using a `.Local`
    > runner subclass for command execution.

    > Keyword arguments are the same `RunKwargs` options as `ctx.run`; using a
    > task's `ctx` is preferred because it keeps that task's configuration.
    """
    return global_context().run(command, **kwargs)  # ty: ignore[invalid-explicit-return]


def sudo(command: str, **kwargs: Any) -> Result | None:
    """
    Run ``command`` in a ``sudo`` subprocess and return a `.Result` object.

    See `.Context.sudo` for API details, such as the ``password`` kwarg.

    .. note::
        This function is a convenience wrapper around Invoke's `.Context` and
        `.Runner` APIs.

        Specifically, it uses the global context singleton and calls its
        `~.Context.sudo` method, which in turn defaults to using a `.Local`
        runner subclass for command execution (plus sudo-related bits &
        pieces).

    .. versionadded:: 1.4
    """
    return global_context().sudo(command, **kwargs)
