"""Contract tests for the opt-in live screen requested in issue #175."""

import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from invoke_toolkit.herdr import HerdrError, live_screen


@pytest.fixture
def hc_protocol(monkeypatch):
    """Stand in at the CLI boundary; actual screen rendering belongs to hc."""
    calls = []
    responses = {
        "run": {"address": "t1", "state": "live"},
        "read": {
            "text": "Building sample package\n",
            "how": "screen",
            "complete": True,
        },
        "wait": {"ended": True, "exit_code": 7, "reason": "exit"},
        "server": {"stopped": True},
    }

    def execute(args, *, env, **kwargs):
        calls.append((args, env))
        return subprocess.CompletedProcess(
            args, 0, json.dumps(responses[args[1]]).encode()
        )

    def find_hc(name):
        assert name == "hc"
        return "/opt/tools/hc"

    monkeypatch.setattr(shutil, "which", find_hc)
    monkeypatch.setattr(subprocess, "run", execute)
    return calls, responses


def test_screen_only_read_and_exit_status(hc_protocol, tmp_path):
    calls, _ = hc_protocol
    argv = ["intk", "-O", "demo", "--label", "sample; not a shell command"]
    with live_screen(argv, cwd=tmp_path) as screen:
        assert screen.read() == "Building sample package\n"
        assert screen.wait(timeout=4) == 7

    assert [args for args, _ in calls] == [
        [
            "/opt/tools/hc",
            "run",
            "--bg",
            "--json",
            "--no-parent",
            "--cwd",
            str(tmp_path),
            "--",
            sys.executable,
            "-I",
            "-S",
            "-c",
            "import os, sys; os.execvp(sys.argv[1], sys.argv[1:])",
            *argv,
        ],
        ["/opt/tools/hc", "read", "t1", "--json", "--lines", "0"],
        ["/opt/tools/hc", "wait", "t1", "--json", "--timeout", "4"],
        ["/opt/tools/hc", "server", "stop", "--json"],
    ]


def test_isolated_session_cleans_up_when_caller_aborts(hc_protocol, monkeypatch):
    calls, _ = hc_protocol
    monkeypatch.setenv("HC_SESSION", "personal")
    monkeypatch.setenv("HC_SOCKET", "/personal/hc.sock")
    monkeypatch.setenv("HC_TERMINAL_ID", "t99")
    monkeypatch.setenv("HC_TERMINAL_SOCKET", "/personal/hc.sock")
    homes = ("CACHE_HOME", "CONFIG_HOME", "DATA_HOME", "RUNTIME_DIR", "STATE_HOME")
    for home in homes:
        monkeypatch.setenv(f"XDG_{home}", f"/personal/{home}")

    with pytest.raises(RuntimeError, match="stop reading"):
        with live_screen(["intk", "demo"]) as screen:
            env = calls[0][1]
            scratch = Path(env["HC_SOCKET"]).parent
            assert env["HC_SESSION"] != "personal"
            assert "HC_TERMINAL_ID" not in env
            assert "HC_TERMINAL_SOCKET" not in env
            assert all(Path(env[f"XDG_{home}"]).parent == scratch for home in homes)
            assert scratch.stat().st_mode & 0o777 == 0o700
            raise RuntimeError("stop reading")
    assert calls[-1][0][1:3] == ["server", "stop"]
    assert calls[-1][1] == env
    assert not scratch.exists()
    with pytest.raises(HerdrError, match="context is closed"):
        screen.read()
    with live_screen(["intk", "demo"]):
        assert calls[-1][1]["HC_SESSION"] != env["HC_SESSION"]


def test_missing_hc_is_only_reported_on_opt_in(monkeypatch):
    monkeypatch.setenv("PATH", "")
    with pytest.raises(HerdrError, match="executable was not found on PATH"):
        with live_screen(["intk", "demo"]):
            pytest.fail("entered a live screen context without hc")


def test_wait_timeout_does_not_report_an_exit(hc_protocol):
    _, responses = hc_protocol
    responses["wait"] = {"ended": False, "exit_code": None, "reason": "timeout"}
    with live_screen(["intk", "demo"]) as screen:
        with pytest.raises(TimeoutError, match="still running"):
            screen.wait(timeout=1)
