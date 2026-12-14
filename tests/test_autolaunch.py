from __future__ import annotations

from pathlib import Path
from unittest.mock import ANY, Mock, call

import pytest

from iterm_agents.autolaunch import (
    autolaunch_script_path,
    build_autolaunch_script,
    install_autolaunch,
)


class TestAutoLaunchScriptPath:
    def test_uses_expected_filename(self, tmp_path: Path) -> None:
        assert autolaunch_script_path(tmp_path) == tmp_path / "iterm-agents.py"


class TestInstallAutoLaunch:
    def test_creates_wrapper_script(self, tmp_path: Path) -> None:
        script_path = tmp_path / "AutoLaunch" / "iterm-agents.py"

        result = install_autolaunch(script_path=script_path, launch_mode="binary")
        expected_script, _ = build_autolaunch_script(launch_mode="binary")

        assert result == type(result)(path=script_path, changed=True, mode="binary")
        assert script_path.read_text() == expected_script
        assert script_path.stat().st_mode & 0o777 == 0o755

    def test_is_idempotent_for_managed_script(self, tmp_path: Path) -> None:
        script_path = tmp_path / "AutoLaunch" / "iterm-agents.py"
        script_path.parent.mkdir(parents=True)
        expected_script, _ = build_autolaunch_script(launch_mode="binary")
        script_path.write_text(expected_script)

        result = install_autolaunch(script_path=script_path, launch_mode="binary")

        assert result.changed is False
        assert script_path.read_text() == expected_script

    def test_refuses_to_overwrite_unknown_script_without_force(self, tmp_path: Path) -> None:
        script_path = tmp_path / "AutoLaunch" / "iterm-agents.py"
        script_path.parent.mkdir(parents=True)
        script_path.write_text("#!/usr/bin/env python3\nprint('custom')\n")

        with pytest.raises(FileExistsError, match="Re-run with --force"):
            install_autolaunch(script_path=script_path, launch_mode="binary")

    def test_overwrites_unknown_script_with_force(self, tmp_path: Path) -> None:
        script_path = tmp_path / "AutoLaunch" / "iterm-agents.py"
        script_path.parent.mkdir(parents=True)
        script_path.write_text("#!/usr/bin/env python3\nprint('custom')\n")

        result = install_autolaunch(force=True, script_path=script_path, launch_mode="binary")
        expected_script, _ = build_autolaunch_script(launch_mode="binary")

        assert result.changed is True
        assert script_path.read_text() == expected_script


class TestBuildAutoLaunchScript:
    def test_pip_venv_wrapper_launches_without_path(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        scripts_dir = tmp_path / "project with 'quotes'" / ".venv" / "bin"
        scripts_dir.mkdir(parents=True)
        binary = scripts_dir / "iterm-agents"
        binary.write_text("#!/bin/sh\n")
        monkeypatch.setattr("iterm_agents.autolaunch._detect_project_root", lambda: None)
        monkeypatch.setattr("sysconfig.get_path", lambda name: str(scripts_dir))
        which = Mock(return_value=None)
        run = Mock(return_value=Mock(returncode=0))
        monkeypatch.setattr("shutil.which", which)
        monkeypatch.setattr("subprocess.run", run)

        script, mode = build_autolaunch_script()
        exec(compile(script, "iterm-agents.py", "exec"), {})

        assert mode == "binary"
        run.assert_called_once_with([str(binary)], env=ANY)
        which.assert_not_called()

    def test_binary_wrapper_falls_back_to_path(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("sysconfig.get_path", lambda name: str(tmp_path / "missing"))
        monkeypatch.setattr("shutil.which", lambda name: "/usr/local/bin/iterm-agents")
        run = Mock(return_value=Mock(returncode=0))
        monkeypatch.setattr("subprocess.run", run)

        script, _ = build_autolaunch_script(launch_mode="binary")
        exec(compile(script, "iterm-agents.py", "exec"), {})

        run.assert_called_once_with(["/usr/local/bin/iterm-agents"], env=ANY)

    def test_builds_project_wrapper(self, tmp_path: Path) -> None:
        script, mode = build_autolaunch_script(
            launch_mode="project",
            project_root=tmp_path,
        )

        assert mode == "project"
        assert str(tmp_path) in script
        assert ".venv/bin/iterm-agents" in script


@pytest.mark.parametrize(
    "exit_code, iterm_running, retries",
    [
        (0, True, 0),
        (-15, True, 0),
        (1, False, 0),
        (1, True, 3),
        (-9, True, 3),
    ],
)
def test_wrapper_restarts_only_unexpected_exits(
    tmp_path, monkeypatch, exit_code, iterm_running, retries
):
    binary = tmp_path / ".venv/bin/iterm-agents"
    binary.parent.mkdir(parents=True)
    binary.touch()
    script, _ = build_autolaunch_script(launch_mode="project", project_root=tmp_path)
    sleep = Mock()
    monkeypatch.setattr("time.sleep", sleep)
    monkeypatch.delenv("ITERM_AGENTS_RECOVERY", raising=False)
    starts = []

    def run(command, **kwargs):
        if command[0] == "/usr/bin/pgrep":
            return Mock(returncode=int(not iterm_running))
        assert command == [str(binary)] and kwargs["cwd"] == tmp_path
        starts.append(kwargs["env"].get("ITERM_AGENTS_RECOVERY"))
        return Mock(returncode=exit_code)

    monkeypatch.setattr("subprocess.run", run)
    exec(compile(script, "iterm-agents.py", "exec"), {})
    assert starts == [None] + ["1"] * retries
    if retries:
        assert sleep.call_args_list == [call(1), call(3), call(10)]


def test_upgrade_only_matching_legacy_wrapper(tmp_path):
    path = tmp_path / "iterm-agents.py"
    script, _ = build_autolaunch_script(launch_mode="binary")
    legacy = script.split("import signal")[0].removesuffix("import os\n")
    path.write_text(legacy + "subprocess.Popen([_resolve_binary()])\n")
    assert install_autolaunch(script_path=path, launch_mode="binary").changed
    assert path.read_text() == script
