"""Tests for native process snapshots and the ps fallback."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from unittest.mock import patch

import pytest

from iterm_agents.models import ProcessInfo
from iterm_agents.processes import (
    _libproc_process_table,
    _parse_procargs,
    _ps_process_table,
    assertion_pids,
    build_process_table,
)


class TestProcessTable:
    @pytest.mark.skipif(sys.platform != "darwin", reason="IOKit is macOS-only")
    def test_native_assertion_owner(self) -> None:
        with subprocess.Popen(["/usr/bin/caffeinate", "-i", "-t", "3"]) as process:
            try:
                deadline = time.monotonic() + 2
                while process.pid not in assertion_pids("caffeinate command-line tool"):
                    assert time.monotonic() < deadline, "Missing power assertion"
                    time.sleep(0.02)
                assert process.pid not in assertion_pids("Codex is running an active turn")
            finally:
                process.terminate()

    def test_procargs_keep_empty_args_and_drop_the_environment(self) -> None:
        raw = (3).to_bytes(
            4, sys.byteorder
        ) + b"/opt/node\0\0\0\0node\0\0index.js\0CURSOR=/cursor-agent/\0"
        assert _parse_procargs(raw) == ["node", "", "index.js"]

    @pytest.mark.skipif(sys.platform != "darwin", reason="libproc is macOS-only")
    def test_libproc_matches_ps_for_session_processes(self) -> None:
        table = _libproc_process_table({os.getpid()})
        ps_command = subprocess.run(
            ["ps", "-ww", "-o", "command=", "-p", str(os.getpid())],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        assert table[os.getpid()] == ProcessInfo(
            pid=os.getpid(), ppid=os.getppid(), command=ps_command
        )

    def test_falls_back_to_ps_when_libproc_fails(self) -> None:
        with (
            patch("iterm_agents.processes._libproc_process_table", side_effect=OSError),
            patch("iterm_agents.processes.subprocess.run") as run,
        ):
            run.return_value.returncode = 0
            run.return_value.stdout = "PID PPID COMMAND\n 10 1 zsh\n"
            assert build_process_table({10}) == {10: ProcessInfo(10, 1, "zsh")}

    def test_failed_process_scan_is_not_an_empty_snapshot(self) -> None:
        with patch("iterm_agents.processes.subprocess.run") as run:
            run.return_value.returncode = 1
            with pytest.raises(RuntimeError, match="process"):
                _ps_process_table()

    def test_empty_process_output_is_a_failed_scan(self) -> None:
        with patch("iterm_agents.processes.subprocess.run") as run:
            run.return_value.returncode = 0
            run.return_value.stdout = "PID PPID COMMAND\n"
            with pytest.raises(RuntimeError, match="no valid rows"):
                _ps_process_table()


def test_codex_session_id_requires_one_rollout_and_stable_foreground_pid():
    from iterm_agents.processes import codex_session_id

    reference = "123e4567-e89b-12d3-a456-426614174000"
    record = f"n/home/user/.codex/sessions/2026/12/14/rollout-2026-12-14T08-00-00-{reference}.jsonl\0"
    with (
        patch("iterm_agents.processes.foreground_agent", return_value=100) as fg,
        patch("iterm_agents.processes.subprocess.run") as run,
    ):
        run.return_value.stdout = ("p42\0\nf12\0" + record).encode()
        assert codex_session_id(42) == reference
        assert run.call_args.args[0][-2:] == ["-p", "42"]
        run.return_value.stdout += record.replace("123e", "456a").encode()
        assert codex_session_id(42) is None
        run.return_value.stdout = record.replace("sessions", "downloads").encode()
        assert codex_session_id(42) is None
        run.return_value.stdout = record.encode()
        fg.side_effect = [100, 101, None]
        assert codex_session_id(42) is None
        run.reset_mock()
        assert codex_session_id(42) is None
        run.assert_not_called()


def test_foreground_arguments_require_the_same_process():
    from iterm_agents.processes import foreground_arguments

    with (
        patch("iterm_agents.processes.foreground_agent", side_effect=[10, 10, 10, 11]),
        patch("iterm_agents.processes._read_argv", return_value=["codex", "resume", "two words"]),
    ):
        assert foreground_arguments(42, "codex") == ["resume", "two words"]
        assert foreground_arguments(42, "codex") is None
