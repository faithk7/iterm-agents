from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import iterm2.api_pb2
import iterm2.rpc
import pytest

from iterm_agents.detector import AgentType, GitInfo, ProcessInfo, detect_agents
from iterm_agents.models import AgentInfo, AgentState, SessionRow
from iterm_agents.server import DEFAULT_HOST, AgentMonitorServer, _resolve_bound_port


class _Line:
    def __init__(self, text: str) -> None:
        self.string = text


class _Screen:
    def __init__(self, text: str) -> None:
        self._lines = text.splitlines() or [""]

    @property
    def number_of_lines(self) -> int:
        return len(self._lines)

    def line(self, index: int) -> _Line:
        return _Line(self._lines[index])


class _Session:
    def __init__(self, text: str) -> None:
        self.session_id = "session-1"
        self._text = text

    async def async_get_screen_contents(self) -> _Screen:
        return _Screen(self._text)


_FROZEN_FOOTER = "\n".join(
    [
        "  ⠰⠳ Running  2.79k tokens",
        "  ▄▄▄▄▄▄▄▄",
        "  → Add a follow-up                                       ctrl+c to stop",
        "  ▀▀▀▀▀▀▀▀",
        "  3 tasks",
        "  ~",
    ]
)


class _State:
    def __init__(self, checked: bool, enabled: bool) -> None:
        self.checked = checked
        self.enabled = enabled


class _ScanSession:
    def __init__(self, pid: int, path: str = "") -> None:
        self.session_id = f"s-{pid}"
        self.name = ""
        self._pid = pid
        self._path = path

    async def async_get_variable(self, name: str) -> object:
        return self._pid if name == "pid" else self._path


class _FocusRequest:
    def __init__(self, session_id: str) -> None:
        self.query = {"session": session_id}


class _BlockingActivateSession:
    def __init__(
        self,
        session_id: str,
        starts: list[str],
        active: list[int],
        max_active: list[int],
    ) -> None:
        self.session_id = session_id
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self._starts = starts
        self._active = active
        self._max_active = max_active

    async def async_activate(self) -> None:
        self._starts.append(self.session_id)
        self._active[0] += 1
        self._max_active[0] = max(self._max_active[0], self._active[0])
        self.started.set()
        try:
            await self.release.wait()
        finally:
            self._active[0] -= 1


class _GatedScanSession(_ScanSession):
    def __init__(
        self,
        pid: int,
        calls: list[str],
        scan_saturated: asyncio.Event,
        release_scan: asyncio.Event,
        focus_started: asyncio.Event,
    ) -> None:
        super().__init__(pid)
        self._calls = calls
        self._scan_saturated = scan_saturated
        self._release_scan = release_scan
        self._focus_started = focus_started

    async def async_get_variable(self, name: str) -> object:
        self._calls.append(f"scan:{self.session_id}:{name}")
        if len(self._calls) >= 4:
            self._scan_saturated.set()
        await self._release_scan.wait()
        return await super().async_get_variable(name)

    async def async_activate(self) -> None:
        self._calls.append("focus")
        self._focus_started.set()


class _ScanTab:
    def __init__(
        self, sessions: list[_ScanSession], active_session_id: str | None = None,
        tab_id: str = "",
    ) -> None:
        self.tab_id = tab_id or f"tab-{id(self)}"
        self.sessions = sessions
        self.active_session_id = active_session_id


class _ToolbeltWindow:
    def __init__(self, window_id: str, app: _App, becomes_key: bool = True) -> None:
        self.window_id = window_id
        self._app = app
        self._becomes_key = becomes_key
        self.tabs: list[_ScanTab] = []

    @property
    def current_tab(self) -> _ScanTab | None:
        return self.tabs[0] if self.tabs else None

    async def async_activate(self) -> None:
        self._app.activations.append(self.window_id)
        if self._becomes_key:
            self._app.current_terminal_window_id = self.window_id


class _App:
    """Fake iTerm2 app: menu state and toggles are tracked per key window."""

    def __init__(self, shown: dict[str, bool], enabled: bool = True) -> None:
        self.shown = shown
        self.enabled = enabled
        self.activations: list[str] = []
        self.current_terminal_window_id = next(iter(shown), None)
        self.terminal_windows = [
            _ToolbeltWindow(window_id, self) for window_id in shown
        ]

    @property
    def current_window(self) -> _ToolbeltWindow | None:
        return self.get_window_by_id(self.current_terminal_window_id)

    def get_window_by_id(self, window_id: str | None) -> _ToolbeltWindow | None:
        return next(
            (w for w in self.terminal_windows if w.window_id == window_id), None
        )

    async def async_refresh_focus(self) -> None:
        pass

    async def async_get_menu_item_state(self, _connection: object, _identifier: str) -> _State:
        return _State(self.shown.get(self.current_terminal_window_id, False), self.enabled)

    async def async_select_menu_item(self, _connection: object, _identifier: str) -> None:
        window_id = self.current_terminal_window_id
        if window_id is not None:
            self.shown[window_id] = not self.shown.get(window_id, False)


def _patch_iterm(monkeypatch: pytest.MonkeyPatch, app: _App) -> None:
    async def fake_get_app(_connection: object) -> _App:
        return app

    async def variables(_connection, session_id, *, gets):
        session = next(
            s for w in app.terminal_windows for t in w.tabs for s in t.sessions
            if s.session_id == session_id
        )
        pid = await session.async_get_variable("pid")
        values = {"pid": pid, "path": session._path}
        response = iterm2.api_pb2.VariableResponse(values=[json.dumps(values.get(k)) for k in gets])
        return SimpleNamespace(variable_response=response)

    monkeypatch.setattr(iterm2.rpc, "async_variable", variables)
    monkeypatch.setattr("iterm_agents.server.iterm2.app.async_get_app", fake_get_app)
    monkeypatch.setattr(
        "iterm_agents.server.iterm2.mainmenu.MainMenu.async_get_menu_item_state",
        app.async_get_menu_item_state,
    )
    monkeypatch.setattr(
        "iterm_agents.server.iterm2.mainmenu.MainMenu.async_select_menu_item",
        app.async_select_menu_item,
    )


class TestResolveBoundPort:
    def test_resolves_ipv4_port(self) -> None:
        assert _resolve_bound_port([("127.0.0.1", 50123)]) == 50123

    def test_resolves_ipv6_port(self) -> None:
        assert _resolve_bound_port([("::1", 50123, 0, 0)]) == 50123

    def test_rejects_multiple_ports(self) -> None:
        with pytest.raises(RuntimeError, match="multiple bound ports detected"):
            _resolve_bound_port([("::1", 63200, 0, 0), ("127.0.0.1", 63201)])

    def test_rejects_missing_ports(self) -> None:
        with pytest.raises(RuntimeError, match="failed to determine bound port"):
            _resolve_bound_port([])


class TestAgentMonitorServer:
    async def test_websocket_events_are_isolated_and_reconnect_restores_marker(self) -> None:
        from aiohttp import ClientSession, web
        from aiohttp.test_utils import TestServer

        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
        server._focused_by_window = {"w1": "s-1", "w2": "s-2"}
        app = web.Application()
        app.router.add_get("/api/ws", server._handle_ws)
        app.router.add_get("/api/diagnostics", server._handle_diagnostics)
        async with TestServer(app) as site, ClientSession() as client:
            first = await client.ws_connect(site.make_url("/api/ws?window=w1"))
            second = await client.ws_connect(site.make_url("/api/ws?window=w2"))
            assert await first.receive_json(timeout=1) == {
                "event": "focus-changed", "data": {"window_id": "w1", "focused": ["s-1"]},
            }
            assert await second.receive_json(timeout=1) == {
                "event": "focus-changed", "data": {"window_id": "w2", "focused": ["s-2"]},
            }
            server._focused_by_window["w1"] = "s-3"
            await server._broadcast_focus()
            assert (await first.receive_json(timeout=1))["data"]["focused"] == ["s-3"]
            with pytest.raises(asyncio.TimeoutError):
                await second.receive_json(timeout=0.02)
            await server._broadcast_sse("sessions-changed")
            for socket in (first, second):
                assert await socket.receive_json(timeout=1) == {
                    "event": "sessions-changed", "data": {},
                }
                await socket.close()
            async with client.get(site.make_url("/api/diagnostics")) as response:
                diagnostics = await response.json()
                assert diagnostics["event_streams"] == 0
                assert diagnostics["websocket_panels"] == 0
            restored = await client.ws_connect(site.make_url("/api/ws?window=w1"))
            assert (await restored.receive_json(timeout=1))["data"]["focused"] == ["s-3"]
            await restored.close()

    async def test_known_tabs_and_windows_switch_without_layout_reads(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        queue: asyncio.Queue[object] = asyncio.Queue()

        class Monitor:
            def __init__(self, _connection: object) -> None:
                pass

            async def __aenter__(self) -> Monitor:
                return self

            async def __aexit__(self, *_args: object) -> None:
                pass

            async def async_get_next_update(self) -> object:
                return await queue.get()

        monkeypatch.setattr("iterm_agents.server.iterm2.focus.FocusMonitor", Monitor)
        app = _App({"w1": True, "w2": True})
        app.terminal_windows[0].tabs = [
            _ScanTab([_ScanSession(1)], "s-1", "t1"),
            _ScanTab([_ScanSession(2), _ScanSession(22)], "s-2", "t2"),
        ]
        app.terminal_windows[1].tabs = [
            _ScanTab([_ScanSession(3)], "s-3", "t3"),
            _ScanTab([_ScanSession(4)], "s-4", "t4"),
        ]
        _patch_iterm(monkeypatch, app)
        monkeypatch.setattr("iterm_agents.server.detect_agents", lambda _pids: [])
        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
        server._toolbelt_ready_windows = {"w1", "w2"}
        await server._scan_sessions()
        assert server._patch_focused_session("s-22")
        assert server._focused_by_window == {"w1": "s-1", "w2": "s-3"}, (
            "An inactive tab's pane changes must not move the window's marker"
        )
        reads = AsyncMock(return_value=app)
        monkeypatch.setattr("iterm_agents.server.iterm2.app.async_get_app", reads)
        for _ in range(100):
            for tab_id, window_id in (("t1", "w1"), ("t2", "w1"), ("t3", "w2"), ("t4", "w2")):
                queue.put_nowait(SimpleNamespace(
                    active_session_changed=None, selected_tab_changed=None,
                    window_changed=SimpleNamespace(window_id=window_id),
                ))
                queue.put_nowait(SimpleNamespace(
                    active_session_changed=None, window_changed=None,
                    selected_tab_changed=SimpleNamespace(tab_id=tab_id),
                ))
        task = asyncio.create_task(server._monitor_focus_changes())
        try:
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            assert queue.empty()
            reads.assert_not_awaited()
            assert server._focused_by_window == {"w1": "s-22", "w2": "s-4"}
        finally:
            task.cancel()
            await asyncio.gather(task, *server._detached_tasks, return_exceptions=True)

    async def test_layout_read_preserves_tab_events_that_arrive_in_flight(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        app = _App({"w1": True})
        app.terminal_windows[0].tabs = [
            _ScanTab([_ScanSession(1)], "s-1", "t1"),
            _ScanTab([_ScanSession(2), _ScanSession(22)], "s-2", "t2"),
        ]
        _patch_iterm(monkeypatch, app)
        monkeypatch.setattr("iterm_agents.server.detect_agents", lambda _pids: [])
        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
        server._toolbelt_ready_windows = {"w1"}
        await server._scan_sessions()
        started, release = asyncio.Event(), asyncio.Event()

        async def delayed_layout(_connection: object) -> _App:
            started.set()
            await release.wait()
            return app

        monkeypatch.setattr("iterm_agents.server.iterm2.app.async_get_app", delayed_layout)
        task = asyncio.create_task(server._scan_sessions())
        try:
            await asyncio.wait_for(started.wait(), 1)
            assert server._patch_focused_session("s-22")
            assert server._patch_selected_tab("t2")
            release.set()
            rows = await asyncio.wait_for(task, 1)
            assert server._focused_by_window == {"w1": "s-22"}
            assert server._selected_tabs_by_window == {"w1": "t2"}
            assert [row["id"] for row in rows if row["focused"]] == ["s-22"]
        finally:
            release.set()
            await asyncio.gather(task, return_exceptions=True)

    async def test_card_activation_selects_its_cached_tab_without_layout_reads(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        target = _ScanSession(2)
        activate = AsyncMock()
        monkeypatch.setattr(target, "async_activate", activate, raising=False)
        app = _App({"w1": True})
        app.terminal_windows[0].tabs = [
            _ScanTab([_ScanSession(1)], "s-1", "t1"),
            _ScanTab([target], "s-2", "t2"),
        ]
        _patch_iterm(monkeypatch, app)
        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
        await server._refresh_focused_rows()
        reads = AsyncMock(return_value=app)
        monkeypatch.setattr("iterm_agents.server.iterm2.app.async_get_app", reads)
        await server._activate_session("s-2", "w1")
        activate.assert_awaited_once()
        reads.assert_not_awaited()
        assert server._selected_tabs_by_window == {"w1": "t2"}
        assert server._focused_by_window == {"w1": "s-2"}
        await asyncio.gather(*server._detached_tasks)

    async def test_queued_click_does_not_follow_a_pane_to_another_window(self) -> None:
        server = AgentMonitorServer(connection=None)
        app = _App({"w1": True, "w2": True})
        target = _ScanSession(1)
        target.async_activate = AsyncMock()
        app.terminal_windows[0].tabs = [_ScanTab([target], "s-1")]
        server._index_layout(app)
        server._broadcast_sse = AsyncMock()
        await server._handle_focus(SimpleNamespace(query={"session": "s-1", "window": "w1"}))
        app.terminal_windows[1].tabs.append(app.terminal_windows[0].tabs.pop())
        await server._focus_worker_task
        await asyncio.gather(*server._detached_tasks)
        target.async_activate.assert_not_awaited()
        server._broadcast_sse.assert_awaited_once_with("focus-failed", window_id="w1")

    async def test_window_switch_burst_keeps_existing_markers_without_refreshing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        queue: asyncio.Queue[object] = asyncio.Queue()

        class Monitor:
            def __init__(self, _connection: object) -> None:
                pass

            async def __aenter__(self) -> Monitor:
                return self

            async def __aexit__(self, *_args: object) -> None:
                pass

            async def async_get_next_update(self) -> object:
                return await queue.get()

        monkeypatch.setattr("iterm_agents.server.iterm2.focus.FocusMonitor", Monitor)
        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
        server._window_ids = {"w1", "w2"}
        server._focused_by_window = {"w1": "s-1", "w2": "s-2"}
        refresh = AsyncMock()
        monkeypatch.setattr(server, "_refresh_focused_rows", refresh)
        for index in range(100):
            queue.put_nowait(SimpleNamespace(
                active_session_changed=None, selected_tab_changed=None,
                window_changed=SimpleNamespace(window_id=f"w{index % 2 + 1}"),
            ))
        task = asyncio.create_task(server._monitor_focus_changes())
        try:
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            assert queue.empty()
            refresh.assert_not_awaited()
            assert server._focused_by_window == {"w1": "s-1", "w2": "s-2"}
        finally:
            task.cancel()
            await asyncio.gather(task, *server._detached_tasks, return_exceptions=True)

    async def test_tab_switch_refreshes_coalesce_and_keep_latest_focus(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        queue: asyncio.Queue[object] = asyncio.Queue()

        class Monitor:
            def __init__(self, _connection: object) -> None:
                pass

            async def __aenter__(self) -> Monitor:
                return self

            async def __aexit__(self, *_args: object) -> None:
                pass

            async def async_get_next_update(self) -> object:
                return await queue.get()

        monkeypatch.setattr("iterm_agents.server.iterm2.focus.FocusMonitor", Monitor)
        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
        started, release = asyncio.Event(), asyncio.Event()
        snapshots = []

        async def refresh() -> None:
            snapshots.append(len(snapshots))
            started.set()
            await release.wait()

        monkeypatch.setattr(server, "_refresh_focused_rows", refresh)
        event = SimpleNamespace(
            active_session_changed=None, window_changed=None,
            selected_tab_changed=SimpleNamespace(tab_id="tab"),
        )
        task = asyncio.create_task(server._monitor_focus_changes())
        try:
            queue.put_nowait(event)
            await asyncio.wait_for(started.wait(), 1)
            for _ in range(100):
                queue.put_nowait(event)
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            assert snapshots == [0], "Only one snapshot may occupy iTerm's RPC queue"
            release.set()
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            assert snapshots == [0, 1], "One trailing snapshot must capture the last tab switch"
        finally:
            release.set()
            task.cancel()
            await asyncio.gather(task, *server._detached_tasks, return_exceptions=True)

    async def test_unchanged_focus_does_not_notify_other_panels(self) -> None:
        from aiohttp import web

        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
        clients = [web.StreamResponse() for _ in range(2)]
        for client, window_id in zip(clients, ("w1", "w2"), strict=True):
            client.write = AsyncMock()
            server._sse_clients.add(client)
            server._sse_window_ids[client] = window_id
        server._focused_by_window = {"w1": "s-1", "w2": "s-2"}
        await server._broadcast_focus()
        for client in clients:
            client.write.reset_mock()
        for _ in range(10):
            await server._broadcast_focus()
        for client in clients:
            client.write.assert_not_awaited()
        server._focused_by_window["w2"] = "s-3"
        await server._broadcast_focus()
        clients[0].write.assert_not_awaited()
        clients[1].write.assert_awaited_once()

    async def test_scan_cannot_overwrite_a_newer_pane_marker(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls: list[str] = []
        started, release, focus = asyncio.Event(), asyncio.Event(), asyncio.Event()
        sessions = [_GatedScanSession(pid, calls, started, release, focus) for pid in (1, 2, 3, 4)]
        app = _App({"w1": True})
        app.terminal_windows[0].tabs = [_ScanTab(sessions, active_session_id="s-1")]
        _patch_iterm(monkeypatch, app)
        monkeypatch.setattr("iterm_agents.server.detect_agents", lambda _pids: [])
        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
        server._toolbelt_ready_windows = {"w1"}
        task = asyncio.create_task(server._scan_sessions())
        try:
            await asyncio.wait_for(started.wait(), 1)
            assert server._patch_focused_session("s-2")
            release.set()
            await asyncio.wait_for(task, 1)
            assert server._focused_by_window == {"w1": "s-2"}, (
                "An older scan must not undo the event's newer active pane"
            )
        finally:
            release.set()
            await asyncio.gather(task, return_exceptions=True)

    async def test_panel_load_uses_snapshot_while_scan_is_blocked(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
        server._scan_cache = (1.0, [{"id": "existing", "window_id": "w1"}])
        server._window_ids = {"w1", "w2"}
        started, release = asyncio.Event(), asyncio.Event()

        async def slow_scan() -> list[dict[str, str | int]]:
            started.set()
            await release.wait()
            return [{"id": "existing", "window_id": "w1"}, {"id": "new", "window_id": "w2"}]

        scan = AsyncMock(side_effect=slow_scan)
        monkeypatch.setattr(server, "_scan_sessions", scan)
        refreshing = asyncio.create_task(server._handle_sessions(None))
        try:
            await asyncio.wait_for(started.wait(), timeout=1)
            request = SimpleNamespace(query={"cached": "1", "window": "w2"})
            responses = await asyncio.wait_for(
                asyncio.gather(*(server._handle_sessions(request) for _ in range(3))), timeout=0.1
            )
            assert all(json.loads(response.text) == [] for response in responses)
            first = SimpleNamespace(query={"cached": "1", "window": "w1"})
            cached = await asyncio.wait_for(server._handle_sessions(first), timeout=0.1)
            assert json.loads(cached.text)[0]["id"] == "existing"
            assert scan.await_count == 1
            assert all(response.headers["X-Agents-Window"] == "present" for response in responses)
        finally:
            release.set()
            await refreshing
        assert json.loads((await server._handle_sessions(request)).text)[0]["id"] == "new"

    async def test_cached_panels_share_background_refresh_and_get_update_event(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
        running = {"id": "s-1", "agent_type": "codex", "agent_state": "running"}
        idle = {**running, "agent_state": "idle"}
        server._scan_cache = (1.0, [running])
        server._session_state.apply([dict(running)], observed_at=1.0)
        started, release = asyncio.Event(), asyncio.Event()

        async def slow_scan() -> list[dict[str, str | int]]:
            started.set()
            await release.wait()
            return [idle]

        scan = AsyncMock(side_effect=slow_scan)
        broadcast = AsyncMock()
        monkeypatch.setattr(server, "_scan_sessions", scan)
        monkeypatch.setattr(server, "_broadcast_sse", broadcast)
        request = SimpleNamespace(query={"cached": "1"})
        responses = await asyncio.gather(*(server._handle_sessions(request) for _ in range(4)))
        assert all(
            json.loads(response.text)[0]["agent_state"] == "running" for response in responses
        )
        await asyncio.wait_for(started.wait(), timeout=1)
        try:
            assert scan.await_count == 1
        finally:
            release.set()
            assert server._scan_refresh_task is not None
            await server._scan_refresh_task
        await asyncio.sleep(0)
        broadcast.assert_awaited_once_with("sessions-changed")
        # The newly observed idle sample still needs confirmation. Many cached
        # clients must not turn it into multiple fresh observations.
        response = await server._handle_sessions(request)
        assert json.loads(response.text)[0]["agent_state"] == "running"
        assert scan.await_count == 1

    async def test_cached_cold_start_waits_for_one_complete_snapshot(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
        scan = AsyncMock(return_value=[{"id": "first", "window_id": "w1"}])
        monkeypatch.setattr(server, "_scan_sessions", scan)
        request = SimpleNamespace(query={"cached": "1"})
        responses = await asyncio.gather(*(server._handle_sessions(request) for _ in range(3)))
        assert all(json.loads(response.text)[0]["id"] == "first" for response in responses)
        assert scan.await_count == 1

    async def test_loose_session_order_survives_fresh_scans(self) -> None:
        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
        server._scan_sessions = AsyncMock(return_value=[
            {"id": "first", "root_repo": "~/project"},
            {"id": "second", "root_repo": "~/project"},
        ])
        await server._handle_sessions(None)
        response = await server._handle_group(SimpleNamespace(
            content_type="application/json",
            json=AsyncMock(return_value={
                "action": "reorder", "session": "second", "target": "session:first", "before": True,
            }),
        ))
        assert response.status == 204
        for _ in range(2):
            snapshot = json.loads((await server._handle_sessions(None, force=True)).text)
            assert {row["id"]: row["sidebar_position"] for row in snapshot} == {
                "first": 1, "second": 0,
            }
        await asyncio.gather(*server._detached_tasks)

    async def test_group_actions_accept_several_sessions(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from aiohttp import web

        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
        server._scan_sessions = AsyncMock(return_value=[
            {"id": "a", "root_repo": "~/project"},
            {"id": "b", "root_repo": "~/project"},
            {"id": "c", "root_repo": "~/other"},
        ])
        await server._handle_sessions(None)

        async def post(**data: Any) -> web.StreamResponse:
            return await server._handle_group(SimpleNamespace(
                content_type="application/json",
                json=AsyncMock(return_value=data),
                headers={"Origin": server.url.rstrip("/")},
            ))

        created = await post(action="create", sessions=["a", "b"], name="G", color="#79b8f3")
        assert created.status == 204
        assert set(server._session_group_ids) == {"a", "b"}
        assert len(set(server._session_group_ids.values())) == 1
        with pytest.raises(web.HTTPConflict):
            await post(action="move", sessions=["a", "c"])
        assert (await post(action="move", sessions=["a", "b"])).status == 204
        assert server._session_group_ids == {}

        close = AsyncMock(return_value=SimpleNamespace(
            close_response=SimpleNamespace(statuses=[iterm2.api_pb2.CloseResponse.OK] * 2)
        ))
        monkeypatch.setattr(iterm2.rpc, "async_close", close)
        with pytest.raises(web.HTTPConflict):
            await post(action="close", sessions=["a", "gone"])
        response = await post(action="close", sessions=["a", "c"])
        assert json.loads(response.text) == {"closed": 2, "total": 2}
        assert close.await_args.kwargs["sessions"] == ["a", "c"]
        await asyncio.gather(*server._detached_tasks)

    async def test_custom_groups_survive_monitor_restart(self, tmp_path: Path) -> None:
        sidebar = tmp_path / "sidebar.json"
        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
        server._load_sidebar(sidebar)
        rows = [{"id": i, "root_repo": "~/project"} for i in ("a", "b")]
        server._scan_sessions = AsyncMock(return_value=rows)
        await server._handle_sessions(None)

        for change in (
            {"action": "create", "sessions": ["a", "b"], "name": "Review", "color": "#79b8f3"},
            {"action": "reorder", "session": "b", "target": "session:a", "before": True},
        ):
            response = await server._handle_group(SimpleNamespace(
                content_type="application/json", json=AsyncMock(return_value=change),
            ))
            assert response.status == 204
        assert sidebar.stat().st_mode & 0o777 == 0o600
        await asyncio.gather(*server._detached_tasks)

        restarted = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
        restarted._load_sidebar(sidebar)
        restarted._sessions_by_id = {i: SimpleNamespace() for i in ("a", "b")}
        restarted._scan_sessions = AsyncMock(side_effect=[
            [rows[0], {"id": "b", "root_repo": ""}], rows,
        ])
        await restarted._handle_sessions(None)
        snapshot = json.loads((await restarted._handle_sessions(None, force=True)).text)
        displayed = [
            (r["group"]["name"], r["group"]["color"], r["group_position"]) for r in snapshot
        ]
        assert displayed == [
            ("Review", "#79b8f3", 1), ("Review", "#79b8f3", 0),
        ]
        await asyncio.gather(*restarted._detached_tasks)

    @pytest.mark.parametrize("native_tmux_window_id", [None, "-1"])
    async def test_group_pane_move_requires_native_confirmation(
        self, monkeypatch: pytest.MonkeyPatch, native_tmux_window_id: str | None,
    ) -> None:
        from aiohttp import web

        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
        server._scan_sessions = AsyncMock(return_value=[
            {"id": "source", "root_repo": "~/project"},
            {"id": "target", "root_repo": "~/project"},
            {"id": "peer", "root_repo": "~/project"},
        ])
        await server._handle_sessions(None)
        source = SimpleNamespace(session_id="source")
        target = SimpleNamespace(session_id="target")
        panes = {"source": source, "target": target, "peer": SimpleNamespace(session_id="peer")}
        tabs = {"source": "first", "target": "second", "peer": "third"}
        pane_order = list(panes)
        native_move = AsyncMock()

        def split_tree(tab_id):
            root = iterm2.api_pb2.SplitTreeNode(vertical=False)
            for session_id in pane_order:
                if tabs[session_id] == tab_id:
                    root.links.add().session.unique_identifier = session_id
            return root

        def find_tab(pane):
            tab_id = tabs[pane.session_id]
            root = iterm2.session.Splitter.from_node(split_tree(tab_id), None)
            return None, SimpleNamespace(
                tab_id=tab_id, tmux_window_id=native_tmux_window_id,
                root=root, sessions=root.sessions,
            )

        app = SimpleNamespace(
            get_session_by_id=lambda session_id, **_: panes.get(session_id),
            get_window_and_tab_for_session=find_tab,
            async_move_session=native_move,
        )
        monkeypatch.setattr(iterm2.app, "async_get_app", AsyncMock(return_value=app))

        async def list_sessions(_connection):
            layout = iterm2.api_pb2.ListSessionsResponse()
            window = layout.windows.add()
            for tab_id in sorted(set(tabs.values())):
                tab = window.tabs.add(tab_id=tab_id)
                tab.root.CopyFrom(split_tree(tab_id))
            return SimpleNamespace(list_sessions_response=layout)

        monkeypatch.setattr(iterm2.rpc, "async_list_sessions", list_sessions)

        async def post(origin: str | None = None, **data: Any) -> web.StreamResponse:
            return await server._handle_group(SimpleNamespace(
                content_type="application/json", json=AsyncMock(return_value=data),
                headers={"Origin": server.url.rstrip("/") if origin is None else origin},
            ))

        await post(action="create", sessions=["target", "peer"], name="G", color="#79b8f3")
        group = server._session_group_ids["target"]
        move = dict(action="move-pane", session="source", group=group)
        with pytest.raises(web.HTTPForbidden):
            await post(origin="https://example.com", **move)
        with pytest.raises(web.HTTPConflict) as ambiguous:
            await post(**move)
        assert "Drop onto a session card" in ambiguous.value.text
        native_move.assert_not_awaited()
        with pytest.raises(web.HTTPBadGateway):
            await post(destination="target", before=True, **move)
        assert "source" not in server._session_group_ids
        native_move.assert_awaited_once_with(source, target, split_vertically=False, before=False)

        async def move_session(pane, destination, *, split_vertically, before):
            assert not split_vertically
            tabs[pane.session_id] = tabs[destination.session_id]
            pane_order.remove(pane.session_id)
            index = pane_order.index(destination.session_id) + int(before)
            pane_order.insert(index, pane.session_id)

        native_move.side_effect = move_session
        tabs["peer"] = tabs["target"]
        assert json.loads((await post(**move)).text) == {"moved": True}
        assert server._session_group_ids["source"] == group
        native_move.assert_awaited_with(source, panes["peer"], split_vertically=False, before=True)
        assert server._sidebar_order()[("~/project", group)] == [
            "session:target", "session:peer", "session:source",
        ]
        above_target = {**move, "destination": "target", "before": True}
        assert json.loads((await post(**above_target)).text) == {"moved": True}
        assert server._sidebar_order()[("~/project", group)] == [
            "session:source", "session:target", "session:peer",
        ]
        assert json.loads((await post(**above_target)).text) == {"moved": False}
        assert native_move.await_count == 3
        await asyncio.gather(*server._detached_tasks)

    async def test_initial_failed_scan_reports_unavailable(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from aiohttp import web

        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
        monkeypatch.setattr(
            server, "_scan_sessions", AsyncMock(side_effect=RuntimeError("ps failed"))
        )
        with pytest.raises(web.HTTPServiceUnavailable):
            await server._handle_sessions(None)

    async def test_failed_pid_read_propagates_but_valid_missing_pid_does_not(self, monkeypatch):
        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
        rpc = AsyncMock(side_effect=RuntimeError("RPC failed"))
        monkeypatch.setattr(iterm2.rpc, "async_variable", rpc)
        with pytest.raises(RuntimeError, match="RPC failed"):
            await server._scan_session_variables("s")
        rpc.side_effect = None
        reply = iterm2.api_pb2.VariableResponse(values=["null"] * 4)
        rpc.return_value = SimpleNamespace(variable_response=reply)
        assert await server._scan_session_variables("s") == (None, None, None, None)
        reply.status = 1
        with pytest.raises(iterm2.rpc.RPCException):
            await server._scan_session_variables("s")

    async def test_failed_variable_batch_leaves_no_sibling_reads(self, monkeypatch):
        app = _App({"w1": True})
        app.terminal_windows[0].tabs = [_ScanTab([_ScanSession(10), _ScanSession(11)])]
        _patch_iterm(monkeypatch, app)
        server = AgentMonitorServer(connection=None)
        finished = asyncio.Event()

        async def read(sid):
            if sid == "s-10":
                raise RuntimeError("pane closed")
            try:
                await asyncio.sleep(0.01)
                return (11, None, None, None)
            finally:
                finished.set()

        monkeypatch.setattr(server, "_scan_session_variables", read)
        with pytest.raises(RuntimeError, match="pane closed"):
            await server._scan_sessions()
        assert finished.is_set()

    @pytest.mark.parametrize("agent_type", list(AgentType))
    async def test_foreground_status_can_start_a_turn_without_a_screen(
        self, monkeypatch: pytest.MonkeyPatch, agent_type: AgentType
    ) -> None:
        app = _App({"w1": True})
        app.terminal_windows[0].tabs = [_ScanTab([_ScanSession(10)])]
        _patch_iterm(monkeypatch, app)
        reply = iterm2.api_pb2.VariableResponse(values=["10", "null", "20", '"working"'])
        rpc = AsyncMock(return_value=SimpleNamespace(variable_response=reply))
        monkeypatch.setattr(iterm2.rpc, "async_variable", rpc)

        def detect(_pids):
            return [AgentInfo(agent_type, AgentState.IDLE, pid, 10) for pid in (20, 21)]

        monkeypatch.setattr("iterm_agents.server.detect_agents", detect)
        server = AgentMonitorServer(connection=None)
        server._screen_text = AsyncMock(return_value="idle composer")
        [row] = await server._scan_sessions()
        rpc.assert_awaited_once_with(None, "s-10", gets=["pid", "path", "jobPid", "status"])
        assert row["agent_pid"] == 20
        assert row["agent_state"] == "running"
        server._screen_text.assert_not_awaited()

        for job, status in [(99, "working"), (20, "background"), (None, None), (20, "done")]:
            reply.values[2:] = [json.dumps(job), json.dumps(status)]
            [row] = await server._scan_sessions()
            assert row["agent_state"] == "idle"

    async def test_codex_completion_uses_fresh_scans_shared_across_windows(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        clock = {"now": 10.0}
        monkeypatch.setattr(
            "iterm_agents.server.time", SimpleNamespace(monotonic=lambda: clock["now"])
        )
        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
        running = {"id": "s-1", "agent_type": "codex", "agent_state": "running"}
        idle = {**running, "agent_state": "idle"}
        scan = AsyncMock(side_effect=[[running], [idle], [running], [idle], [idle]])
        monkeypatch.setattr(server, "_scan_sessions", scan)

        async def states() -> list[str]:
            responses = await asyncio.gather(*(server._handle_sessions(None) for _ in range(3)))
            return [json.loads(response.text)[0]["agent_state"] for response in responses]

        assert await states() == ["running"] * 3
        clock["now"] = 11.0
        assert await states() == ["running"] * 3
        clock["now"] = 11.5
        assert await states() == ["running"] * 3
        assert scan.await_count == 2
        clock["now"] = 12.0
        assert await states() == ["running"] * 3
        clock["now"] = 13.0
        assert await states() == ["running"] * 3
        clock["now"] = 16.0
        assert await states() == ["awaiting_user"] * 3
        assert scan.await_count == 5

    async def test_codex_completes_with_invalid_bytes_in_pmset_output(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        clock = {"now": 10.0}
        monkeypatch.setattr(
            "iterm_agents.server.time", SimpleNamespace(monotonic=lambda: clock["now"])
        )
        monkeypatch.setattr(
            "iterm_agents.detector._build_process_table",
            lambda _pids: {
                10: ProcessInfo(pid=10, ppid=1, command="zsh"),
                20: ProcessInfo(pid=20, ppid=10, command="codex"),
            },
        )
        output = b'pid 411(WindowServer): named: "Trackpad \xe9"\n'
        run = subprocess.run

        def pmset(_args: object, **kwargs: Any) -> subprocess.CompletedProcess[str]:
            data = output
            if clock["now"] == 10.0:
                data = b'pid 20(codex): named: "Codex is running an active turn"\n'
            return run(
                [sys.executable, "-c", f"import sys; sys.stdout.buffer.write({data!r})"], **kwargs
            )

        monkeypatch.setattr("iterm_agents.detector.subprocess.run", pmset)
        monkeypatch.setattr("iterm_agents.detector.assertion_pids", Mock(side_effect=OSError))
        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
        session = SimpleNamespace(session_id="s-1", name="")
        server._screen_text = AsyncMock(
            return_value="\u203a Ask Codex to do anything\n? for shortcuts"
        )

        async def scan() -> list[SessionRow]:
            [agent] = await asyncio.to_thread(detect_agents, {10})
            row = await server._session_row(10, session, "", agent, False, None)
            return [row]

        monkeypatch.setattr(server, "_scan_sessions", scan)
        for now, expected in ((10.0, "running"), (11.0, "running"), (14.0, "awaiting_user")):
            clock["now"] = now
            response = await server._handle_sessions(None)
            assert json.loads(response.text)[0]["agent_state"] == expected

    async def test_failed_scan_keeps_running_and_resets_confirmation(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        clock = {"now": 10.0}
        monkeypatch.setattr(
            "iterm_agents.server.time", SimpleNamespace(monotonic=lambda: clock["now"])
        )
        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
        running = {"id": "s-1", "agent_type": "codex", "agent_state": "running"}
        idle = {**running, "agent_state": "idle"}
        scan = AsyncMock(side_effect=[[running], [idle], RuntimeError("ps failed"), [idle], [idle]])
        monkeypatch.setattr(server, "_scan_sessions", scan)
        for now, expected in (
            (10, "running"),
            (11, "running"),
            (14, "running"),
            (15, "running"),
            (18, "awaiting_user"),
        ):
            clock["now"] = float(now)
            response = await server._handle_sessions(None)
            assert json.loads(response.text)[0]["agent_state"] == expected

    @pytest.mark.parametrize("agent_type", list(AgentType))
    @pytest.mark.parametrize("screen", [None, "  \n  "])
    async def test_missing_screen_cannot_finish_a_turn(
        self, agent_type: AgentType, screen: str | None
    ) -> None:
        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
        session = _ScanSession(10)
        agent = AgentInfo(agent_type, AgentState.RUNNING, 20, 10)
        running = await server._session_row(10, session, "", agent, False, None)
        server._session_state.apply([running])
        agent.state = AgentState.IDLE
        server._screen_text = AsyncMock(return_value=screen)
        row = await server._session_row(10, session, "", agent, False, None)
        assert row["agent_state"] == "unknown"
        assert server._session_state.apply([row])[0]["agent_state"] == "running"

    @pytest.mark.parametrize(
        ("agent_type", "active_screens", "idle"),
        [
            (
                AgentType.AGY,
                (
                    "⣯  Generating...\n──────\n> \n──────\nesc to cancel    Gemini 4 Neon · high",
                    "▸ Follow-up (alt+m to send immediately)\n──────\n> \n──────\n"
                    "  Press up to edit queued messages    auto · Gemini 4 Neon · high\n   \n",
                ),
                "──────\n>\n──────\n? for shortcuts    Gemini 4 Neon · high",
            ),
            (
                AgentType.QODERCN,
                (" ⠴ Thinking... (esc to cancel, 5s)\n──────\n * Type your message",),
                " ? for shortcuts\n──────\n * Type your message",
            ),
        ],
    )
    async def test_screen_turn_completion(
        self, agent_type: AgentType, active_screens: tuple[str, ...], idle: str
    ) -> None:
        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
        session = _Session("")
        session.name = agent_type.value
        agent = AgentInfo(agent_type, AgentState.IDLE, 20, 10)
        for screen in active_screens:
            session._text = screen
            row = await server._session_row(10, session, "", agent, False, None)
            assert row["agent_type"] == agent_type.value
            [row] = server._session_state.apply([row])
            assert row["agent_state"] == "running"
        session._text = idle
        row = await server._session_row(10, session, "", agent, False, None)
        [row] = server._session_state.apply([row])
        assert row["agent_state"] == "awaiting_user"

    async def test_claude_screen_fallback_and_failed_read(self) -> None:
        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
        session = _Session(
            "✻\0Symbioting… (3m 14s · ↓ 3.4k tokens)\n"
            "\0\0└ Tip: Use /btw\n──────\n\0\u276f \n──────\n"
            "\0\0⏵⏵ bypass permissions on"
        )
        session.name = "Claude"
        agent = AgentInfo(AgentType.CLAUDE, AgentState.IDLE, 20, 10)
        server._session_state.apply(
            [
                {
                    "id": session.session_id,
                    "agent_type": "claude",
                    "agent_pid": 20,
                    "agent_state": "running",
                }
            ]
        )
        row = await server._session_row(10, session, "", agent, False, None)
        assert row["agent_state"] == "running"

        session._text = "✻ Crunched for 25s · done 12:51\n──────\n\u276f \n──────"
        row = await server._session_row(10, session, "", agent, False, None)
        assert row["agent_state"] == "idle"

        server._screen_text = AsyncMock(return_value=None)
        server._session_state.apply([{**row, "agent_state": "running"}])
        row = await server._session_row(10, session, "", agent, False, None)
        assert row["agent_state"] == "unknown"
        assert server._session_state.apply([row])[0]["agent_state"] == "running"

        agent.state = AgentState.RUNNING
        row = await server._session_row(10, session, "", agent, False, None)
        assert row["agent_state"] == "running"

    @pytest.mark.parametrize("state", [AgentState.IDLE, AgentState.RUNNING])
    async def test_claude_steady_scans_skip_screen_requests(self, state: AgentState) -> None:
        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
        server._screen_text = AsyncMock(return_value="")
        sessions = [_ScanSession(index + 10) for index in range(18)]
        for _ in range(2):
            rows = []
            for index, session in enumerate(sessions):
                agent = AgentInfo(AgentType.CLAUDE, state, index + 20, index + 10)
                row = await server._session_row(index + 10, session, "", agent, False, None)
                assert row["agent_state"] == state.value
                rows.append(row)
            server._session_state.apply(rows)
        server._screen_text.assert_not_awaited()

    async def test_claude_completion_is_checked_once_and_new_pid_skips_check(self) -> None:
        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
        server._screen_text = AsyncMock(return_value="──────\n\u276f \n──────")
        session = _Session("")
        session.name = "Claude"
        agent = AgentInfo(AgentType.CLAUDE, AgentState.RUNNING, 20, 10)
        running = await server._session_row(10, session, "", agent, False, None)
        server._session_state.apply([running])
        agent.state = AgentState.IDLE
        idle = await server._session_row(10, session, "", agent, False, None)
        assert idle["agent_state"] == "idle"
        server._session_state.apply([idle])
        await server._session_row(10, session, "", agent, False, None)
        server._screen_text.assert_awaited_once()

        server._session_state.apply([running])
        agent.pid = 21
        idle = await server._session_row(10, session, "", agent, False, None)
        assert idle["agent_state"] == "idle"
        server._screen_text.assert_awaited_once()

    async def test_codex_screen_hint_can_override_failed_assertion_read(self) -> None:
        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
        session = _Session(
            "Working (1s • esc to interrupt)\n\u203a Ask a question\n? for shortcuts"
        )
        assert await server._screen_hint_state(session, AgentType.CODEX, "unknown") == "running"
        assert (
            await server._screen_hint_state(
                _Session("\u203a Ask a question"), AgentType.CODEX, "unknown"
            )
            == "unknown"
        )

    def test_url_uses_default_host_and_current_port(self) -> None:
        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
        server.port = 50123

        assert server.host == DEFAULT_HOST
        assert server.url == "http://127.0.0.1:50123/"

    async def test_frozen_footer_returns_to_idle(self, monkeypatch: pytest.MonkeyPatch) -> None:
        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
        clock = {"now": 0.0}
        monkeypatch.setattr("iterm_agents.server.time.monotonic", lambda: clock["now"])
        session = _Session(_FROZEN_FOOTER)
        agent = AgentInfo(AgentType.CURSOR, AgentState.IDLE, 20, 10)

        assert await server._cursor_state_from_screen(session, agent) == "running"
        clock["now"] = 10.0
        assert await server._cursor_state_from_screen(session, agent) == "running"
        clock["now"] = 31.0
        assert await server._cursor_state_from_screen(session, agent) == "idle"
        agent.pid = 21
        assert await server._cursor_state_from_screen(session, agent) == "running"

    async def test_devin_interrupt_hint_is_running(self) -> None:
        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
        running = "\n".join(
            [
                "  ⠀⠸ Running tools · 2m 28s (esc twice to interrupt)",
                "  ─────────────────────────── (bypass permissions on) ─",
                "  ❭ Guide Devin while it works",
                "  ───────────────────────────────────────────────",
                "  SWE-2 Max                       Context: 89k / 262k tokens (34%)",
            ]
        )
        idle = "\n".join(
            [
                "  ─────────────────────────── (bypass permissions on) ─",
                "  ❭ Ask Devin to build features, fix bugs, or work on your code",
                "  ───────────────────────────────────────────────",
                "  SWE-2 Max                       Context: 89k / 262k tokens (34%)",
            ]
        )

        assert (
            await server._screen_hint_state(_Session(running), AgentType.DEVIN, "idle")
            == "running"
        )
        assert (
            await server._screen_hint_state(_Session(idle), AgentType.DEVIN, "idle")
            == "idle"
        )

    async def test_codex_interrupt_hint_is_running(self) -> None:
        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
        running = "\n".join(
            [
                "  • Working (4m 34s • esc to interrupt)",
                "    └ Tip: Press ⌃r to search previously entered prompts.",
                "  \u203a Ask Codex to do anything",
                "  GPT-6.1-Sol high · ~/repo · Thread title",
            ]
        )
        idle = "\n".join(
            [
                "  \u203a Ask Codex to do anything",
                "  GPT-6.1-Sol high · ~/repo · Thread title",
                "  ? for shortcuts",
            ]
        )

        assert (
            await server._screen_hint_state(_Session(running), AgentType.CODEX, "idle")
            == "running"
        )
        assert (
            await server._screen_hint_state(_Session(idle), AgentType.CODEX, "idle")
            == "idle"
        )

    async def test_kimi_busy_label_is_running(self) -> None:
        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
        running = "\n".join(
            [
                "  001 [⣿⣦⣀⣀⣀⣀⣀⣀] Let me write the first reque…",
                "  🌗 Working…  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━",
                "   ──────────────────────────────────────────────",
                "    Todo",
                "    ● 写 43 条回复 —— 6 …",
                "    … +1 more (1 done) · ctrl+t to expand",
                "  ╭────────────────────────────────────────────╮",
                "  │ >                                          │",
                "  ╰────────────────────────────────────────────╯",
                "  Ask When Needed swarm  K2.8 Preview thinking:…",
            ]
        )
        idle = "\n".join(
            [
                "  ╭────────────────────────────────────────────╮",
                "  │ >                                          │",
                "  ╰────────────────────────────────────────────╯",
                "  Ask When Needed K3 thinking: max",
            ]
        )

        assert (
            await server._screen_hint_state(_Session(running), AgentType.KIMI, "idle")
            == "running"
        )
        assert (
            await server._screen_hint_state(_Session(idle), AgentType.KIMI, "idle")
            == "idle"
        )

    async def test_toolbelt_shown_in_every_window(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # w1 is key and already showing; w2 and w3 are hidden.
        app = _App({"w1": True, "w2": False, "w3": False})
        _patch_iterm(monkeypatch, app)
        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]

        ensured = await server._ensure_toolbelts_visible({"w1", "w2", "w3"})

        assert ensured == {"w1", "w2", "w3"}
        assert app.shown == {"w1": True, "w2": True, "w3": True}
        # Non-key windows were made key, toggled, and focus was restored.
        assert app.activations == ["w2", "w3", "w1"]

    async def test_toolbelt_already_shown_skips_toggle(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        app = _App({"w1": True, "w2": True})
        _patch_iterm(monkeypatch, app)
        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]

        ensured = await server._ensure_toolbelts_visible({"w1", "w2"})

        assert ensured == {"w1", "w2"}
        assert app.shown == {"w1": True, "w2": True}

    async def test_toolbelt_disabled_menu_stays_hidden(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # iTerm2 in the background: don't activate or toggle anything.
        app = _App({"w1": False, "w2": False}, enabled=False)
        _patch_iterm(monkeypatch, app)
        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]

        ensured = await server._ensure_toolbelts_visible({"w1", "w2"})

        assert ensured == set()
        assert app.activations == []
        assert app.shown == {"w1": False, "w2": False}

    async def test_toolbelt_window_that_cannot_take_key_is_skipped(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        app = _App({"w1": True, "w2": False, "w3": False})
        for window in app.terminal_windows:
            if window.window_id == "w2":
                window._becomes_key = False
        _patch_iterm(monkeypatch, app)
        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]

        ensured = await server._ensure_toolbelts_visible({"w2", "w3"})

        # w2 could not become key, so its menu item was never hit; w3 got it.
        assert ensured == {"w3"}
        assert app.shown == {"w1": True, "w2": False, "w3": True}
        assert app.activations == ["w2", "w3", "w1"]

    async def test_scan_ensures_new_windows_once(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        app = _App({"w1": False})
        app.terminal_windows[0].tabs = [_ScanTab([_ScanSession(11)])]
        _patch_iterm(monkeypatch, app)
        monkeypatch.setattr("iterm_agents.server.detect_agents", lambda _pids: [])
        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
        calls: list[set[str]] = []

        async def fake_ensure(window_ids: set[str], *, activate_windows: bool = True) -> set[str]:
            assert not activate_windows
            calls.append(set(window_ids))
            return set(window_ids)

        monkeypatch.setattr(server, "_ensure_toolbelts_visible", fake_ensure)

        await server._scan_sessions()
        assert calls == [{"w1"}]

        # Already-ensured windows are not requested again.
        await server._scan_sessions()
        assert calls == [{"w1"}]

        # A window opened later is requested once.
        window = _ToolbeltWindow("w2", app)
        window.tabs = [_ScanTab([_ScanSession(22)])]
        app.terminal_windows.append(window)
        app.current_terminal_window_id = "w2"
        await server._scan_sessions()
        assert calls == [{"w1"}, {"w2"}]

    async def test_scan_does_not_activate_pending_background_windows(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        app = _App({"w1": True, "w2": False})
        _patch_iterm(monkeypatch, app)
        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
        server._toolbelt_ready_windows = {"w1"}
        for _ in range(3):
            await server._scan_sessions()
        assert app.activations == [], "Periodic scans must not steal or restore window focus"
        assert not app.shown["w2"]
        app.current_terminal_window_id = "w2"
        await server._scan_sessions()
        assert app.shown["w2"], "The new window's toolbelt opens when the user activates it"
        assert app.activations == []
        assert server._toolbelt_ready_windows == {"w1", "w2"}

    async def test_scan_marks_each_windows_active_session(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        app = _App({"w1": False})
        app.terminal_windows[0].tabs = [
            _ScanTab([_ScanSession(11), _ScanSession(22)], active_session_id="s-22")
        ]
        other = _ToolbeltWindow("w2", app)
        other.tabs = [_ScanTab([_ScanSession(33)], active_session_id="s-33")]
        app.terminal_windows.append(other)
        _patch_iterm(monkeypatch, app)
        monkeypatch.setattr("iterm_agents.server.detect_agents", lambda _pids: [])
        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]

        rows = await server._scan_sessions()

        focused = {row["id"]: row["focused"] for row in rows}
        assert focused == {"s-11": False, "s-22": True, "s-33": True}
        assert server._focused_by_window == {"w1": "s-22", "w2": "s-33"}
        assert [row["window_id"] for row in rows] == ["w1", "w1", "w2"]

    async def test_each_panel_only_receives_its_own_sessions_and_focus(self) -> None:
        server = AgentMonitorServer(connection=None)
        rows = [
            {"id": "a", "window_id": "w1", "focused": True},
            {"id": "b", "window_id": "w1", "focused": False},
            {"id": "c", "window_id": "w2", "focused": True},
        ]
        server._focused_by_window = {"w1": "a", "w2": "c"}
        server._scan_sessions = AsyncMock(return_value=rows)

        async def panel(owner):
            response = await server._handle_sessions(SimpleNamespace(query={"window": owner}))
            return {r["id"]: r["focused"] for r in json.loads(response.text)}

        assert await panel("w1") == {"a": True, "b": False}
        assert await panel("w2") == {"c": True}
        assert await panel("missing") == {}
        assert await panel("") == {"a": False, "b": False, "c": False}
        assert [row["focused"] for row in rows] == [True, False, True]
        server._scan_sessions.assert_awaited_once()
        rows[1] = {**rows[1], "window_id": "w2"}
        await server._refresh_sessions(force=True)
        assert await panel("w1") == {"a": True}
        assert await panel("w2") == {"b": False, "c": True}
        await asyncio.gather(*server._detached_tasks)

    async def test_done_marks_are_cleared_only_in_the_owning_window(self) -> None:
        from aiohttp import web

        server = AgentMonitorServer(connection=None)
        rows = [
            {"id": i, "window_id": w, "agent_type": "claude", "agent_state": "running"}
            for i, w in (("a", "w1"), ("b", "w1"), ("c", "w2"))
        ]
        server._scan_sessions = AsyncMock(return_value=rows)
        await server._refresh_sessions(force=True)
        server._scan_sessions.return_value = [{**row, "agent_state": "idle"} for row in rows]
        await server._refresh_sessions(force=True)
        assert all(row["awaiting_user"] for row in server._published)
        with pytest.raises(web.HTTPBadRequest):
            await server._handle_clear(SimpleNamespace(query={}))
        with pytest.raises(web.HTTPConflict):
            await server._handle_clear(SimpleNamespace(query={"window": "w1", "session": "c"}))
        await server._handle_clear(SimpleNamespace(query={"window": "w1"}))
        assert [r["id"] for r in server._published if r["awaiting_user"]] == ["c"]
        await asyncio.gather(*server._detached_tasks)

    async def test_split_group_actions_stay_local(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from aiohttp import web

        server = AgentMonitorServer(connection=None)
        server._scan_sessions = AsyncMock(return_value=[
            {"id": i, "window_id": w, "root_repo": "~/project"}
            for i, w in (("a", "w1"), ("b", "w2"), ("c", "w1"), ("d", "w2"))
        ])
        await server._refresh_sessions(force=True)

        async def post(action, **data):
            return await server._handle_group(SimpleNamespace(
                content_type="application/json", headers={"Origin": server.url.rstrip("/")},
                json=AsyncMock(return_value={"action": action, **data}),
            ))

        await post("create", sessions=["a", "b"], name="Review", color="#79b8f3")
        group = server._session_group_ids["a"]
        close = AsyncMock(return_value=SimpleNamespace(
            close_response=SimpleNamespace(statuses=[iterm2.api_pb2.CloseResponse.USER_DECLINED])
        ))
        monkeypatch.setattr(iterm2.rpc, "async_close", close)
        with pytest.raises(web.HTTPConflict):
            await post("close", window="w1", group=group, sessions=["a", "b"])
        with pytest.raises(web.HTTPConflict):
            await post("close", window="w1", sessions=["b"])
        with pytest.raises(web.HTTPConflict):
            await post("reorder", window="w1", group=group, target="session:d", before=True)
        with pytest.raises(web.HTTPNotFound):
            await post("move", window="w1", sessions=["d"], group=group)
        app = _App({"w1": True, "w2": True})
        tab = _ScanTab([SimpleNamespace(session_id="a")])
        server._iterm_app = app
        app.terminal_windows[1].tabs.append(tab)
        with pytest.raises(web.HTTPConflict):
            await post("close", window="w1", group=group, sessions=["a"])
        with pytest.raises(web.HTTPConflict):
            await server._handle_focus(SimpleNamespace(query={"window": "w1", "session": "a"}))
        close.assert_not_awaited()
        app.terminal_windows[0].tabs.append(app.terminal_windows[1].tabs.pop())
        await post("close", window="w1", group=group, sessions=["a"])
        close.assert_awaited_once_with(None, sessions=["a"], force=False)
        await asyncio.gather(*server._detached_tasks)
        await post("rename", window="w1", group=group, name="Local")
        local = server._session_group_ids["a"]
        assert server._groups[local]["name"] == "Local"
        assert server._groups[group]["name"] == "Review"
        await post("ungroup", window="w1", group=local)
        assert server._session_group_ids == {"b": group}
        await asyncio.gather(*server._detached_tasks)

    async def test_panel_binding_refreshes_the_current_window_without_activating_it(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        app = _App({"w1": True, "w2": True})
        _patch_iterm(monkeypatch, app)

        async def refresh() -> None:
            app.current_terminal_window_id = "w2"

        monkeypatch.setattr(app, "async_refresh_focus", refresh)
        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
        response = await server._handle_panel_window(SimpleNamespace(query={}))
        assert json.loads(response.text) == {"window_id": "w2"}
        assert app.activations == []
        # A warm sidebar still validates current ownership but needs no
        # session hierarchy refresh, even across repeated activations.
        reads = AsyncMock(return_value=app)
        monkeypatch.setattr("iterm_agents.server.iterm2.app.async_get_app", reads)
        for _ in range(10):
            response = await server._handle_panel_window(SimpleNamespace(query={}))
            assert json.loads(response.text) == {"window_id": "w2"}
        reads.assert_not_awaited()

    async def test_closing_a_window_prunes_its_focus_state(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        app = _App({"w1": True, "w2": True})
        for index, window in enumerate(app.terminal_windows, 1):
            session = _ScanSession(index)
            window.tabs = [_ScanTab([session], active_session_id=session.session_id)]
        _patch_iterm(monkeypatch, app)
        monkeypatch.setattr("iterm_agents.server.detect_agents", lambda _pids: [])
        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
        await server._scan_sessions()
        app.terminal_windows.pop()
        await server._scan_sessions()
        assert server._focused_by_window == {"w1": "s-1"}
        assert server._session_window_ids == {"s-1": "w1"}
        assert set(server._tab_window_ids.values()) == {"w1"}
        assert set(server._session_tab_ids) == {"s-1"}
        assert set(server._selected_tabs_by_window) == {"w1"}

    async def test_focus_events_are_scoped_and_closed_window_is_cleared(self) -> None:
        from aiohttp import web

        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
        clients = [web.StreamResponse() for _ in range(3)]
        for client, window_id in zip(clients, ("w1", "w2", "closed"), strict=True):
            client.write = AsyncMock()
            server._sse_clients.add(client)
            server._sse_window_ids[client] = window_id
        server._focused_by_window = {"w1": "s-1", "w2": "s-2"}
        await server._broadcast_focus()
        for client, window_id, focused in zip(
            clients, ("w1", "w2", "closed"), (["s-1"], ["s-2"], []), strict=True
        ):
            client.write.assert_awaited_once()
            event = client.write.call_args.args[0].decode()
            payload = json.loads(event.split("data: ", 1)[1])
            assert payload == {"window_id": window_id, "focused": focused}
        for client in clients:
            client.write.reset_mock()
        await server._broadcast_sse("focus-search", window_id="w1")
        clients[0].write.assert_awaited_once()
        clients[1].write.assert_not_awaited()
        clients[2].write.assert_not_awaited()

    async def test_scan_shares_git_results_and_refreshes_expired_paths(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        app = _App({"w1": True})
        app.terminal_windows[0].tabs = [
            _ScanTab(
                [
                    _ScanSession(11, "/repo-a"),
                    _ScanSession(22, "/repo-a"),
                    _ScanSession(33, "/repo-b"),
                    _ScanSession(44),
                ]
            )
        ]
        _patch_iterm(monkeypatch, app)
        monkeypatch.setattr("iterm_agents.server.detect_agents", lambda _pids: [])
        calls: list[str] = []
        branch = "main"

        def fake_git(path: str) -> GitInfo:
            calls.append(path)
            return GitInfo(repo=path[1:], branch=branch, root_repo=path)

        monkeypatch.setattr("iterm_agents.server.get_git_info", fake_git)
        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
        server._toolbelt_ready_windows = {"w1"}

        rows = await server._scan_sessions()
        assert sorted(calls) == ["/repo-a", "/repo-b"]
        assert [r["repo"] for r in rows] == ["repo-a", "repo-a", "repo-b", ""]
        assert [r["branch"] for r in rows] == ["main", "main", "main", ""]

        await server._scan_sessions()
        assert len(calls) == 2
        branch = "feature"
        server._git_cache = {path: (0.0, info) for path, (_, info) in server._git_cache.items()}
        rows = await server._scan_sessions()
        assert sorted(calls) == ["/repo-a", "/repo-a", "/repo-b", "/repo-b"]
        assert [r["branch"] for r in rows] == ["feature", "feature", "feature", ""]

    def test_patch_focused_session_moves_the_marker(self) -> None:
        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
        server._sessions_by_id = {"s-1": object(), "s-2": object()}  # type: ignore[dict-item]
        server._session_window_ids = {"s-1": "w1", "s-2": "w1", "other": "w2"}
        server._focused_by_window = {"w1": "s-1", "w2": "other"}
        server._scan_cache = (1.0, [{"id": "s-1"}, {"id": "s-2"}, {"id": "other"}])

        assert server._patch_focused_session("s-2")

        assert server._focused_by_window == {"w1": "s-2", "w2": "other"}
        assert [row["focused"] for row in server._scan_cache[1]] == [False, True, True]

    def test_patch_focused_session_unknown_id_defers(self) -> None:
        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]

        assert not server._patch_focused_session("ghost")

    async def test_rapid_focus_requests_coalesce_to_latest_without_overlapping(self) -> None:
        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
        starts: list[str] = []
        active = [0]
        max_active = [0]
        sessions = {
            session_id: _BlockingActivateSession(session_id, starts, active, max_active)
            for session_id in ("s-1", "s-2", "s-3")
        }
        server._sessions_by_id = sessions  # type: ignore[assignment]
        server._session_window_ids = {session_id: "w1" for session_id in sessions}
        server._scan_cache = (
            1.0,
            [{"id": session_id, "focused": False} for session_id in sessions],
        )

        # HTTP handlers must acknowledge clicks immediately; one worker owns
        # iTerm's activation RPC and drops intermediate targets while busy.
        await asyncio.wait_for(
            server._handle_focus(_FocusRequest("s-1")),  # type: ignore[arg-type]
            timeout=1,
        )
        await asyncio.wait_for(sessions["s-1"].started.wait(), timeout=1)
        await asyncio.wait_for(
            server._handle_focus(_FocusRequest("s-2")),  # type: ignore[arg-type]
            timeout=1,
        )
        await asyncio.wait_for(
            server._handle_focus(_FocusRequest("s-3")),  # type: ignore[arg-type]
            timeout=1,
        )

        assert starts == ["s-1"]
        assert max_active == [1]

        sessions["s-1"].release.set()
        await asyncio.wait_for(sessions["s-3"].started.wait(), timeout=1)
        assert starts == ["s-1", "s-3"]
        assert not sessions["s-2"].started.is_set()
        assert max_active == [1]

        sessions["s-3"].release.set()
        assert server._focus_worker_task is not None
        await asyncio.wait_for(server._focus_worker_task, timeout=1)
        assert server._focused_by_window == {"w1": "s-3"}

    async def test_focus_is_not_queued_behind_the_whole_session_scan(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls: list[str] = []
        scan_saturated = asyncio.Event()
        release_scan = asyncio.Event()
        focus_started = asyncio.Event()
        sessions = [
            _GatedScanSession(
                pid,
                calls,
                scan_saturated,
                release_scan,
                focus_started,
            )
            for pid in range(20)
        ]
        app = _App({"w1": True})
        app.terminal_windows[0].tabs = [_ScanTab(sessions)]
        _patch_iterm(monkeypatch, app)
        monkeypatch.setattr("iterm_agents.server.detect_agents", lambda _pids: [])
        server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
        server._toolbelt_ready_windows = {"w1"}

        scan_task = asyncio.create_task(server._scan_sessions())
        await asyncio.wait_for(scan_saturated.wait(), timeout=1)
        await asyncio.sleep(0)
        await server._handle_focus(  # type: ignore[arg-type]
            _FocusRequest(sessions[-1].session_id)
        )
        await asyncio.wait_for(focus_started.wait(), timeout=1)

        assert calls.index("focus") <= 4

        release_scan.set()
        await asyncio.wait_for(scan_task, timeout=1)


async def test_timed_out_process_read_is_not_duplicated_or_published(monkeypatch):
    server = AgentMonitorServer(connection=None)
    app = _App({"w1": True})
    app.terminal_windows[0].tabs = [_ScanTab([_ScanSession(10)])]
    _patch_iterm(monkeypatch, app)
    loop = asyncio.get_running_loop()
    started, release = asyncio.Event(), threading.Event()
    calls = 0

    def detect(pids):
        nonlocal calls
        calls += 1
        if calls == 1:
            loop.call_soon_threadsafe(started.set)
            assert release.wait(3)
            return [AgentInfo(AgentType.CODEX, AgentState.RUNNING, 20, 10)]
        return []

    monkeypatch.setattr("iterm_agents.server.detect_agents", detect)
    scan = asyncio.create_task(server._scan_sessions())
    try:
        await asyncio.wait_for(started.wait(), 1)
        scan.cancel()
        with pytest.raises(asyncio.CancelledError):
            await scan
        with pytest.raises(asyncio.TimeoutError):
            await server._scan_sessions()
        assert calls == 1
    finally:
        release.set()
    await asyncio.wait_for(server._process_task, 1)
    [row] = await server._scan_sessions()
    assert calls == 2
    assert row["agent_type"] == ""


async def test_scan_timeout_preserves_snapshot_and_allows_next_scan(monkeypatch):
    server = AgentMonitorServer(connection=None)
    server._SCAN_TIMEOUT = 0.01
    server._scan_cache = (1.0, [{"id": "previous"}])

    async def hanging_scan(connection):
        await asyncio.Event().wait()

    monkeypatch.setattr("iterm_agents.server.iterm2.app.async_get_app", hanging_scan)
    response = await asyncio.wait_for(server._handle_sessions(None), 0.2)
    assert server._counts["scan_failures_layout"] == 1
    assert server._scan_stage is None
    assert json.loads(response.text)[0]["id"] == "previous"
    assert response.headers["X-Agents-Stale"] == "1"
    assert not server._scan_lock.locked()
    monkeypatch.setattr(server, "_scan_sessions", AsyncMock(return_value=[{"id": "new"}]))
    response = await server._handle_sessions(None)
    assert json.loads(response.text)[0]["id"] == "new"
    assert response.headers["X-Agents-Stale"] == "0"


async def test_supervisor_restarts_failed_monitor_and_cancels_cleanly():
    server = AgentMonitorServer(connection=None)
    server._MONITOR_RETRY_DELAY = 0.001
    recovered = asyncio.Event()
    attempts = 0

    async def monitor():
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("temporary disconnect")
        recovered.set()
        await asyncio.Event().wait()

    task = asyncio.create_task(server._supervise_monitor("test", monitor))
    try:
        await asyncio.wait_for(recovered.wait(), 0.2)
        assert attempts == 2
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert attempts == 2
