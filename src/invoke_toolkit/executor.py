"""
Custom executor class to for Syntax highlighted output
"""

# Field cleanup is only needed once task execution begins.
__lazy_modules__ = {"invoke_toolkit.field_resolvers"}

import inspect
from collections.abc import Generator, Sequence
from contextlib import ExitStack, closing, nullcontext
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Optional, cast

from invoke.exceptions import Exit
from invoke.executor import Executor
from invoke.parser import ParseResult
from invoke.parser.context import ParserContext
from invoke.runners import Result
from invoke.tasks import Call, Task
from invoke.util import debug

from invoke_toolkit.collections import ToolkitCollection
from invoke_toolkit.config import ToolkitConfig
from invoke_toolkit.config.status_helper import StatusHelper
from invoke_toolkit.context import ToolkitContext
from invoke_toolkit.context.async_tools import async_task_context
from invoke_toolkit.field_resolvers import FieldCleanupManager
from invoke_toolkit.output import get_console
from invoke_toolkit.tasks.tasks import ToolkitCall, _Condition


@dataclass(frozen=True)
class _ConditionalHook:
    condition: _Condition
    owner: str
    phase: Literal["pre", "post"]


_ExecutionStep = tuple[ToolkitCall, ToolkitContext]
_PlanEntry = ToolkitCall | _ConditionalHook
_TaskInput = str | tuple[str, dict[str, Any]] | ParserContext


class ToolkitExecutor(Executor):
    """Task execution"""

    config: ToolkitConfig

    def __init__(  # pylint: disable=super-init-not-called
        self,
        collection: "ToolkitCollection",
        config: Optional["ToolkitConfig"] = None,
        core: Optional["ParseResult"] = None,
    ) -> None:
        """
        Initialize executor with handles to necessary data structures.

        :param collection:
            A `.Collection` used to look up requested tasks (and their default
            config data, if any) by name during execution.

        :param config:
            An optional `.Config` holding configuration state. Defaults to an
            empty `.Config` if not given.

        :param core:
            An optional `.ParseResult` holding parsed core program arguments.
            Defaults to an empty `.ParseResult` if not given.

        .. versionchanged:: invoke 3.0
            ``self.core`` now defaults to ``ParseResult()`` instead of
            ``None``, matching upstream ``Executor`` behaviour and ensuring
            ``core_parse_result.remainder`` is always accessible.
        """
        self.collection = collection
        self.config = config if config is not None else ToolkitConfig()
        self.core = core if core is not None else ParseResult()

    async def execute_async(self, *tasks: _TaskInput) -> dict[Task, Any]:
        """Execute task calls in order, awaiting coroutine task results."""
        with closing(self._execution(tasks)) as execution:
            result = None
            while True:
                try:
                    call, context = execution.send(result)
                except StopIteration as done:
                    return done.value
                scope = (
                    async_task_context()
                    if inspect.iscoroutinefunction(call.task.body)
                    else nullcontext()
                )
                with scope:
                    result = call.task(context, *call.args, **call.kwargs)
                    if inspect.isawaitable(result):
                        result = await result

    def execute(self, *tasks: _TaskInput) -> dict[Task, Result]:
        """Execute one or more tasks in sequence."""
        debug(f"Examining top level tasks {list(tasks)!r}")
        with closing(self._execution(tasks)) as execution:
            result = None
            while True:
                try:
                    call, context = execution.send(result)
                except StopIteration as done:
                    return done.value
                result = call.task(context, *call.args, **call.kwargs)

    def _execution(
        self, tasks: tuple[_TaskInput, ...]
    ) -> Generator[_ExecutionStep, Any, dict[Task, Any]]:
        """Yield calls to the sync/async driver and receive their completed results."""
        direct = self.normalize(tasks)
        cleanup = FieldCleanupManager()
        results = {}
        failed = True
        try:
            for entry in self._plan(direct, self.config):
                if isinstance(entry, _ConditionalHook):
                    yield from self._run_hook(entry, self.config, cleanup)
                    continue
                context = self._make_context(entry, self.config, cleanup)
                autoprint = entry in direct and entry.autoprint
                result = yield entry, context
                if autoprint:
                    if isinstance(result, (str, Path)):
                        print(result)
                    else:
                        get_console("out").print(result)
                results[entry.task] = result
            failed = False
            return results
        finally:
            cleanup.close_pipeline(failed)

    def _make_context(
        self,
        call: ToolkitCall,
        config: ToolkitConfig,
        cleanup: FieldCleanupManager,
        *,
        isolated: bool = False,
    ) -> ToolkitContext:
        collection_config = self.collection.configuration(call.called_as)
        config.load_collection(
            deepcopy(collection_config) if isolated else collection_config
        )
        config.load_shell_env()
        context = call.make_context(config, core_parse_result=self.core)
        context._set("_field_cleanup", cleanup)
        return context

    def _plan(self, calls: Sequence[Call], config: ToolkitConfig) -> list[_PlanEntry]:
        expanded = self.expand_calls(calls)
        try:
            dedupe = config.tasks.dedupe
        except AttributeError:
            dedupe = True
        if not dedupe:
            return expanded
        if not any(isinstance(entry, _ConditionalHook) for entry in expanded):
            return cast(list[_PlanEntry], self.dedupe(cast(list[Call], expanded)))
        # Invoke compares calls by task and arguments. Keep its dedupe separate
        # from condition nodes, which must always evaluate in position.
        ordinary = self.dedupe([entry for entry in expanded if isinstance(entry, Call)])
        remaining = iter(ordinary)
        next_call = next(remaining, None)
        plan = []
        for entry in expanded:
            if isinstance(entry, _ConditionalHook):
                plan.append(entry)
            elif entry is next_call:
                plan.append(entry)
                next_call = next(remaining, None)
        return plan

    def _run_hook(
        self,
        hook: _ConditionalHook,
        config: ToolkitConfig,
        cleanup: FieldCleanupManager,
        parent_status: StatusHelper | None = None,
    ) -> Generator[_ExecutionStep, Any, None]:
        with ExitStack() as stack:
            status = parent_status

            def evaluate(
                operand: Task | Call | _Condition,
            ) -> Generator[_ExecutionStep, Any, bool]:
                nonlocal status
                if isinstance(operand, _Condition):
                    left = yield from evaluate(operand.left)
                    if left == (operand.operator == "or"):
                        return left
                    return (yield from evaluate(operand.right))

                check = self._as_call(operand)
                # Invoke's Config.clone() shares mutable objects nested in lists
                # and tuples, and does not preserve the full current config state.
                snapshot = deepcopy(config)
                result = None
                message = f"Checking {check.task.name}"
                for entry in self._plan([check], snapshot):
                    if isinstance(entry, _ConditionalHook):
                        yield from self._run_hook(entry, snapshot, cleanup, status)
                        continue
                    context = self._make_context(
                        entry, snapshot, cleanup, isolated=True
                    )
                    if status is None:
                        status = context._status_helper
                        stack.enter_context(status.condition_progress(message))
                    elif entry is check:
                        status.update_condition_progress(message)
                    context._set("_status_helper", status)
                    value = yield entry, context
                    if inspect.isawaitable(value):
                        if inspect.iscoroutine(value):
                            value.close()
                        raise TypeError(
                            "Async conditional checks require execute_async()"
                        )
                    if entry is check:
                        result = value
                return result is not False

            passed = yield from evaluate(hook.condition)
            if not passed:
                raise Exit(
                    f"Task {hook.owner!r}: {hook.phase} condition not met", code=1
                )

    @staticmethod
    def _as_call(item: Task | Call) -> ToolkitCall:
        if isinstance(item, ToolkitCall):
            return item
        if isinstance(item, Call):
            return ToolkitCall(item.task, item.called_as, item.args, item.kwargs)
        return ToolkitCall(item)

    def normalize(
        self,
        tasks: tuple[_TaskInput, ...],
    ) -> list[Call]:
        """
        Transform arbitrary task list w/ various types, into `.Call` objects.

        See docstring for `~.Executor.execute` for details.

        .. versionadded:: 1.0
        """
        calls: list[Call] = []
        for task in tasks:
            name: str | None
            kwargs: dict[str, Any]
            if isinstance(task, str):
                name = task
                kwargs = {}
            elif isinstance(task, ParserContext):
                name = task.name
                kwargs = task.as_kwargs
            else:
                name, kwargs = task
            c = ToolkitCall(self.collection[name], kwargs=kwargs, called_as=name)
            calls.append(c)
        if not tasks and self.collection.default is not None:
            calls = [ToolkitCall(self.collection[self.collection.default])]
        return calls

    def dedupe(self, calls: list[Call]) -> list[Call]:
        """
        Deduplicate a list of `tasks <.Call>`.

        :param calls: An iterable of `.Call` objects representing tasks.

        :returns: A list of `.Call` objects.

        .. versionadded:: 1.0
        """
        deduped = []
        debug("Deduplicating tasks...")
        for call in calls:
            if call not in deduped:
                debug(f"{call!r}: no duplicates found, ok")
                deduped.append(call)
            else:
                debug(f"{call!r}: found in list already, skipping")
        return deduped

    def expand_calls(  # ty: ignore[incompatible-method-override]
        self, calls: Sequence[Any]
    ) -> list[_PlanEntry]:
        """
        Expand ordinary pre/post calls while retaining conditional hook trees.

        The default implementation of this method simply adds a task's
        pre/post-task list before/after the task itself, as necessary.

        Subclasses may wish to do other things in addition (or instead of) the
        above, such as multiplying the `calls <.Call>` by argument vectors or
        similar.

        .. versionadded:: 1.0
        """
        ret: list[_PlanEntry] = []
        for item in calls:
            if isinstance(item, (list, tuple)):
                ret.extend(self.expand_calls(item))
                continue
            call = self._as_call(item)
            debug(f"Expanding task-call {call!r}")
            ret.extend(self._expand_hooks(call.pre, call.task.name, "pre"))
            ret.append(call)
            ret.extend(self._expand_hooks(call.post, call.task.name, "post"))
        return ret

    def _expand_hooks(
        self, hooks: Sequence[Any], owner: str, phase: Literal["pre", "post"]
    ) -> Generator[_PlanEntry, None, None]:
        for hook in hooks:
            if isinstance(hook, _Condition):
                yield _ConditionalHook(hook, owner, phase)
            elif isinstance(hook, (list, tuple)):
                yield from self._expand_hooks(hook, owner, phase)
            else:
                yield from self.expand_calls([hook])
