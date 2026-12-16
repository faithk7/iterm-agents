"""Regression checks for conversation hints and layout group persistence."""

import asyncio
import json
import shlex
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import ANY, AsyncMock, Mock, call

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
        ("agy --conversation=abc-123", "", "agy --conversation abc-123"),
        ("agy -r abc-123", "agy", "agy --conversation abc-123"),
        ("agy --resume=abc-123", "agy", "agy --conversation abc-123"),
        ("agy --conversation=--help", "agy", None),
        ("agy --resume bad; echo", "agy", None),
        ("agy --continue", "", None),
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

    server._window_ids = {"owner"}
    ready = asyncio.Event()
    async def wait_ready(session, conversation, queue):
        await ready.wait()
    server._wait_ready = wait_ready
    result = await server._edit_layout("restore", {
        "window": "owner", "layout": "saved", "selected": ["second", "first"], "panes": ["second", "first", "shell"],
    })

    assert result == {"warnings": []}
    assert [created.kwargs["index"] for created in create_tab.await_args_list] == [1, 2]
    create_window.assert_not_awaited()
    other_window.async_create_tab.assert_not_awaited()
    restored_first.async_split_pane.assert_awaited_once()
    split_tab.async_update_layout.assert_awaited_once()
    assert restored_second.async_activate.await_args == call()
    await asyncio.sleep(0.01)
    assert resume.await_args_list == [call(None, restored_first, first, ANY)]
    ready.set()
    await asyncio.wait_for(asyncio.gather(*server._detached_tasks), 2)
    assert resume.await_args_list == [
        call(None, restored_first, first, ANY), call(None, restored_second, second, ANY),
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
    await asyncio.wait_for(asyncio.gather(*server._detached_tasks), 2)
    resume.assert_awaited_once_with(None, restored_second, second, ANY)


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


REFERENCE = "123e4567-e89b-12d3-a456-426614174000"


@pytest.mark.parametrize(
    ("agent", "output"),
    [
        ("codex", f"To continue this session, run codex resume {REFERENCE}"),
        ("codex", f"Session ID: {REFERENCE}"),
        ("codex", f"Disconnected. No turn is running.\nTo reconnect, run:\ncodex resume {REFERENCE}"),
        ("codex", f"To continue this session, run:\n  codex resume {REFERENCE}\n"
                  "Or run codex resume --all and select my-thread."),
        ("codex", f"To reconnect, run:\ncodex resume {REFERENCE}\n"
                  "Token usage: total=65,131 input=63,421 (+2,012 cached) output=1,710 (reasoning 568)"),
        ("agy", f"Resume with -c (or command below):\nagy --conversation={REFERENCE}"),
    ],
)
def test_exit_requires_final_matching_instruction(agent, output):
    assert layouts.exit_hint(output, agent) == {"agent": agent, "reference": REFERENCE}
    if agent == "agy":
        assert layouts.exit_hint(output + "\nshell status", agent) == layouts.exit_hint(output, agent)
        assert layouts.exit_hint(output + "\nagy -r other", agent) is None
        assert layouts.exit_hint(output + "\n" + output, agent) is None
    assert layouts.exit_hint(output + "\nnewer output\nmore text", agent) is None
    assert layouts.exit_hint(output, "agy" if agent == "codex" else "codex") is None
    assert layouts.exit_hint(output.replace(REFERENCE, "--last"), agent) is None


def _screen(*lines, cursor=None):
    row = next((i for i, line in enumerate(lines) if line.startswith("› ")), 0)
    if cursor is None:
        row = next((i for i, line in enumerate(lines) if line == "› /exit"), row)
        cursor = (7 if lines[row].startswith("› /exit") else 2, row)
    return SimpleNamespace(
        number_of_lines=len(lines),
        line=lambda i: SimpleNamespace(string=lines[i], hard_eol=True),
        windowed_coord_range=SimpleNamespace(coordRange=SimpleNamespace(start=iterm2.Point(0, 31))),
        cursor_coord=iterm2.Point(cursor[0], cursor[1] + 31),
    )


@pytest.mark.parametrize(("before", "heading", "prefix", "valid"), [
    ("", "To continue this session, run:", "  codex resume ", True),
    ("", "", "Session ID: ", True),
    (f"Session ID: {REFERENCE}", "", "Session ID: ", False),
    ("", "Session ID: 00000000-0000-0000-0000-000000000001", "Session ID: ", False),
])
async def test_capture_reads_only_finished_command_excluding_shell_prompt(
    monkeypatch, before, heading, prefix, valid,
):
    from contextlib import nullcontext

    monkeypatch.setattr(layouts, "Transaction", lambda _: nullcontext())
    monkeypatch.setattr(layouts, "foreground_agent", lambda *_: 123)
    monkeypatch.setattr(layouts.os, "getpgid", Mock(side_effect=ProcessLookupError))
    running = SimpleNamespace(state=layouts.PromptState.RUNNING, unique_id="running", command="codex")
    fresh = SimpleNamespace(unique_id="new", prompt_range=iterm2.CoordRange(
        iterm2.Point(0, 9), iterm2.Point(6, 9),
    ))
    monkeypatch.setattr(layouts, "async_get_last_prompt", AsyncMock(side_effect=[running, fresh]))
    previous = SimpleNamespace(state=layouts.PromptState.FINISHED, output_range=iterm2.CoordRange(
        iterm2.Point(0, 6), iterm2.Point(6, 9),
    ))
    by_id = AsyncMock(return_value=previous)
    monkeypatch.setattr(layouts, "async_get_prompt_by_id", by_id)
    lines = ["› Ask Codex to do anything", "GPT-6", "? for shortcuts"]
    screen = _screen(before, *lines)
    staged = ["› /exit  exit Codex", "", "› /exit", "", "GPT-6 · project"]
    edited = _screen(*staged)
    session = SimpleNamespace(
        session_id="s", async_get_screen_contents=AsyncMock(side_effect=[screen, edited]),
        async_send_text=AsyncMock(), async_get_contents=AsyncMock(return_value=[
            SimpleNamespace(string=heading, hard_eol=True),
            SimpleNamespace(string=prefix + REFERENCE[:20], hard_eol=False),
            SimpleNamespace(string=REFERENCE[20:], hard_eol=True),
        ]),
    )
    capture = layouts.capture_exit(None, session, "codex", lambda: True, 91, None)
    if valid:
        assert await capture == {"agent": "codex", "reference": REFERENCE}
    else:
        with pytest.raises(layouts.LayoutError, match="Resume ID unavailable"):
            await capture
    assert session.async_send_text.await_args_list == [
        call("/exit", suppress_broadcast=True), call("\r", suppress_broadcast=True),
    ]
    by_id.assert_awaited_once_with(None, "s", "running")
    session.async_get_contents.assert_awaited_once_with(6, 3)
    session.async_get_screen_contents = AsyncMock(return_value=_screen("› unsent input", "? for shortcuts"))
    monkeypatch.setattr(layouts, "async_get_last_prompt", AsyncMock(return_value=running))
    with pytest.raises(layouts.LayoutError):
        await layouts.capture_exit(None, session, "codex", lambda: True, 91, None)
    assert session.async_send_text.await_count == 2


async def test_resume_rechecks_prompt_before_sending(monkeypatch, tmp_path):
    from contextlib import nullcontext

    monkeypatch.setattr(layouts, "Transaction", lambda _: nullcontext())
    session = SimpleNamespace(session_id="s", async_send_text=AsyncMock())
    pane = {"conversation": {"agent": "agy", "reference": REFERENCE}, "path": str(tmp_path)}
    clean = dict(unique_id="prompt", state=layouts.PromptState.EDITING,
                 command="", working_directory=str(tmp_path))
    for override in ({"command": "pending"}, {"state": layouts.PromptState.UNKNOWN},
                     {"unique_id": "other"}, {"working_directory": "/"}):
        monkeypatch.setattr(layouts, "async_get_last_prompt", AsyncMock(side_effect=[
            SimpleNamespace(**clean), SimpleNamespace(**{**clean, **override}),
        ]))
        assert await layouts.resume_in_pane(None, session, pane, lambda: True)
    monkeypatch.setattr(layouts, "async_get_last_prompt", AsyncMock(return_value=SimpleNamespace(**clean)))
    assert await layouts.resume_in_pane(None, session, pane, lambda: False)
    session.async_send_text.assert_not_awaited()
    assert not await layouts.resume_in_pane(None, session, pane, lambda: True)
    session.async_send_text.assert_awaited_once_with(f"agy --conversation {REFERENCE}\n", suppress_broadcast=True)


async def test_resume_timeout_pauses_and_stop_never_launches_next_or_retries(monkeypatch):
    from iterm_agents.server import ResumeQueue

    server = AgentMonitorServer(connection=None)
    queue = server._resume_queue = ResumeQueue("w", 2)
    queue.gate.set()
    server._window_ids = {"w"}
    resume = AsyncMock(return_value="")
    monkeypatch.setattr("iterm_agents.server.resume_in_pane", resume)
    server._wait_ready = AsyncMock(side_effect=asyncio.TimeoutError)
    paused = asyncio.Event()
    server._resume_changed = lambda q: paused.set() if q.issue else None
    steps = [(SimpleNamespace(session_id="s"), {"conversation": {"agent": "codex"}})] * 2
    task = asyncio.create_task(server._run_resumes(queue, steps))
    await asyncio.wait_for(paused.wait(), 1)
    assert not queue.gate.is_set()
    assert queue.issue and queue.index == 1 and not task.done()
    data = {"action": "stop", "window": "other", "queue": queue.id}
    request = SimpleNamespace(headers={"Origin": server.url.rstrip("/")},
                              content_type="application/json", json=AsyncMock(return_value=data))
    with pytest.raises(web.HTTPConflict):
        await server._handle_layout(request)
    data["window"] = "w"
    await server._handle_layout(request)
    await asyncio.wait_for(task, 1)
    assert server._resume_queue is None
    assert resume.await_count == 1


async def test_ready_requires_fresh_target_and_exact_command(monkeypatch):
    import time
    from iterm_agents.server import ResumeQueue

    server = AgentMonitorServer(connection=None)
    queue = ResumeQueue("w", 1)
    session = SimpleNamespace(session_id="s")
    row = {"id": "s", "agent_type": "codex", "window_id": "w", "agent_pid": 20}
    conversation = {"agent": "codex", "reference": REFERENCE}
    async def scan():
        server._scan_cache = (time.monotonic(), [row])
    server._refresh_sessions = AsyncMock(side_effect=scan)
    server._screen_text = AsyncMock(side_effect=["Loading…", "› Ask Codex to do anything\n? for shortcuts"])
    monkeypatch.setattr("iterm_agents.server.foreground_arguments", lambda *_: None)
    prompts = AsyncMock(side_effect=[
        SimpleNamespace(state=layouts.PromptState.RUNNING, command=f"codex resume {ref}")
        for ref in ["wrong", REFERENCE, REFERENCE]
    ])
    monkeypatch.setattr("iterm_agents.server.async_get_last_prompt", prompts)
    await asyncio.wait_for(server._wait_ready(session, conversation, queue), 3)
    assert prompts.await_count == 3
    assert server._screen_text.await_count == 2


async def test_capture_is_incremental_and_refuses_changed_agent(monkeypatch, tmp_path):
    monkeypatch.setattr(layouts, "layout_path", lambda: tmp_path / "layout.json")
    panes = [
        {"id": agent, "title": agent, "agent": agent, "path": str(tmp_path), "conversation": None}
        for agent in ("codex", "agy")
    ]
    snapshot = {"id": "first", "tabs": [{"root": pane} for pane in panes], "groups": []}
    layouts.save_layout(snapshot)
    layouts.save_layout({**snapshot, "id": "newer"})
    sessions = [SimpleNamespace(session_id=p["id"]) for p in panes]
    window = SimpleNamespace(tabs=[SimpleNamespace(sessions=sessions)])
    app = SimpleNamespace(get_window_by_id=lambda _: window)
    monkeypatch.setattr(iterm2.app, "async_get_app", AsyncMock(return_value=app))
    server = AgentMonitorServer(connection=None)
    server._refresh_sessions = AsyncMock()
    row = {"window_id": "w", "id": "codex", "agent_type": "codex", "agent_pid": 91,
           "agent_state": "idle"}
    server._scan_cache = (1, [row])
    monkeypatch.setattr("iterm_agents.server.codex_session_id", lambda _: None)
    capture = AsyncMock(return_value={"agent": "codex", "reference": REFERENCE})
    monkeypatch.setattr("iterm_agents.server.capture_exit", capture)
    request = {"layout": "first", "window": "w", "pane": "codex", "pid": 90}
    with pytest.raises(layouts.LayoutError):
        await server._edit_layout("capture", request)
    row["agent_state"] = "running"
    request["pid"] = 91
    with pytest.raises(layouts.LayoutError):
        await server._edit_layout("capture", request)
    capture.assert_not_awaited()
    row["agent_state"] = "idle"
    server._screen_text = AsyncMock(return_value="Token usage: total=1\n$ 64;1;2;4;6;17;18;21;22c")
    result = await server._edit_layout("capture", request)
    assert "shell" in result["warning"].lower()
    with pytest.raises(layouts.LayoutError):
        await server._edit_layout("capture", request)
    assert capture.await_count == 1
    with pytest.raises(layouts.LayoutError):
        await server._edit_layout("attach", {**request, "hints": {"agy": "codex resume wrong"}})
    newer, first = layouts.load_history()
    assert newer["id"] == "newer" and first["id"] == "first"
    assert first["tabs"][0]["root"]["conversation"] == capture.return_value
    assert first["tabs"][1]["root"]["conversation"] is None
    await server._edit_layout("attach", {**request, "hints": {"agy": "agy -r other"}})
    assert layouts.load_history()[1]["tabs"][1]["root"]["conversation"]["reference"] == "other"

    async def failed_exit(*args):
        assert layouts.load_history()[0]["tabs"][0]["root"]["conversation"] == capture.return_value
        raise layouts.LayoutError("Agent changed or input is present. Left open.")

    monkeypatch.setattr("iterm_agents.server.codex_session_id", lambda _: REFERENCE)
    monkeypatch.setattr("iterm_agents.server.capture_exit", failed_exit)
    result = await server._edit_layout("capture", {**request, "layout": "newer"})
    assert "Left open" in result["warning"]
    assert layouts.load_history()[0]["tabs"][0]["root"]["conversation"] == capture.return_value


@pytest.mark.parametrize("presaved", [True, False])
@pytest.mark.parametrize("output", [
    ("To continue this session, run:", f"codex resume {REFERENCE}"),
    ("❯ cxx", f"Session ID: {REFERENCE}"),
])
async def test_missing_shell_mark_requires_foreground_agent_and_confirmed_exit(
    monkeypatch, presaved, output,
):
    from contextlib import nullcontext

    monkeypatch.setattr(layouts, "Transaction", lambda _: nullcontext())
    monkeypatch.setattr(layouts, "async_get_last_prompt", AsyncMock(return_value=None))
    monkeypatch.setattr(layouts, "foreground_agent", lambda *_: None)
    exited = Mock(side_effect=ProcessLookupError)
    monkeypatch.setattr(layouts.os, "getpgid", exited)


    expected = {"agent": "codex", "reference": REFERENCE}
    session = SimpleNamespace(
        session_id="s", async_send_text=AsyncMock(),
        async_get_screen_contents=AsyncMock(side_effect=[
            _screen("› Ask Codex to do anything", "? for shortcuts"),
            _screen("› /exit  exit Codex", "", "› /exit", "", "GPT-6 · project"),
            _screen(*output, "$ ", *([""] * 30)),
        ]),
    )
    args = (None, session, "codex", lambda: True, 91, expected if presaved else None)
    with pytest.raises(layouts.LayoutError, match="foreground"):
        await layouts.capture_exit(*args)
    session.async_send_text.assert_not_awaited()
    monkeypatch.setattr(layouts, "foreground_agent", lambda *_: 123)
    assert await layouts.capture_exit(*args) == expected
    assert session.async_send_text.await_args_list == [
        call("/exit", suppress_broadcast=True), call("\r", suppress_broadcast=True),
    ]
    exited.assert_called_once_with(91)
    assert session.async_get_screen_contents.await_count == (2 if presaved else 3)


async def test_resume_with_no_shell_mark_checks_foreground_id_and_composer(monkeypatch):
    import time
    from iterm_agents.server import ResumeQueue

    server = AgentMonitorServer(connection=None)
    queue = ResumeQueue("w", 1)
    row = {"id": "s", "agent_type": "codex", "window_id": "w", "agent_pid": 91}
    async def scan():
        server._scan_cache = (time.monotonic(), [row])
    server._refresh_sessions = scan
    server._screen_text = AsyncMock(return_value=(
        "› Ask Codex to do anything\n──────\nGPT-6.2 · project\n← for agents · ? for shortcuts"
    ))
    monkeypatch.setattr("iterm_agents.server.async_get_last_prompt", AsyncMock(return_value=None))
    args = Mock(side_effect=[["resume", "wrong"], ["resume", REFERENCE]])
    monkeypatch.setattr("iterm_agents.server.foreground_arguments", args)
    await asyncio.wait_for(server._wait_ready(
        SimpleNamespace(session_id="s"), {"agent": "codex", "reference": REFERENCE}, queue,
    ), 2.5)
    assert args.call_args_list == [call(91, "codex"), call(91, "codex")]


@pytest.mark.parametrize("changed", [None, "draft", "process", "pane", "cursor"])
async def test_codex_exit_separates_enter_and_rechecks_input(monkeypatch, changed):
    from contextlib import nullcontext

    monkeypatch.setattr(layouts, "Transaction", lambda _: nullcontext())
    starts = [123, 456 if changed == "process" else 123]
    monkeypatch.setattr(layouts, "foreground_agent", Mock(side_effect=starts))
    monkeypatch.setattr(layouts.os, "getpgid", Mock(side_effect=ProcessLookupError))
    before = _screen("› Ask Codex to do anything", "────", "GPT-6 · project", "? for shortcuts")
    typed = _screen("› /exit  exit Codex", "────", "› /exit draft" if changed == "draft" else "› /exit",
                   "────", "GPT-6 · project", cursor=(2, 0) if changed == "cursor" else None)
    session = SimpleNamespace(
        session_id="s", async_send_text=AsyncMock(),
        async_get_screen_contents=AsyncMock(side_effect=[before, typed]),
    )
    saved = {"agent": "codex", "reference": REFERENCE}
    allowed = Mock(side_effect=[True, changed != "pane"])
    action = layouts.capture_exit(None, session, "codex", allowed, 91, saved)
    if changed:
        with pytest.raises(layouts.LayoutError):
            await action
    else:
        assert await action == saved
    expected = [call("/exit", suppress_broadcast=True)]
    if not changed:
        expected.append(call("\r", suppress_broadcast=True))
    assert session.async_send_text.await_args_list == expected

async def test_delayed_codex_redraw_never_repeats_input(monkeypatch):
    from contextlib import nullcontext

    monkeypatch.setattr(layouts, "Transaction", lambda _: nullcontext())
    monkeypatch.setattr(layouts, "foreground_agent", lambda *_: 123)
    monkeypatch.setattr(layouts.os, "getpgid", Mock(side_effect=ProcessLookupError))
    before = _screen("› Ask Codex to do anything", "────", "GPT-6", "? for shortcuts")
    staged = _screen("› /exit  exit Codex", "────", "› /exit", "────", "GPT-6", "Main [default]")
    session = SimpleNamespace(
        session_id="s", async_send_text=AsyncMock(),
        async_get_screen_contents=AsyncMock(side_effect=[before, before, staged]),
    )
    saved = {"agent": "codex", "reference": REFERENCE}
    assert await layouts.capture_exit(None, session, "codex", lambda: True, 91, saved) == saved
    assert session.async_send_text.await_args_list == [
        call("/exit", suppress_broadcast=True), call("\r", suppress_broadcast=True),
    ]

    session.async_get_screen_contents = AsyncMock(return_value=staged)
    with pytest.raises(layouts.LayoutError, match="/exit"):
        await layouts.capture_exit(None, session, "codex", lambda: True, 91, saved)
    assert session.async_send_text.await_count == 2

async def test_codex_redraw_timeout_never_sends_enter(monkeypatch):
    from contextlib import nullcontext

    monkeypatch.setattr(layouts, "Transaction", lambda _: nullcontext())
    monkeypatch.setattr(layouts, "foreground_agent", lambda *_: 123)
    monkeypatch.setattr(layouts.asyncio, "sleep", AsyncMock())
    session = SimpleNamespace(
        session_id="s", async_send_text=AsyncMock(),
        async_get_screen_contents=AsyncMock(return_value=_screen("› Ask Codex to do anything", "? for shortcuts")),
    )
    saved = {"agent": "codex", "reference": REFERENCE}
    with pytest.raises(layouts.LayoutError, match="Enter was not sent"):
        await layouts.capture_exit(None, session, "codex", lambda: True, 91, saved)
    session.async_send_text.assert_awaited_once_with("/exit", suppress_broadcast=True)


async def test_workspace_round_trip_and_partial_restore(monkeypatch, tmp_path):
    monkeypatch.setattr(layouts, "layout_path", lambda: tmp_path / "layout.json")

    def tab(sid):
        session = SimpleNamespace(
            session_id=sid, name=sid, grid_size=iterm2.Size(80, 24),
            async_get_variable=AsyncMock(return_value=str(tmp_path)), async_activate=AsyncMock(),
        )
        root = SimpleNamespace(children=[session], sessions=[session])
        return SimpleNamespace(
            tab_id=sid, sessions=[session], root=root, active_session_id=sid,
            current_session=session, minimized_sessions=[],
        )

    def window(wid, x, *tabs):
        frame = iterm2.Frame(iterm2.Point(x, 50), iterm2.Size(800, 600))
        return SimpleNamespace(
            window_id=wid, tabs=list(tabs), current_tab=tabs[-1],
            async_get_frame=AsyncMock(return_value=frame), async_set_frame=AsyncMock(),
            async_create_tab=AsyncMock(),
        )

    left = window("left", -900, tab("one"), tab("shell"))
    right = window("right", 2500, tab("two"))
    live = {"left": left, "right": right}
    app = SimpleNamespace(terminal_windows=live.values(), get_window_by_id=live.get)
    monkeypatch.setattr(iterm2.app, "async_get_app", AsyncMock(return_value=app))
    server = AgentMonitorServer(connection=None)
    server._refresh_sessions = AsyncMock()
    server._layout_hint = AsyncMock(return_value="")
    server._scan_cache = (1, [
        {"id": sid, "window_id": owner, "root_repo": "repo", "agent_type": "agy",
         "agent_pid": i, "agent_state": "idle"}
        for i, (sid, owner) in enumerate([("one", "left"), ("two", "right")], 1)
    ])
    server._groups = {"g": {"id": "g", "root_repo": "repo", "name": "Test", "color": "#aaa"}}
    server._session_group_ids = {"one": "g", "two": "g"}
    scope = {"window": "left", "windows": ["left", "right"]}
    for invalid in ([], ["left", "left"], ["right", "gone"], [1]):
        with pytest.raises(layouts.LayoutError):
            await server._edit_layout("save", {**scope, "windows": invalid})
    assert not layouts.load_history()
    inspected = await server._edit_layout("inspect", {**scope, "exit": True})
    assert [p["window"] for p in inspected["panes"]] == ["left", "right"]
    saved = await server._edit_layout("save", {**scope, "exit": True, "name": "Work"})
    capture = AsyncMock(return_value={"agent": "agy", "reference": "second"})
    monkeypatch.setattr("iterm_agents.server.capture_exit", capture)
    request = {**saved, "pane": "two", "pid": 2}
    with pytest.raises(layouts.LayoutError, match="moved"):
        await server._edit_layout("capture", {**request, "window": "left"})
    capture.assert_not_awaited()
    await server._edit_layout("capture", {**request, "window": "right"})
    capture.assert_awaited_once()
    await server._edit_layout("attach", {
        **saved, "window": "left", "hints": {"one": "agy --conversation first"},
    })
    [preview] = (await server._edit_layout("load", {}))["history"]
    assert [w["tabs"] for w in preview["windows"]] == [2, 1]
    assert [w["groups"][0]["members"] for w in preview["windows"]] == [["one"], ["two"]]
    assert [w["panes"][0]["conversation"]["reference"] for w in preview["windows"]] == [
        "first", "second",
    ]

    async def create(*args, **kwargs):
        wid = f"new-{len(live)}"
        live[wid] = window(wid, 0, tab(wid))
        live[wid].async_create_tab.return_value = tab(wid + "-shell")
        return live[wid]

    create_window = AsyncMock(side_effect=create)
    monkeypatch.setattr(iterm2.Window, "async_create", create_window)
    monkeypatch.setattr("iterm_agents.server.visible_screens", lambda: [
        [0, 0, 1200, 800], [-1000, 0, 1000, 800],
    ])
    launches = []

    async def launch(connection, session, pane, allowed):
        assert allowed()
        status = json.loads(server._resume_queue.status())
        launches.append((pane["id"], status["target"], server._resume_queue.window))
        return ""

    monkeypatch.setattr("iterm_agents.server.resume_in_pane", launch)
    server._wait_ready = AsyncMock()
    restore = {**saved, "window": "left", "selected": ["two", "one"]}
    assert await server._edit_layout("restore", restore) == {"warnings": []}
    await asyncio.wait_for(asyncio.gather(*server._detached_tasks), 2)
    assert launches == [("one", "new-2", "left"), ("two", "new-3", "left")]
    assert create_window.await_count == 2
    assert live["new-2"].async_set_frame.await_args.args[0].origin.x == -900
    assert live["new-3"].async_set_frame.await_args.args[0].origin.x == 400
    assert live["new-2"].async_create_tab.await_args.kwargs["index"] == 1
    live["new-2"].async_create_tab.return_value.sessions[0].async_activate.assert_awaited_with()
    live["new-3"].async_create_tab.assert_not_awaited()
    assert server._session_group_ids["new-2"] != server._session_group_ids["new-3"]
    await server._edit_layout("restore", {
        **restore, "panes": ["two"], "selected": [], "positions": False,
    })
    await asyncio.gather(*server._detached_tasks)
    assert create_window.await_count == 3
    live["new-4"].async_set_frame.assert_not_awaited()
    left.async_create_tab.assert_not_awaited()
    right.async_create_tab.assert_not_awaited()
    assert len(launches) == 2
