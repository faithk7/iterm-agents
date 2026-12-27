"""Tests for agent detection logic."""

from __future__ import annotations

import subprocess
import sys
from unittest.mock import patch

import pytest

from iterm_agents.detector import (
    AgentState,
    AgentType,
    ProcessInfo,
    _build_children,
    _comm_basename,
    _detect_claude_state,
    _detect_codex_state,
    _find_ancestor_pid,
    _get_codex_active_pids,
    _get_descendants,
    _is_agent_process,
    _is_claude_process,
    _is_codex_process,
    detect_agents,
)


def _make_table(procs: list[tuple[int, int, str]]) -> dict[int, ProcessInfo]:
    return {pid: ProcessInfo(pid=pid, ppid=ppid, command=command) for pid, ppid, command in procs}


class TestCommBasename:
    def test_simple(self) -> None:
        assert _comm_basename("claude") == "claude"

    def test_full_path(self) -> None:
        assert _comm_basename("/usr/local/bin/claude") == "claude"

    def test_nested_path(self) -> None:
        assert _comm_basename("/a/b/c/codex") == "codex"

    def test_just_slash(self) -> None:
        assert _comm_basename("/") == ""


class TestIsAgentProcess:
    def test_claude(self) -> None:
        assert _is_claude_process("claude")
        assert _is_claude_process("/usr/local/bin/claude")

    @pytest.mark.parametrize(
        ("command", "expected"),
        [
            ("/Users/test/.local/share/claude/versions/2.1.302", True),
            ("/Users/test/.local/share/claude/versions/2.1.302 --resume", True),
            ("/opt/claude/versions/3.0.0-beta.1+build.42", True),
            ("node /opt/node_modules/@anthropic-ai/claude-code/cli.js --resume", True),
            ("/opt/bin/node /opt/node_modules/@anthropic-ai/claude-code/cli.js", True),
            ("/opt/other/versions/2.1.302", False),
            ("/opt/claude/versions/helper", False),
            ("/opt/claude/versions/2.1.302/helper", False),
            ("echo /Users/test/.local/share/claude/versions/2.1.302", False),
            ("node /opt/node_modules/other/claude-code/cli.js", False),
            ("node -e /opt/node_modules/@anthropic-ai/claude-code/cli.js", False),
            ("node --eval=/opt/node_modules/@anthropic-ai/claude-code/cli.js", False),
            ("echo node /opt/node_modules/@anthropic-ai/claude-code/cli.js", False),
        ],
    )
    def test_native_claude_executable(self, command: str, expected: bool) -> None:
        assert _is_claude_process(command) is expected
        assert _is_agent_process(command) is expected

    def test_codex(self) -> None:
        assert _is_codex_process("codex")
        assert _is_codex_process("/home/user/.local/bin/codex")

    def test_not_agent(self) -> None:
        assert not _is_agent_process("bash")
        assert not _is_agent_process("node")

    def test_partial_name_not_matched(self) -> None:
        assert not _is_claude_process("claude-helper")
        assert not _is_codex_process("codex-sandbox")

    @pytest.mark.parametrize(
        "command",
        [
            "node /tmp/server.js --input /tmp/cursor-agent/versions/v1/index.js",
            "node -e /tmp/cursor-agent/versions/v1/index.js",
            "node --eval=/tmp/cursor-agent/index.js",
            "node --require=/tmp/cursor-agent/index.js /tmp/other.js",
            "node /Applications/Cursor.app/Contents/Resources/app/cursor-agent/index.js",
            "agent /tmp/cursor-agent/index.js.bak",
        ],
    )
    def test_cursor_path_is_not_the_invoked_script(self, command: str) -> None:
        assert not _is_agent_process(command)

    def test_homebrew_cursor_node_launcher(self) -> None:
        script = "/opt/homebrew/Caskroom/cursor-cli/2026.12.23-045d656/dist-package/index.js"
        assert _is_agent_process(f"node --use-system-ca {script}")

    def test_is_agent_matches_either(self) -> None:
        assert _is_agent_process("claude")
        assert _is_agent_process("codex")
        assert not _is_agent_process("vim")


class TestDescendants:
    def test_finds_children(self) -> None:
        table = _make_table(
            [
                (1, 0, "init"),
                (10, 1, "bash"),
                (20, 10, "claude"),
                (30, 20, "caffeinate"),
                (40, 20, "node"),
            ]
        )
        desc = _get_descendants(_build_children(table), 20)
        pids = {d.pid for d in desc}
        assert pids == {30, 40}

    def test_deep_tree(self) -> None:
        table = _make_table(
            [
                (1, 0, "init"),
                (10, 1, "bash"),
                (20, 10, "codex"),
                (30, 20, "sandbox-exec"),
                (40, 30, "bash"),
                (50, 40, "python"),
            ]
        )
        desc = _get_descendants(_build_children(table), 20)
        pids = {d.pid for d in desc}
        assert pids == {30, 40, 50}

    def test_no_descendants(self) -> None:
        table = _make_table([(20, 10, "claude")])
        desc = _get_descendants(_build_children(table), 20)
        assert desc == []

    def test_nonexistent_pid(self) -> None:
        table = _make_table([(20, 10, "claude")])
        desc = _get_descendants(_build_children(table), 999)
        assert desc == []


class TestFindAncestor:
    def test_finds_ancestor(self) -> None:
        table = _make_table(
            [
                (1, 0, "init"),
                (10, 1, "bash"),
                (20, 10, "claude"),
            ]
        )
        assert _find_ancestor_pid(table, 20, {10}) == 10

    def test_no_match(self) -> None:
        table = _make_table(
            [
                (1, 0, "init"),
                (10, 1, "bash"),
                (20, 10, "claude"),
            ]
        )
        assert _find_ancestor_pid(table, 20, {99}) is None

    def test_self_is_target(self) -> None:
        table = _make_table(
            [
                (10, 1, "bash"),
                (20, 10, "claude"),
            ]
        )
        assert _find_ancestor_pid(table, 10, {10}) == 10

    def test_deep_ancestor(self) -> None:
        table = _make_table(
            [
                (1, 0, "init"),
                (10, 1, "bash"),
                (20, 10, "zsh"),
                (30, 20, "node"),
                (40, 30, "claude"),
            ]
        )
        assert _find_ancestor_pid(table, 40, {10}) == 10


class TestDetectClaudeState:
    def test_running_with_caffeinate(self) -> None:
        table = _make_table(
            [
                (20, 10, "claude"),
                (30, 20, "caffeinate"),
            ]
        )
        assert _detect_claude_state(_build_children(table), 20) == AgentState.RUNNING

    def test_idle_without_caffeinate(self) -> None:
        table = _make_table(
            [
                (20, 10, "claude"),
            ]
        )
        assert _detect_claude_state(_build_children(table), 20) == AgentState.IDLE

    def test_running_with_deep_caffeinate(self) -> None:
        table = _make_table(
            [
                (20, 10, "claude"),
                (30, 20, "node"),
                (40, 30, "caffeinate"),
            ]
        )
        assert _detect_claude_state(_build_children(table), 20) == AgentState.RUNNING

    def test_idle_with_unrelated_children(self) -> None:
        table = _make_table(
            [
                (20, 10, "claude"),
                (30, 20, "node"),
                (40, 20, "python"),
            ]
        )
        assert _detect_claude_state(_build_children(table), 20) == AgentState.IDLE


class TestDetectCodexState:
    def test_running_with_sandbox(self) -> None:
        table = _make_table(
            [
                (20, 10, "codex"),
                (30, 20, "sandbox-exec"),
            ]
        )
        assert _detect_codex_state(_build_children(table), 20) == AgentState.RUNNING

    def test_running_with_bwrap(self) -> None:
        table = _make_table(
            [
                (20, 10, "codex"),
                (30, 20, "bwrap"),
            ]
        )
        assert _detect_codex_state(_build_children(table), 20) == AgentState.RUNNING

    def test_running_with_linux_sandbox(self) -> None:
        table = _make_table(
            [
                (20, 10, "codex"),
                (30, 20, "codex-linux-sandbox"),
            ]
        )
        assert _detect_codex_state(_build_children(table), 20) == AgentState.RUNNING

    def test_idle_without_sandbox(self) -> None:
        table = _make_table(
            [
                (20, 10, "codex"),
            ]
        )
        assert _detect_codex_state(_build_children(table), 20) == AgentState.IDLE

    def test_idle_with_non_sandbox_children(self) -> None:
        """Non-sandbox children don't affect _detect_codex_state directly.
        IOKit assertion check in detect_agents handles the running detection."""
        table = _make_table(
            [
                (20, 10, "codex"),
                (30, 20, "npm exec freee-mcp"),
                (40, 20, "sleep"),
            ]
        )
        # _detect_codex_state only checks for sandbox-exec descendants
        assert _detect_codex_state(_build_children(table), 20) == AgentState.IDLE


class TestGetCodexActivePids:
    @pytest.fixture(autouse=True)
    def use_pmset_fallback(self):
        with patch("iterm_agents.detector.assertion_pids", side_effect=OSError):
            yield

    @pytest.mark.parametrize("active", [False, True])
    def test_invalid_utf8_in_unrelated_assertion_does_not_hide_codex(self, active: bool) -> None:
        # pmset can emit a device name containing a legacy-encoded byte.
        # Exercise subprocess decoding, rather than mocking an already decoded string.
        output = b'pid 411(WindowServer): named: "Qu\xe9s Trackpad"\n'
        if active:
            output += b'pid 100(codex): named: "Codex is running an active turn"\n'
        run = subprocess.run
        command = [sys.executable, "-c", f"import sys; sys.stdout.buffer.write({output!r})"]
        with patch(
            "iterm_agents.detector.subprocess.run",
            side_effect=lambda _args, **kwargs: run(command, **kwargs),
        ):
            assert _get_codex_active_pids() == ({100} if active else set())

    def test_parses_active_pid(self) -> None:
        pmset_output = (
            "Listed by owning process:\n"
            "   pid 90513(codex-aarch64-apple-darwin): [0x0004055400018f9a]"
            " 00:00:10 PreventUserIdleSystemSleep"
            ' named: "Codex is running an active turn"\n'
            "   pid 384(powerd): [0x0003db9300018771]"
            " 02:55:59 PreventUserIdleSystemSleep"
            ' named: "Powerd - Prevent sleep while display is on"\n'
        )
        with patch("iterm_agents.detector.subprocess.run") as mock_run:
            mock_run.return_value.returncode = 0
            mock_run.return_value.stdout = pmset_output
            pids = _get_codex_active_pids()
        assert pids == {90513}

    def test_multiple_active_codex(self) -> None:
        pmset_output = (
            "   pid 100(codex-aarch64-apple-darwin): [0x01]"
            " 00:00:05 PreventUserIdleSystemSleep"
            ' named: "Codex is running an active turn"\n'
            "   pid 200(codex-aarch64-apple-darwin): [0x02]"
            " 00:00:03 PreventUserIdleSystemSleep"
            ' named: "Codex is running an active turn"\n'
        )
        with patch("iterm_agents.detector.subprocess.run") as mock_run:
            mock_run.return_value.returncode = 0
            mock_run.return_value.stdout = pmset_output
            pids = _get_codex_active_pids()
        assert pids == {100, 200}

    def test_no_active_codex(self) -> None:
        pmset_output = (
            "   pid 384(powerd): [0x01]"
            " 02:55:59 PreventUserIdleSystemSleep"
            ' named: "Powerd - Prevent sleep while display is on"\n'
        )
        with patch("iterm_agents.detector.subprocess.run") as mock_run:
            mock_run.return_value.returncode = 0
            mock_run.return_value.stdout = pmset_output
            pids = _get_codex_active_pids()
        assert pids == set()

    def test_pmset_failure(self) -> None:
        with patch("iterm_agents.detector.subprocess.run") as mock_run:
            mock_run.return_value.returncode = 1
            mock_run.return_value.stdout = ""
            pids = _get_codex_active_pids()
        assert pids is None

    def test_pmset_timeout_is_unknown(self) -> None:
        with patch("iterm_agents.detector.subprocess.run", side_effect=TimeoutError):
            assert _get_codex_active_pids() is None


class TestDetectAgents:
    def test_unrelated_codex_does_not_trigger_power_read(self) -> None:
        table = _make_table([(10, 1, "zsh"), (20, 1, "codex")])
        with (
            patch("iterm_agents.detector._build_process_table", return_value=table),
            patch("iterm_agents.detector._get_codex_active_pids") as power,
        ):
            assert detect_agents({10}) == []
            power.assert_not_called()

    def test_native_assertions_are_shared_without_spawning_pmset(self) -> None:
        table = _make_table([(10, 1, "zsh"), (20, 10, "codex"), (21, 10, "codex")])
        with (
            patch("iterm_agents.detector._build_process_table", return_value=table),
            patch("iterm_agents.detector.assertion_pids", return_value={21}) as power,
            patch("iterm_agents.detector.subprocess.run") as run,
        ):
            assert [a.state.value for a in detect_agents({10})] == ["idle", "running"]
            power.assert_called_once_with("Codex is running an active turn")
            run.assert_not_called()

    def test_failed_assertions_are_unknown_unless_sandbox_is_busy(self) -> None:
        table = _make_table([(10, 1, "zsh"), (20, 10, "codex"), (40, 10, "codex")])
        with (
            patch("iterm_agents.detector._build_process_table", return_value=table),
            patch("iterm_agents.detector._get_codex_active_pids", return_value=None) as read,
        ):
            assert [agent.state.value for agent in detect_agents({10})] == ["unknown"] * 2
            read.assert_called_once()
            table[30] = ProcessInfo(pid=30, ppid=20, command="sandbox-exec")
            assert detect_agents({10})[0].state is AgentState.RUNNING

    def test_child_index_is_shared_and_rebuilt_for_each_snapshot(self) -> None:
        table = _make_table(
            [
                (10, 1, "zsh"),
                (20, 10, "claude"),
                (30, 20, "caffeinate"),
                (40, 1, "zsh"),
                (50, 40, "codex"),
                (60, 50, "sandbox-exec"),
                (70, 1, "zsh"),
                (80, 70, "kimi"),
                (90, 80, "caffeinate"),
            ]
        )
        with (
            patch("iterm_agents.detector._build_process_table", return_value=table),
            patch("iterm_agents.detector._get_codex_active_pids", return_value=set()),
            patch("iterm_agents.detector._build_children", wraps=_build_children) as build,
        ):
            assert [a.state for a in detect_agents()] == [AgentState.RUNNING] * 3
            assert build.call_count == 1
            for pid in (30, 60, 90):
                del table[pid]
            assert [a.state for a in detect_agents()] == [AgentState.IDLE] * 3
            assert build.call_count == 2

    @patch("iterm_agents.detector._get_codex_active_pids", return_value=set())
    @patch("iterm_agents.detector._build_process_table")
    def test_finds_claude_and_codex(self, mock_table: object, mock_pids: object) -> None:
        mock_table.return_value = _make_table(  # type: ignore[union-attr]
            [
                (1, 0, "init"),
                (10, 1, "bash"),
                (20, 10, "claude"),
                (30, 20, "caffeinate"),
                (40, 1, "zsh"),
                (50, 40, "codex"),
                (60, 50, "sandbox-exec"),
            ]
        )
        agents = detect_agents()
        assert len(agents) == 2
        claude_agents = [a for a in agents if a.agent_type == AgentType.CLAUDE]
        codex_agents = [a for a in agents if a.agent_type == AgentType.CODEX]
        assert len(claude_agents) == 1
        assert claude_agents[0].state == AgentState.RUNNING
        assert len(codex_agents) == 1
        assert codex_agents[0].state == AgentState.RUNNING

    @patch("iterm_agents.detector._get_codex_active_pids", return_value=set())
    @patch("iterm_agents.detector._build_process_table")
    def test_filters_by_session_pids(self, mock_table: object, mock_pids: object) -> None:
        mock_table.return_value = _make_table(  # type: ignore[union-attr]
            [
                (1, 0, "init"),
                (10, 1, "bash"),
                (20, 10, "claude"),
                (40, 1, "zsh"),
                (50, 40, "codex"),
            ]
        )
        # Only session with pid=10, so codex (under pid=40) should be excluded
        agents = detect_agents(session_pids={10})
        assert len(agents) == 1
        assert agents[0].agent_type == AgentType.CLAUDE
        assert agents[0].session_pid == 10

    @patch("iterm_agents.detector._get_codex_active_pids", return_value=set())
    @patch("iterm_agents.detector._build_process_table")
    def test_no_agents(self, mock_table: object, mock_pids: object) -> None:
        mock_table.return_value = _make_table(  # type: ignore[union-attr]
            [
                (1, 0, "init"),
                (10, 1, "bash"),
                (20, 10, "vim"),
            ]
        )
        agents = detect_agents()
        assert agents == []

    @patch("iterm_agents.detector._get_codex_active_pids", return_value={50})
    @patch("iterm_agents.detector._build_process_table")
    def test_codex_running_via_iokit_assertion(self, mock_table: object, mock_pids: object) -> None:
        """Codex with IOKit assertion should be running even without sandbox children."""
        mock_table.return_value = _make_table(  # type: ignore[union-attr]
            [
                (1, 0, "init"),
                (10, 1, "bash"),
                (50, 10, "codex"),
                (60, 50, "npm exec freee-mcp"),
            ]
        )
        agents = detect_agents()
        assert len(agents) == 1
        assert agents[0].agent_type == AgentType.CODEX
        assert agents[0].state == AgentState.RUNNING

    @patch("iterm_agents.detector._get_codex_active_pids", return_value={50})
    @patch("iterm_agents.detector._build_process_table")
    def test_only_active_codex_is_running(self, mock_table: object, mock_pids: object) -> None:
        """Only the codex PID in the assertion set should be running."""
        mock_table.return_value = _make_table(  # type: ignore[union-attr]
            [
                (1, 0, "init"),
                (10, 1, "bash"),
                (50, 10, "codex"),  # active (in assertion set)
                (70, 1, "zsh"),
                (80, 70, "codex"),  # idle (not in assertion set)
            ]
        )
        agents = detect_agents()
        assert len(agents) == 2
        active = next(a for a in agents if a.pid == 50)
        idle = next(a for a in agents if a.pid == 80)
        assert active.state == AgentState.RUNNING
        assert idle.state == AgentState.IDLE

    @patch("iterm_agents.detector._get_codex_active_pids", return_value=set())
    @patch("iterm_agents.detector._build_process_table")
    def test_recognizes_cursor_devin_and_kimi(self, mock_table: object, mock_pids: object) -> None:
        cursor = (
            "/Users/kaiqu/.local/share/cursor-agent/versions/2026.10.01/node "
            "--use-system-ca "
            "/Users/kaiqu/.local/share/cursor-agent/versions/2026.10.01/index.js"
        )
        mock_table.return_value = _make_table(  # type: ignore[union-attr]
            [
                (1, 0, "init"),
                (10, 1, "zsh"),
                (20, 10, cursor),
                (21, 20, "/usr/bin/sandbox-exec"),
                (30, 1, "zsh"),
                (40, 30, "/opt/homebrew/bin/devin"),
                (50, 1, "zsh"),
                (60, 50, "/Users/kaiqu/.kimi-code/bin/kimi"),
                (70, 1, "/Applications/Cursor.app/Contents/MacOS/Cursor"),
                (80, 1, "/Applications/Kimi.app/Contents/MacOS/Kimi"),
                (90, 1, "/Applications/KimiCU.app/Contents/MacOS/kimi-cu"),
            ]
        )
        agents = detect_agents()
        found = {agent.agent_type: agent for agent in agents}
        assert set(found) == {AgentType.CURSOR, AgentType.DEVIN, AgentType.KIMI}
        assert found[AgentType.CURSOR].state == AgentState.RUNNING
        assert found[AgentType.CURSOR].pid == 20
        assert found[AgentType.DEVIN].state == AgentState.IDLE
        assert found[AgentType.KIMI].state == AgentState.IDLE

    @patch("iterm_agents.detector._get_codex_active_pids", return_value=set())
    @patch("iterm_agents.detector._build_process_table")
    def test_kimi_code_process_name(self, mock_table: object, mock_pids: object) -> None:
        mock_table.return_value = _make_table(  # type: ignore[union-attr]
            [
                (1, 0, "init"),
                (10, 1, "-zsh"),
                (20, 10, "kimi-code"),
                (30, 20, "/Applications/KimiCU.app/Contents/MacOS/kimi-cu mcp -s user"),
            ]
        )
        agents = detect_agents()
        assert len(agents) == 1
        assert agents[0].pid == 20
        assert agents[0].agent_type == AgentType.KIMI
        assert agents[0].session_pid is None

    @patch("iterm_agents.detector._get_codex_active_pids", return_value=set())
    @patch("iterm_agents.detector._build_process_table")
    def test_cursor_wrapper_argv_counts_once(self, mock_table: object, mock_pids: object) -> None:
        parent = (
            "/Users/kaiqu/.local/bin/agent --use-system-ca "
            "/Users/kaiqu/.local/share/cursor-agent/versions/2026.10.01/index.js"
        )
        child = (
            "/Users/kaiqu/.local/share/cursor-agent/versions/2026.10.01/node "
            "/Users/kaiqu/.local/share/cursor-agent/versions/2026.10.01/index.js"
        )
        mock_table.return_value = _make_table(  # type: ignore[union-attr]
            [
                (10, 1, "zsh"),
                (20, 10, parent),
                (21, 20, child),
            ]
        )
        agents = detect_agents()
        assert len(agents) == 1
        assert agents[0].pid == 20
        assert agents[0].agent_type == AgentType.CURSOR

    def test_caffeinate_with_arguments_is_running(self) -> None:
        table = _make_table(
            [
                (20, 10, "/usr/local/bin/claude"),
                (30, 20, "/usr/bin/caffeinate -dims"),
            ]
        )
        assert _detect_claude_state(_build_children(table), 20) == AgentState.RUNNING

    @pytest.mark.parametrize("busy", [False, True])
    @pytest.mark.parametrize(
        "command",
        [
            "/Users/test/.local/share/claude/versions/2.1.302",
            "node /opt/node_modules/@anthropic-ai/claude-code/cli.js",
        ],
    )
    def test_claude_launch_is_associated_with_session(self, busy: bool, command: str) -> None:
        table = _make_table(
            [(10, 1, "zsh"), (20, 10, command), (21, 20, command), (40, 1, command)]
        )
        if busy:
            table[30] = ProcessInfo(30, 20, "caffeinate -dims")
        with patch("iterm_agents.detector._build_process_table", return_value=table):
            [agent] = detect_agents({10})
        assert agent.agent_type is AgentType.CLAUDE
        assert agent.pid == 20
        assert agent.session_pid == 10
        assert agent.state is (AgentState.RUNNING if busy else AgentState.IDLE)

    @pytest.mark.parametrize("busy", [False, True])
    @pytest.mark.parametrize(
        ("command", "agent_type"),
        [
            ("qodercn", AgentType.QODERCN),
            ("qoderclicn", AgentType.QODERCN),
            ("/Users/test/.local/bin/qoderclicn --resume", AgentType.QODERCN),
            ("/Users/test/.qoder-cn/bin/qoderclicn/qoderclicn-1.1.106", AgentType.QODERCN),
            ("agy", AgentType.AGY),
            ("/Users/test/.local/bin/agy --continue", AgentType.AGY),
            ("/opt/homebrew/Caskroom/antigravity-cli/1.5.29,123/antigravity", AgentType.AGY),
        ],
    )
    def test_busy_child_agent_is_associated_with_session(
        self, busy: bool, command: str, agent_type: AgentType
    ) -> None:
        table = _make_table(
            [(10, 1, "zsh"), (20, 10, command), (21, 20, command), (40, 1, command)]
        )
        if busy:
            table[30] = ProcessInfo(30, 20, "caffeinate -dims")
        with patch("iterm_agents.detector._build_process_table", return_value=table):
            [agent] = detect_agents({10})
        assert agent.agent_type is agent_type
        assert agent.pid == 20
        assert agent.session_pid == 10
        assert agent.state is (AgentState.RUNNING if busy else AgentState.IDLE)

    @pytest.mark.parametrize(
        "command",
        [
            "echo qodercn",
            "qoderclicn-helper",
            "echo /Users/test/.qoder-cn/bin/qoderclicn/qoderclicn-1.1.106",
            "/Applications/Qoder CN.app/Contents/MacOS/Electron",
            "node /Applications/Qoder CN.app/Contents/Resources/app/bin/qodercn",
        ],
    )
    def test_qodercn_mentions_and_ide_are_not_agents(self, command: str) -> None:
        assert not _is_agent_process(command)
