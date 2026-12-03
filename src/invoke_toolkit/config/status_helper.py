"""
Class that implements the ctx.status through the config class
"""

# pylint: disable=ungrouped-imports
from collections import deque
from collections.abc import Generator
from contextlib import contextmanager

from rich import get_console as get_rich_console
from rich.console import Console, Group, RenderableType
from rich.file_proxy import FileProxy
from rich.live import Live
from rich.panel import Panel
from rich.spinner import Spinner
from rich.status import Status
from rich.style import StyleType
from rich.text import Text

from invoke_toolkit.output import get_console

MAX_OUTPUT_LINES = 3


class NoOpStatus:
    """A no-op status object that prints messages on enter and exit"""

    def __init__(
        self,
        status: RenderableType | None = None,
        console: Console | None = None,
    ):
        self.status = status
        self.console = console or get_console()

    def __enter__(self) -> "NoOpStatus":
        """Print status message on enter"""
        if self.status:
            self.console.print(f"[bold blue]→[/bold blue] {self.status}")
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        """Print status message on exit"""
        if self.status:
            self.console.print(f"[bold green]✓[/bold green] {self.status}")

    def update(
        self,
        status: RenderableType | None = None,
        *,
        spinner: str | None = None,
        spinner_style: StyleType | None = None,
        speed: float | None = None,
    ) -> None:
        """No-op update"""

    def stop(self) -> None:
        """No-op stop"""

    def capture_line(self, line: str) -> None:
        """No-op capture"""


class VerboseStatus:  # pylint: disable=too-many-instance-attributes
    """Status that shows the last N lines of command output below the spinner."""

    def __init__(
        self,
        status: RenderableType,
        *,
        console: Console | None = None,
        spinner: str = "dots",
        spinner_style: StyleType = "status.spinner",
        speed: float = 1.0,
        refresh_per_second: float = 12.5,
        max_lines: int = MAX_OUTPUT_LINES,
        redirect_io: bool = True,
    ):
        self.status = status
        self.spinner_style = spinner_style
        self.speed = speed
        self._lines: deque[str] = deque(maxlen=max_lines)
        self._spinner = Spinner(spinner, text=status, style=spinner_style, speed=speed)
        self._console = console or get_console()
        self._live = Live(
            self._build_renderable(),
            console=self._console,
            refresh_per_second=refresh_per_second,
            transient=True,
            redirect_stdout=redirect_io,
            redirect_stderr=redirect_io,
        )

    def _build_renderable(self) -> RenderableType:
        """Build the composite renderable: spinner + output panel."""
        if not self._lines:
            return self._spinner
        output_text = Text("\n".join(self._lines), style="dim")
        panel = Panel(
            output_text,
            border_style="dim",
            padding=(0, 1),
            expand=True,
        )
        return Group(self._spinner, panel)

    def capture_line(self, line: str) -> None:
        """Append a line of output and refresh the live display."""
        self._lines.append(line.rstrip("\n\r"))
        self._live.update(self._build_renderable())

    def update(
        self,
        status: RenderableType | None = None,
        *,
        spinner: str | None = None,
        spinner_style: StyleType | None = None,
        speed: float | None = None,
    ) -> None:
        """Update the status text or spinner parameters."""
        if status is not None:
            self.status = status
        if spinner_style is not None:
            self.spinner_style = spinner_style
        if speed is not None:
            self.speed = speed
        if spinner is not None:
            self._spinner = Spinner(
                spinner, text=self.status, style=self.spinner_style, speed=self.speed
            )
        else:
            self._spinner.update(
                text=self.status, style=self.spinner_style, speed=self.speed
            )
        self._live.update(self._build_renderable())

    def refresh(self) -> None:
        """Render the current status immediately."""
        self._live.refresh()

    def start(self) -> None:
        """Start the live display."""
        self._live.start()

    def stop(self) -> None:
        """Stop the live display."""
        self._live.stop()

    def __enter__(self) -> "VerboseStatus":
        self.start()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.stop()


class StatusHelper:
    """
    A bridge to insert rich's status bound to a console into a invoke config, so
    it can be accessed from the task's context
    """

    _current_status: Status | VerboseStatus | None
    _disabled: bool
    _show_command_output: bool

    def __init__(
        self,
        console: Console,
        disabled: bool = False,
        show_command_output: bool = False,
    ):
        self.console = console or get_console()
        self._current_status = None
        self._disabled = disabled
        self._show_command_output = show_command_output
        self._condition_active = False
        self._condition_scope = False

    def _live_display_active(self) -> bool:
        # Rich 13 used a single Live; newer versions maintain a per-console stack.
        consoles = (
            self.console,
            get_console("out"),
            get_console("log"),
            get_rich_console(),
        )
        return any(
            getattr(console, "_live_stack", None)
            or getattr(console, "_live", None)
            or isinstance(console.file, FileProxy)
            for console in consoles
        )

    def _interactive_streams(self) -> bool:
        return all(
            console.is_terminal
            and console.is_interactive
            and not console.is_dumb_terminal
            for console in (self.console, get_console("out"))
        )

    @contextmanager
    def condition_progress(self, message: str) -> Generator[None, None, None]:
        """Show a transient stderr spinner only when both streams are interactive."""
        if self._condition_scope:
            yield
            return
        self._condition_scope = True
        try:
            if (
                self._disabled
                or self.console.no_color
                or not self._interactive_streams()
                or self._current_status is not None
                or self._live_display_active()
            ):
                yield
                return
            spinner = VerboseStatus(message, console=self.console, redirect_io=False)
            self._condition_active = True
            try:
                with spinner as self._current_status:
                    spinner.refresh()
                    yield
            finally:
                self._current_status = None
                self._condition_active = False
        finally:
            self._condition_scope = False

    def update_condition_progress(self, message: str) -> None:
        """Update only a condition-owned display, not an enclosing task's status."""
        if self._condition_active and isinstance(self._current_status, VerboseStatus):
            self._current_status.update(message)
            self._current_status.refresh()

    @contextmanager
    def status(
        self,
        status: RenderableType,
        *,
        spinner: str = "dots",
        spinner_style: StyleType = "status.spinner",
        speed: float = 1.0,
        refresh_per_second: float = 12.5,
    ) -> Generator[Status | VerboseStatus | NoOpStatus, None, None]:
        """Context manager for status management"""
        if self._disabled:
            with NoOpStatus(status=status, console=self.console) as noop:
                yield noop
            return

        if self._current_status is not None:
            # Nested status: update the existing one
            self._current_status.update(
                status, spinner=spinner, spinner_style=spinner_style, speed=speed
            )
            if self._condition_active and isinstance(
                self._current_status, VerboseStatus
            ):
                self._current_status.refresh()
            yield self._current_status
        elif self._condition_scope and self._live_display_active():
            # Preserve the enclosing display; don't render a second spinner.
            yield NoOpStatus(console=self.console)
        else:
            display = (
                VerboseStatus(
                    status,
                    console=self.console,
                    spinner=spinner,
                    spinner_style=spinner_style,
                    speed=speed,
                    refresh_per_second=refresh_per_second,
                )
                if self._show_command_output
                else self.console.status(
                    status,
                    spinner=spinner,
                    spinner_style=spinner_style,
                    speed=speed,
                    refresh_per_second=refresh_per_second,
                )
            )
            try:
                with display as self._current_status:
                    yield self._current_status
            finally:
                self._current_status = None

    def capture_line(self, line: str) -> None:
        """Feed a line of output to the current verbose status display."""
        if isinstance(self._current_status, VerboseStatus):
            self._current_status.capture_line(line)

    @property
    def is_verbose(self) -> bool:
        """Whether the current status is a VerboseStatus."""
        return not self._condition_active and isinstance(
            self._current_status, VerboseStatus
        )

    def status_update(
        self,
        status: RenderableType | None = None,
        *,
        spinner: str | None = None,
        spinner_style: StyleType | None = None,
        speed: float | None = None,
    ) -> None:
        """Wrapper on Status.update"""
        if self._disabled:
            return

        if self._current_status:
            self._current_status.update(
                status, spinner=spinner, spinner_style=spinner_style, speed=speed
            )

    def status_stop(self) -> None:
        """Cancels the status. This will allow to use the REPL in debugging breakpoints"""
        if self._disabled:
            return

        if self._current_status:
            self._current_status.stop()
