"""Regression checks for conversation hints and layout group persistence."""

import json
import shlex
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, call

import iterm2
import pytest
from aiohttp import web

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
            {"id": "old-1", "root_repo": repo, "agent_type": "agy"},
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

    [snapshot] = layouts.load_history()
    await server._edit_layout("save", {"window": "w1", "name": "  Backend  "})
    latest, previous = (await server._edit_layout("load", {}))["history"]
    assert latest["name"] == "Backend"
    assert latest["panes"][1]["agent"] == "agy"
    assert previous["id"] == snapshot["id"] != latest["id"]
    assert previous["groups"] == snapshot["groups"]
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


async def test_restore_adds_all_saved_tabs_to_the_panel_window(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    first, second, shell = [
        {"id": name, "title": name, "path": str(tmp_path), "size": [80, 24], "conversation": convo}
        for name, convo in (
            ("first", {"agent": "devin", "reference": "first"}),
            ("second", {"agent": "claude", "reference": "second"}),
            ("shell", None),
        )
    ]
    snapshot = {
        "id": "saved", "size": [800, 600], "active_tab": 0,
        "groups": [{
            "name": "Review", "color": "#79b8f3", "root_repo": str(tmp_path),
            "members": ["second", "first"],
        }],
        "tabs": [
            {"root": {"vertical": True, "children": [first, second]}, "active": "second"},
            {"root": shell, "active": "shell"},
        ],
    }
    monkeypatch.setattr("iterm_agents.server.load_history", lambda: [snapshot])
    restored_first = SimpleNamespace(session_id="new-first", async_activate=AsyncMock())
    restored_second = SimpleNamespace(session_id="new-second", async_activate=AsyncMock())
    restored_shell = SimpleNamespace(async_activate=AsyncMock())
    restored_first.async_split_pane = AsyncMock(return_value=restored_second)
    split_tab = SimpleNamespace(sessions=[restored_first], async_update_layout=AsyncMock())
    shell_tab = SimpleNamespace(sessions=[restored_shell])
    create_tab = AsyncMock(side_effect=[split_tab, shell_tab])
    window = SimpleNamespace(
        tabs=[object()], async_create_tab=create_tab,
    )
    other_window = SimpleNamespace(async_create_tab=AsyncMock())
    app = SimpleNamespace(current_window=other_window, get_window_by_id={"owner": window}.get)
    monkeypatch.setattr(iterm2.app, "async_get_app", AsyncMock(return_value=app))
    create_window = AsyncMock()
    monkeypatch.setattr(iterm2.Window, "async_create", create_window)
    resume = AsyncMock(return_value="")
    monkeypatch.setattr("iterm_agents.server.resume_in_pane", resume)
    server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
    sidebar = tmp_path / "sidebar.json"
    server._load_sidebar(sidebar)
    monkeypatch.setattr(server, "_index_layout", lambda _app: None)
    monkeypatch.setattr(server, "_refresh_sessions", AsyncMock())

    result = await server._edit_layout("restore", {
        "window": "owner", "layout": "saved", "selected": ["first", "second"],
    })

    assert result == {"warnings": []}
    assert [created.kwargs["index"] for created in create_tab.await_args_list] == [1, 2]
    create_window.assert_not_awaited()
    other_window.async_create_tab.assert_not_awaited()
    restored_first.async_split_pane.assert_awaited_once()
    split_tab.async_update_layout.assert_awaited_once()
    assert restored_second.async_activate.await_args == call()
    assert resume.await_args_list == [
        call(None, restored_first, first), call(None, restored_second, second),
    ]
    restarted = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
    restarted._load_sidebar(sidebar)
    (group,) = restarted._groups.values()
    assert group["name"] == "Review"
    assert restarted._item_order[(str(tmp_path), group["id"])] == [
        "session:new-second", "session:new-first",
    ]

    create_tab.reset_mock(side_effect=True)
    create_tab.return_value = SimpleNamespace(sessions=[restored_second])
    resume.reset_mock()
    restored_second.async_activate.reset_mock()
    request = {"window": "owner", "layout": "saved", "selected": ["second"]}
    for ids in ([], ["second", "second"], ["unknown"], ["first"], [None]):
        with pytest.raises(layouts.LayoutError):
            await server._edit_layout("restore", {**request, "panes": ids})
    with pytest.raises(web.HTTPConflict):
        await server._edit_layout("restore", {**request, "layout": "expired"})
    create_tab.assert_not_awaited()
    resume.assert_not_awaited()

    # Restoring one pane from a previous save skips the other tab and its split.
    monkeypatch.setattr("iterm_agents.server.load_history", lambda: [{"id": "new"}, snapshot])
    server._groups.clear()
    server._session_group_ids.clear()
    await server._edit_layout("restore", {**request, "panes": ["second"]})
    assert set(server._session_group_ids) == {"new-second"}
    create_tab.assert_awaited_once()
    restored_second.async_activate.assert_awaited()
    resume.assert_awaited_once_with(None, restored_second, second)


def test_history_import_and_retention(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    storage = tmp_path / "layout.json"
    monkeypatch.setattr(layouts, "layout_path", lambda: storage)
    assert layouts.load_history() == []
    legacy = {"id": "old", "groups": [], "tabs": [], "active_tab": 0, "size": [800, 600]}
    layouts.write_json(storage, legacy)
    [first] = layouts.load_history()
    assert first == {**legacy, "name": "", "saved_at": storage.stat().st_mtime}
    for i in range(30):
        layouts.save_layout({**first, "id": str(i)})
    assert [item["id"] for item in layouts.load_history()] == [str(i) for i in reversed(range(30))]
    stored = json.loads(storage.read_text())
    assert stored["id"] == "29"
    assert all("history" not in item for item in stored["history"])
    storage.write_text("{")
    with pytest.raises(layouts.LayoutError):
        layouts.save_layout(first)
    assert storage.read_text() == "{"


def test_partial_selection_preserves_proportions_focus_and_group_order() -> None:
    def pane(name, width, height=40):
        return {"id": name, "size": [width, height]}

    column = {"vertical": False, "children": [pane("a", 40, 10), pane("b", 40, 30)]}
    root = {"vertical": True, "children": [column, pane("c", 60), pane("d", 80)]}
    layout = {
        "tabs": [
            {"root": pane("e", 180), "active": "e"},
            {"root": pane("f", 180), "active": "f"},
            {"root": root, "active": "c"},
        ],
        "active_tab": 2,
        "groups": [{"members": ["d", "a", "c", "f"]}, {"members": ["b", "e"]}],
    }
    result = layouts.select_panes(layout, {"a", "d", "f"})
    assert result["active_tab"] == 1
    assert result["tabs"] == [
        layout["tabs"][1],
        {"root": {"vertical": True, "children": [pane("a", 60), pane("d", 120)]}, "active": "a"},
    ]
    assert result["groups"] == [{"members": ["d", "a", "f"]}]
    assert column["children"][0]["size"] == [40, 10]
    assert layouts.select_panes(layout, {"f"})["active_tab"] == 0
