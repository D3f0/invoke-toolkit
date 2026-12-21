"""Consumer imports of the supported package-root API."""

# ruff: noqa: F403, F405 -- wildcard imports use the package's declared exports.
# pylint: disable=wildcard-import,unused-wildcard-import

from typing import assert_type

from invoke_toolkit import *


# Referencing every name makes removal from __all__ a typing error.
_PUBLIC_EXPORTS = (
    AmbiguousEnvVar,
    Argument,
    AuthFailure,
    CacheConfig,
    Call,
    Collection,
    CollectionNotFound,
    CommandTimedOut,
    Config,
    Context,
    DirPath,
    DirPathStr,
    Executor,
    Exit,
    FailingResponder,
    Failure,
    Field,
    FieldResolutionRequest,
    FieldResolver,
    FilePath,
    FilePathStr,
    FilePattern,
    FilePatternStr,
    FilesystemLoader,
    Local,
    MockContext,
    ParseError,
    ParseResult,
    Parser,
    ParserContext,
    PlatformError,
    Program,
    Promise,
    Responder,
    ResponseNotAccepted,
    Result,
    RunKwargs,
    Runner,
    StreamWatcher,
    SubprocessPipeError,
    Task,
    ThreadException,
    ToolkitArgument,
    UncastableEnvVar,
    UnexpectedExit,
    UnknownFileType,
    UnpicklableConfigMember,
    WatcherError,
    __version__,  # pylint: disable=undefined-variable
    cache_stats,
    cached,
    call,
    clear_task_cache,
    global_context,
    pty_size,
    run,
    script,
    sudo,
    task,
)


@task
def greet(ctx: Context, name: str = "world") -> str:
    return f"{ctx.config.get('greeting', 'Hello')}, {name}!"


assert_type(Config(), Config)
assert_type(Context(config=Config()), Context)
assert_type(Collection(), Collection)
assert_type(__version__, str)  # pylint: disable=undefined-variable


def run_kwargs_complete_and_type_check(ctx: Context) -> None:
    """`ctx.run` keywords come from `RunKwargs`, so editors complete them."""
    ctx.run("git status --short", hide=True, warn=True, timeout=5)
    # The static form is importable for wrappers that forward run options.
    options: RunKwargs = {"hide": True, "env": {"CI": "1"}}
    ctx.run("git status --short", **options)
