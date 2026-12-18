"""Opt-in terminal screen snapshots through the external Herdr Core CLI."""

from collections.abc import Generator, Sequence
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from typing import Any
from uuid import uuid4

__all__ = ["HerdrError", "LiveScreen", "live_screen"]


class HerdrError(RuntimeError):
    """Herdr Core could not launch, read, wait for, or clean up a terminal."""


class LiveScreen:
    """A terminal owned by an active :func:`live_screen` context."""

    def __init__(self, hc: str, env: dict[str, str], terminal: str) -> None:
        self._hc = hc
        self._env = env
        self._terminal = terminal
        self._closed = False

    def read(self) -> str:
        """Return the current screen as text, without scrollback."""
        response = self._request("read", self._terminal, "--json", "--lines", "0")
        text = response.get("text")
        if not isinstance(text, str):
            raise HerdrError("hc read did not return screen text")
        return text

    def wait(self, *, timeout: int = 180) -> int:
        """Return the program's exit code, including nonzero codes.

        Raise TimeoutError on a check-in timeout, or HerdrError if the terminal
        stopped working without reporting a process exit code.
        """
        if timeout < 1:
            raise ValueError("timeout must be at least 1 second")
        response = self._request(
            "wait",
            self._terminal,
            "--json",
            "--timeout",
            str(timeout),
            limit=timeout + 10,
        )
        if response.get("reason") == "timeout":
            raise TimeoutError("the Herdr Core terminal is still running")
        code = response.get("exit_code")
        if response.get("ended") is not True or type(code) is not int:
            raise HerdrError("hc wait did not report a process exit code")
        return code

    def _request(self, *args: str, limit: int = 10) -> dict[str, Any]:
        if self._closed:
            raise HerdrError("the Herdr Core screen context is closed")
        return _request(self._hc, self._env, *args, limit=limit)


def _request(
    hc: str, env: dict[str, str], *args: str, limit: int = 10
) -> dict[str, Any]:
    try:
        result = subprocess.run(
            [hc, *args],
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=limit,
        )
    except subprocess.TimeoutExpired:
        raise HerdrError(f"hc {args[0]} did not respond") from None
    except OSError:
        raise HerdrError(f"could not execute hc {args[0]}") from None
    if result.returncode:
        raise HerdrError(f"hc {args[0]} failed (CLI exit status {result.returncode})")
    try:
        response = json.loads(result.stdout)
    except ValueError:
        raise HerdrError(f"hc {args[0]} did not return valid JSON") from None
    if not isinstance(response, dict):
        raise HerdrError(f"hc {args[0]} did not return a JSON object")
    return response


@contextmanager
def live_screen(
    argv: Sequence[str], *, cwd: str | os.PathLike[str] | None = None
) -> Generator[LiveScreen, None, None]:
    """Run argv in a private Herdr Core session on macOS or Linux.

    The external ``hc`` must be on PATH. A single PTY merges stdout and
    stderr. Herdr Core can store unredacted screen text in private scratch
    files. Exiting the context stops the session and removes those files.
    """
    if isinstance(argv, str) or not argv or not argv[0]:
        raise ValueError("argv must be a nonempty sequence beginning with a program")
    if os.name != "posix":
        raise HerdrError("Herdr Core screen sessions require a POSIX system")
    executable = shutil.which("hc")
    if executable is None:
        raise HerdrError("Herdr Core's external hc executable was not found on PATH")
    hc = os.path.abspath(executable)
    command_dir = str(Path(cwd).absolute() if cwd is not None else Path.cwd())
    # Keep Unix socket paths short even when TMPDIR is deeply nested.
    with TemporaryDirectory(prefix="intk-hc-", dir="/tmp") as scratch:
        env = os.environ.copy()
        for key in ("HC_TERMINAL_ID", "HC_TERMINAL_SOCKET"):
            env.pop(key, None)
        env["HC_SESSION"] = f"intk-{uuid4().hex}"
        env["HC_SOCKET"] = f"{scratch}/hc.sock"
        for kind in (
            "CACHE_HOME",
            "CONFIG_HOME",
            "DATA_HOME",
            "RUNTIME_DIR",
            "STATE_HOME",
        ):
            path = Path(scratch, kind.lower())
            path.mkdir(mode=0o700)
            env[f"XDG_{kind}"] = str(path)

        screen = None
        original_error: BaseException | None = None
        try:
            # hc treats some single arguments as shell lines. A fixed argv
            # prefix preserves literal argument handling even for one program.
            launch = _request(
                hc,
                env,
                "run",
                "--bg",
                "--json",
                "--no-parent",
                "--cwd",
                command_dir,
                "--",
                sys.executable,
                "-I",
                "-S",
                "-c",
                "import os, sys; os.execvp(sys.argv[1], sys.argv[1:])",
                *argv,
            )
            terminal = launch.get("address")
            if not isinstance(terminal, str) or not terminal:
                raise HerdrError("hc run did not return a terminal address")
            screen = LiveScreen(hc, env, terminal)
            yield screen
        except BaseException as error:
            original_error = error
            raise
        finally:
            if screen is not None:
                screen._closed = True
            # The core owns only this context's programs, even when launch fails
            # before returning an address or the caller exits early.
            try:
                _request(hc, env, "server", "stop", "--json", limit=35)
            except HerdrError as cleanup_error:
                if original_error is None:
                    raise
                original_error.add_note(str(cleanup_error))
