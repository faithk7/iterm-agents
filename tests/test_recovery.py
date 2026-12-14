"""Failure recovery must stay outside the renderer and avoid reload loops."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiohttp import ClientSession, web
from aiohttp.test_utils import TestServer

from iterm_agents import recovery
from iterm_agents.server import AgentMonitorServer


async def test_restarted_monitor_keeps_existing_toolbelts_hidden(monkeypatch):
    monkeypatch.setenv("ITERM_AGENTS_RECOVERY", "1")
    server = AgentMonitorServer(connection=None)
    register = AsyncMock()
    monkeypatch.setattr(recovery.iterm2.tool, "async_register_web_view_tool", register)
    monkeypatch.setattr("iterm_agents.server.register_reload_menu", AsyncMock())
    app = SimpleNamespace(terminal_windows=[SimpleNamespace(window_id="hidden")])
    monkeypatch.setattr("iterm_agents.server.iterm2.app.async_get_app", AsyncMock(return_value=app))
    server._ensure_toolbelts_visible = AsyncMock()
    try:
        await server.start()
        assert register.await_args.kwargs["reveal_if_already_registered"] is False
        server._ensure_toolbelts_visible.assert_not_awaited()
        assert server._toolbelt_ready_windows == {"hidden"}
    finally:
        await server.stop()


async def test_reload_discovers_live_monitor_and_rebuilds_without_restart(tmp_path, monkeypatch):
    runtime = tmp_path / "runtime.json"
    monkeypatch.setattr(recovery, "runtime_path", lambda: runtime)
    register = AsyncMock()
    monkeypatch.setattr(recovery, "register_panel", register)
    server = AgentMonitorServer(connection=None)
    server._session_state.set_label("session", "keep me")
    app = web.Application()
    app.router.add_get("/api/diagnostics", server._handle_diagnostics)
    async with TestServer(app) as site:
        recovery.write_runtime(str(site.make_url("/")))
        assert runtime.stat().st_mode & 0o777 == 0o600
        await recovery.reload_panel("connection")
        register.assert_awaited_once_with("connection", str(site.make_url("/")), rebuild=True)
        assert server._session_state._labels == {"session": "keep me"}


async def test_reload_rejects_stale_or_nonlocal_discovery(tmp_path, monkeypatch):
    runtime = tmp_path / "runtime.json"
    monkeypatch.setattr(recovery, "runtime_path", lambda: runtime)
    register = AsyncMock()
    monkeypatch.setattr(recovery, "register_panel", register)
    for url in ("https://example.com/", "http://127.0.0.1:0/", "invalid"):
        runtime.write_text(json.dumps({"url": url}))
        with pytest.raises(RuntimeError, match="Start iterm-agents first"):
            await recovery.reload_panel("connection")
    register.assert_not_awaited()


async def test_native_menu_rebuilds_without_a_panel_connection(monkeypatch):
    register = AsyncMock()
    monkeypatch.setattr(recovery, "register_panel", register)
    menu = AsyncMock()

    def provider(callback):
        menu.callback = callback
        return menu

    monkeypatch.setattr(recovery.iterm2.registration, "ContextMenuProviderRPC", provider)
    await recovery.register_reload_menu("connection", "url")
    menu.async_register.assert_awaited_once_with(
        "connection", "Reload Agents Panel", "dev.iterm-agents.reload"
    )
    await menu.callback()
    register.assert_awaited_once_with("connection", "url", rebuild=True)


def stalled_panel(server, *, visible=True, busy=False):
    client = web.WebSocketResponse()
    server._sse_clients.add(client)
    server._sse_window_ids[client] = "w1"
    server._panel_health[client] = {
        "seen": 900.0, "visible": visible, "busy": busy, "data_age_ms": 0, "frame_wait_ms": 0,
    }
    return client


@pytest.mark.parametrize("stall", ["javascript", "frames", "layout"])
async def test_watchdog_rebuilds_confirmed_stalled_owner_with_cooldown(monkeypatch, stall):
    server = AgentMonitorServer(connection=None)
    client = stalled_panel(server)
    if stall == "frames":
        server._panel_health[client].update(seen=999.0, frame_wait_ms=75000)
    if stall == "layout":
        server._panel_health[client].update(seen=999.0, blank_since=920.0)
    server._current_window_id = AsyncMock(return_value="w1")
    monkeypatch.setattr(
        "iterm_agents.server.iterm2.mainmenu.MainMenu.async_get_menu_item_state",
        AsyncMock(return_value=SimpleNamespace(enabled=True, checked=True)),
    )
    register = AsyncMock()
    monkeypatch.setattr("iterm_agents.server.register_panel", register)
    await server._check_panel_health(1000.0, 985.0)
    register.assert_not_awaited()
    await server._check_panel_health(1015.0, 1000.0)
    register.assert_awaited_once_with(None, server.url, rebuild=True)
    await server._check_panel_health(1030.0, 1015.0)
    assert register.await_count == 1
    assert server._panel_recoveries == 1
    assert client in server._sse_clients


@pytest.mark.parametrize(
    "reason", ["hidden", "busy", "background", "sleep", "healthy", "unbound", "toolbelt-hidden"]
)
async def test_watchdog_leaves_normal_suspension_and_active_work_alone(monkeypatch, reason):
    server = AgentMonitorServer(connection=None)
    client = stalled_panel(server, visible=reason != "hidden", busy=reason == "busy")
    server._current_window_id = AsyncMock(return_value="w2" if reason == "background" else "w1")
    monkeypatch.setattr(
        "iterm_agents.server.iterm2.mainmenu.MainMenu.async_get_menu_item_state",
        AsyncMock(return_value=SimpleNamespace(enabled=True, checked=reason != "toolbelt-hidden")),
    )
    if reason == "healthy":
        server._panel_health[client]["seen"] = 990.0
    if reason == "unbound":
        server._sse_window_ids[client] = ""
    register = AsyncMock()
    monkeypatch.setattr("iterm_agents.server.register_panel", register)
    await server._check_panel_health(1000.0, 800.0 if reason == "sleep" else 985.0)
    register.assert_not_awaited()
    if reason == "sleep":
        assert server._panel_health[client]["seen"] == 1000.0


async def test_health_acknowledgement_tracks_js_without_terminal_content():
    server = AgentMonitorServer(connection=None)
    app = web.Application()
    app.router.add_get("/api/ws", server._handle_ws)
    app.router.add_get("/api/diagnostics", server._handle_diagnostics)
    async with TestServer(app) as site, ClientSession() as http:
        socket = await http.ws_connect(site.make_url("/api/ws"))
        await socket.send_json({
            "event": "panel-health", "visible": True, "data_age_ms": 42, "frame_wait_ms": 17,
            "layout_ok": False,
        })
        # Same WebSocket response after processing the preceding ack establishes ordering.
        await socket.ping()
        for _ in range(20):
            if any(h["visible"] for h in server._panel_health.values()):
                break
            await asyncio.sleep(0)
        async with http.get(site.make_url("/api/diagnostics")) as response:
            data = await response.json()
        assert len(data["panels"]) == 1
        assert data["panels"][0]["visible"] is True
        assert data["panels"][0]["data_age_ms"] == 42
        assert data["panels"][0]["frame_wait_ms"] == 17
        assert data["panels"][0]["layout_ok"] is False
        assert set(data["panels"][0]) == {
            "visible", "data_age_ms", "js_age_seconds", "frame_wait_ms", "layout_ok",
        }
        await socket.close()


@pytest.mark.parametrize("case", ["lost", "reconnected", "polling", "hidden", "busy", "foreign"])
async def test_watchdog_after_panel_socket_vanishes(monkeypatch, case):
    server = AgentMonitorServer(connection=None)
    server._window_ids = {"w1"}
    server._current_window_id = AsyncMock(return_value="w1")
    monkeypatch.setattr(
        "iterm_agents.server.iterm2.mainmenu.MainMenu.async_get_menu_item_state",
        AsyncMock(return_value=SimpleNamespace(enabled=True, checked=True)),
    )
    register = AsyncMock()
    monkeypatch.setattr("iterm_agents.server.register_panel", register)
    app = web.Application()
    app.router.add_get("/api/ws", server._handle_ws)
    async with TestServer(app) as site, ClientSession() as http:
        server.port = site.port
        origin = "https://example.org" if case == "foreign" else server.url.rstrip("/")
        url = site.make_url("/api/ws?window=w1")
        async with http.ws_connect(url, origin=origin) as panel:
            await panel.send_json({
                "event": "panel-health", "visible": case != "hidden", "busy": case == "busy",
            })
        for _ in range(20):
            if not server._panel_health:
                break
            await asyncio.sleep(0)
        assert not server._panel_health
        if case in {"hidden", "busy", "foreign"}:
            assert not server._disconnected_panels
            return
        lost = server._disconnected_panels["w1"]
        await server._check_panel_health(lost + 45, lost + 30)
        assert server._panel_recovery_candidate is None
        await server._check_panel_health(lost + 75, lost + 60)
        register.assert_not_awaited()
        if case == "reconnected":
            async with http.ws_connect(url, origin=origin):
                await server._check_panel_health(lost + 90, lost + 75)
                register.assert_not_awaited()
        else:
            monkeypatch.setattr(
                "iterm_agents.server.time", SimpleNamespace(monotonic=lambda: lost + 85)
            )
            server._scan_cache = (lost + 85, [])
            # A retained hidden view polling the same owner cannot mask a lost view.
            query = {"window": "w1", "cached": "1", "hidden": "1" if case == "lost" else "0"}
            await server._handle_sessions(SimpleNamespace(query=query))
            await server._check_panel_health(lost + 90, lost + 75)
            if case == "polling":
                register.assert_not_awaited()
            else:
                register.assert_awaited_once_with(None, server.url, rebuild=True)
                assert not server._disconnected_panels


async def test_replacement_view_and_late_edit_block_global_recovery(monkeypatch):
    server = AgentMonitorServer(connection=None)
    old = stalled_panel(server)
    replacement = stalled_panel(server)
    server._panel_health[replacement]["seen"] = 999
    assert not server._stalled_panels(1000)
    server._panel_health[replacement]["visible"] = False
    server._current_window_id = AsyncMock(return_value="w1")
    register = AsyncMock()
    monkeypatch.setattr("iterm_agents.server.register_panel", register)

    async def menu(*args):
        server._panel_health[old]["busy"] = True
        return SimpleNamespace(enabled=True, checked=True)

    server._panel_recovery_candidate = ("w1", 980)
    monkeypatch.setattr("iterm_agents.server.iterm2.mainmenu.MainMenu.async_get_menu_item_state", menu)
    await server._check_panel_health(1000, 985)
    register.assert_not_awaited()


async def test_timed_out_git_read_is_shared_instead_of_spawning_more_threads(monkeypatch):
    server = AgentMonitorServer(connection=None)
    blocked = asyncio.Event()
    calls = 0

    async def fake_thread(function, path):
        nonlocal calls
        calls += 1
        await blocked.wait()
        return SimpleNamespace(repo="repo")

    monkeypatch.setattr("iterm_agents.server.asyncio.to_thread", fake_thread)
    for _ in range(3):
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(server._git_for("/blocked"), 0.01)
    assert calls == 1
    blocked.set()
    assert (await server._git_for("/blocked")).repo == "repo"
    assert server._git_tasks == {}


async def test_slow_git_uses_cached_branch_and_does_not_block_other_paths(monkeypatch):
    server = AgentMonitorServer(connection=None)
    server._GIT_BUDGET = 0.02
    previous = SimpleNamespace(branch="main")
    server._git_cache["/slow"] = (0, previous)
    release = asyncio.Event()

    async def read(_function, path):
        if path == "/slow":
            await release.wait()
        return SimpleNamespace(branch="new")

    monkeypatch.setattr("iterm_agents.server.asyncio.to_thread", read)
    slow, fast = await asyncio.wait_for(
        asyncio.gather(server._git_for("/slow"), server._git_for("/fast")), 1
    )
    assert slow is previous and fast.branch == "new"
    assert server._counts["git_timeouts"] == 1
    release.set()
    await server._git_tasks["/slow"]
    assert not server._git_tasks
    assert (await server._git_for("/slow")).branch == "new"


async def test_rebuilt_view_restores_only_its_own_window_and_origin():
    server = AgentMonitorServer(connection=None)
    server._window_ids = {"w1", "w2"}
    app = web.Application()
    app.router.add_get("/api/ws", server._handle_ws)
    async with TestServer(app) as site, ClientSession() as http:
        server.port = site.port
        origin = server.url.rstrip("/")
        url = site.make_url("/api/ws?window=w1")
        view = {"search": "private query", "repos": ["project"], "groups": ["a"]}
        async with http.ws_connect(url, origin=origin) as panel:
            await panel.send_json({"event": "view-state", **view})
            await panel.send_json({"event": "view-state", **view, "groups": [None]})
        async with http.ws_connect(url, origin=origin) as rebuilt:
            assert await rebuilt.receive_json(timeout=1) == {"event": "view-state", "data": view}
        for owner, source in (("w2", origin), ("w1", "https://example.org")):
            async with http.ws_connect(url.with_query(window=owner), origin=source) as other:
                assert (await other.receive_json(timeout=1))["event"] == "focus-changed"
        diagnostics = (await server._handle_diagnostics(None)).text
        assert "private query" not in diagnostics and "project" not in diagnostics


async def test_slow_client_does_not_hold_up_healthy_panel():
    server = AgentMonitorServer(connection=None)
    slow = web.StreamResponse()
    fast = web.StreamResponse()
    server._sse_clients.update((slow, fast))
    slow, fast = list(server._sse_clients)
    started, delivered, release = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def blocked(_message):
        started.set()
        await release.wait()
        raise ConnectionError

    slow.write = blocked
    fast.write = AsyncMock(side_effect=lambda _: delivered.set())
    task = asyncio.create_task(server._broadcast_sse("sessions-changed"))
    try:
        await asyncio.wait_for(started.wait(), 1)
        await asyncio.wait_for(delivered.wait(), 1)
        assert not task.done()
    finally:
        release.set()
        await task
    assert slow not in server._sse_clients and fast in server._sse_clients


async def test_activation_timeout_releases_latest_click_and_reports_failure():
    server = AgentMonitorServer(connection=None)
    server._scan_cache = (0, [{"id": sid, "window_id": "w1"} for sid in ("stuck", "next")])
    server._FOCUS_TIMEOUT = 0.03
    started = asyncio.Event()

    async def activate(session_id, owner):
        if session_id == "stuck":
            started.set()
            await asyncio.Event().wait()

    server._activate_session = AsyncMock(side_effect=activate)
    server._broadcast_sse = AsyncMock()

    async def click(session):
        await server._handle_focus(SimpleNamespace(query={"session": session, "window": "w1"}))

    await click("stuck")
    await asyncio.wait_for(started.wait(), 1)
    await click("next")
    await asyncio.wait_for(server._focus_worker_task, 1)
    assert server._counts["activation_failures"] == server._counts["activations"] == 1
    server._activate_session.assert_awaited_with("next", "w1")
    server._broadcast_sse.assert_not_awaited()
    await click("stuck")
    await asyncio.wait_for(server._focus_worker_task, 1)
    server._broadcast_sse.assert_awaited_once_with("focus-failed", window_id="w1")


async def test_focus_burst_keeps_only_latest_target_for_slow_writer():
    server = AgentMonitorServer(connection=None)
    slow, fast = web.StreamResponse(), web.StreamResponse()
    for client, owner in [(slow, "one"), (fast, "two")]:
        server._sse_clients.add(client)
        server._sse_window_ids[client] = owner
    started, release = asyncio.Event(), asyncio.Event()
    received = []

    async def blocked(message):
        received.append(json.loads(message.decode().split("data: ")[1])["focused"])
        started.set()
        await release.wait()

    slow.write = blocked
    fast.write = AsyncMock()
    server._focused_by_window = {"one": "a", "two": "b"}
    server._sse_focus_ids[fast] = "b"
    await server._broadcast_focus(wait=False)
    try:
        await asyncio.wait_for(started.wait(), 1)
        for i in range(100):
            server._focused_by_window["one"] = str(i)
            await server._broadcast_focus(wait=False)
        server._focused_by_window["two"] = "c"
        await server._broadcast_focus()
        assert received == [["a"]]
        fast.write.assert_awaited_once()
    finally:
        release.set()
        await asyncio.gather(*server._detached_tasks)
    assert received == [["a"], ["99"]]
    assert not server._sending_focus


async def test_snapshot_events_track_display_changes_staleness_and_recovery(monkeypatch):
    server = AgentMonitorServer(connection=None)
    now = 10
    monkeypatch.setattr("iterm_agents.server.time", SimpleNamespace(monotonic=lambda: now))
    running = {"id": "a", "agent_type": "codex", "agent_state": "running"}
    idle = {**running, "agent_state": "idle"}
    server._scan_sessions = AsyncMock(side_effect=[
        [running], [running], [idle], [idle], [idle], OSError(), OSError(), [idle],
    ])
    server._broadcast_sse = AsyncMock()
    for instant, events in ((10, 1), (11, 1), (12, 1), (14, 1), (15, 2), (16, 3), (17, 3), (18, 4)):
        now = instant
        await server._refresh_sessions()
        await asyncio.sleep(0)
        assert server._broadcast_sse.await_count == events
    assert server._published[0]["agent_state"] == "awaiting_user"
    await server._handle_clear(SimpleNamespace(query={"session": "a"}))
    await server._handle_label(SimpleNamespace(query={"session": "a", "label": "test"}))
    await asyncio.sleep(0)
    assert server._broadcast_sse.await_count == 6
    assert server._published[0]["agent_state"] == "idle"
    assert server._published[0]["label"] == "test"
    assert server._counts["scan_failures"] == 2
    assert len(server._scan_ms) == 8


async def test_shared_scanner_cadence_and_shutdown(monkeypatch):
    server = AgentMonitorServer(connection=None)
    first, second = stalled_panel(server), stalled_panel(server)
    server._last_change = 10
    server._published = [{"agent_type": "codex", "agent_state": "idle"}]
    assert server._scan_interval(71) == server._SCAN_CACHE_TTL
    for panel in (first, second):
        server._panel_health[panel]["visible"] = False
    assert server._scan_interval(71) == 5
    server._published[0]["agent_state"] = "running"
    assert server._scan_interval(71) == server._SCAN_CACHE_TTL
    server._panel_health[first]["visible"] = True
    server._published = []
    assert server._scan_interval(71) == 3
    server._scan_error = "TimeoutError"
    assert server._scan_interval(71) == server._SCAN_CACHE_TTL

    started = asyncio.Event()

    async def scan():
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(server, "_scan_sessions", AsyncMock(side_effect=scan))
    server._scanner_task = asyncio.create_task(server._monitor_sessions())
    try:
        await asyncio.wait_for(started.wait(), timeout=3)
        for _ in range(100):
            server._refresh_sessions_in_background()
        assert server._scan_sessions.await_count == 1
    finally:
        server._sse_clients.clear()
        await server.stop()
    assert server._scanner_task.cancelled()
    assert not server._scan_lock.locked()
    assert not server._detached_tasks


async def test_large_unchanged_scans_share_display_rows_and_bound_metrics():
    server = AgentMonitorServer(connection=None)
    rows = [
        {"id": str(i), "name": "private", "agent_state": "idle", "window_id": f"w{i % 6}"}
        for i in range(120)
    ]
    server._scan_sessions = AsyncMock(return_value=rows)
    server._broadcast_sse = AsyncMock()
    for i in range(150):
        await server._refresh_sessions(force=True)
        owner = f"w{i % 6}"
        server._focused_by_window[owner] = str(i % 120)
        request = SimpleNamespace(query={"window": owner, "cached": "1"})
        data = json.loads((await server._handle_sessions(request)).text)
        assert len(data) == 20
        assert [r["id"] for r in data if r["focused"]] == [str(i % 120)]
    await asyncio.sleep(0)
    server._broadcast_sse.assert_awaited_once_with("sessions-changed")
    assert len(server._scan_ms) == 128
    assert not any(row["focused"] for row in server._published)
    diagnostics = json.loads((await server._handle_diagnostics(None)).text)
    assert diagnostics["counts"]["session_requests"] == 150
    assert diagnostics["scan_p95_ms"] >= 0
    assert "private" not in str(diagnostics)
