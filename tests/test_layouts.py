"""Regression checks for conversation hints and layout group persistence."""

import shlex
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import iterm2
import pytest

from iterm_agents import layouts
from iterm_agents.server import AgentMonitorServer


@pytest.mark.parametrize(
    ("hint", "agent", "command"),
    [
        (
            "devin -r principled-raft resumes this session · devin -r lists recent sessions",
            "",
            "devin -r principled-raft",
        ),
        (
            "To continue this session, run codex resume 01a24715-5cee-7443-82f0-3907eb919b1c",
            "codex",
            "codex resume 01a24715-5cee-7443-82f0-3907eb919b1c",
        ),
        (
            "│ Session ID: 01a24715-5cee-7443-82f0-3907eb919b1c │",
            "claude",
            "claude --resume 01a24715-5cee-7443-82f0-3907eb919b1c",
        ),
        ("claude --resume 'A session name'", "", "claude --resume 'A session name'"),
        ("devin -r", "", None),
        ("devin -r --help", "", None),
        ("devin -r raft; echo bad", "", None),
        ("codex resume --last", "", None),
        ("codex resume 01a24715-5cee-7443-82f0-3907eb919b1c", "devin", None),
        ("Session ID: 01a24715-5cee-7443-82f0-3907eb919b1c", "", None),
    ],
)
def test_resume_hints(hint: str, agent: str, command: str | None) -> None:
    conversation = layouts.parse_resume_hint(hint, agent)
    assert (layouts.resume_command(conversation) if conversation else None) == command


def test_quoted_name_is_one_argument() -> None:
    name = "session; echo 'example'"
    conversation = layouts.parse_resume_hint(shlex.join(("claude", "--resume", name)))
    assert conversation is not None
    assert shlex.split(layouts.resume_command(conversation)) == ["claude", "--resume", name]


async def test_layout_only_round_trip_preserves_custom_groups(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    storage = tmp_path / "state" / "layout.json"
    monkeypatch.setattr(layouts, "layout_path", lambda: storage)
    sources = [
        SimpleNamespace(
            session_id=f"old-{number}",
            name=f"Pane {number}",
            grid_size=iterm2.Size(80, 24),
            async_get_variable=AsyncMock(return_value=str(tmp_path)),
        )
        for number in range(2)
    ]
    splitter = SimpleNamespace(vertical=True, children=sources, sessions=sources)
    tab = SimpleNamespace(root=splitter, active_session_id="old-1", minimized_sessions=[])
    frame = iterm2.Frame(iterm2.Point(0, 0), iterm2.Size(800, 600))
    window = SimpleNamespace(
        tabs=[tab], current_tab=tab, async_get_frame=AsyncMock(return_value=frame)
    )
    app = SimpleNamespace(get_window_by_id=lambda _: window)
    monkeypatch.setattr(iterm2.app, "async_get_app", AsyncMock(return_value=app))
    repo = str(tmp_path)
    server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
    server._scan_cache = (
        0,
        [
            {"id": "old-0", "root_repo": repo},
            {"id": "old-1", "root_repo": repo},
            {"id": "other-window", "root_repo": repo},
        ],
    )
    server._groups = {
        "group": {"id": "group", "root_repo": repo, "name": "Review", "color": "#569cd6"},
    }
    server._session_group_ids = {
        "old-0": "group",
        "old-1": "group",
        "other-window": "group",
    }
    server._item_order[(repo, "group")] = ["session:old-1", "session:old-0", "session:other-window"]
    server._layout_hint = AsyncMock()
    assert await server._edit_layout("save", {"window": "w1"}) == {
        "tabs": 1, "groups": 1, "conversations": 0,
    }
    server._layout_hint.assert_not_awaited()
    assert storage.stat().st_mode & 0o777 == 0o600

    snapshot = layouts.load_layout()
    assert snapshot is not None
    assert snapshot["groups"] == [
        {"root_repo": repo, "name": "Review", "color": "#569cd6", "members": ["old-1", "old-0"]},
    ]
    assert snapshot["tabs"][0]["active"] == "old-1"
    assert all(pane["conversation"] is None for pane in layouts.panes(snapshot["tabs"][0]["root"]))

    restarted = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
    restored = {
        "old-0": SimpleNamespace(session_id="new-0"),
        "old-1": SimpleNamespace(session_id="new-1"),
    }
    restarted._restore_layout_groups(snapshot["groups"], restored)
    (group,) = restarted._groups.values()
    assert restarted._session_group_ids == {"new-0": group["id"], "new-1": group["id"]}
    assert restarted._item_order[(repo, group["id"])] == ["session:new-1", "session:new-0"]


async def test_layout_dialog_uses_owning_window(monkeypatch: pytest.MonkeyPatch) -> None:
    frame = iterm2.Frame(iterm2.Point(140, 60), iterm2.Size(800, 600))
    window = SimpleNamespace(async_get_frame=AsyncMock(return_value=frame))
    lookup = {"+source window": window}.get
    app = SimpleNamespace(get_window_by_id=lookup)
    monkeypatch.setattr(iterm2.app, "async_get_app", AsyncMock(return_value=app))
    popup = AsyncMock(return_value="Layout saved.")
    monkeypatch.setattr("iterm_agents.server.show_layout_dialog", popup)
    server = AgentMonitorServer(connection=None, port=9000)  # type: ignore[arg-type]

    response = await server._open_layout_dialog({"window": "+source window", "mode": "save"})

    assert response.text == '{"message": "Layout saved."}'
    popup.assert_awaited_once_with(
        "http://127.0.0.1:9000/layout?window=%2Bsource+window&mode=save", frame
    )
    assert not server._layout_dialog_windows
