"""Web server and iTerm2 integration for the agent monitor."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import shlex
import time
import weakref
from collections import Counter, deque
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path
from typing import Any, TypedDict
from urllib.parse import urlencode
from uuid import uuid4

import iterm2
import iterm2.api_pb2
import iterm2.app
import iterm2.capabilities
import iterm2.connection
import iterm2.focus
import iterm2.keyboard
import iterm2.mainmenu
import iterm2.rpc
import iterm2.session
import iterm2.tool
import iterm2.window
from aiohttp import web
from iterm2.prompt import PromptState, async_get_last_prompt

from iterm_agents.detector import detect_agents
from iterm_agents.git_info import get_git_info
from iterm_agents.layout_dialog import LAYOUT_DIALOG_HTML, show_layout_dialog
from iterm_agents.layouts import (
    Conversation,
    GroupLayout,
    Layout,
    LayoutError,
    Pane,
    WindowLayout,
    capture_exit,
    capture_tree,
    layout_path,
    layout_windows,
    load_history,
    pane_profile,
    parse_resume_hint,
    restore_tabs,
    resume_command,
    resume_in_pane,
    save_layout,
    select_panes,
    visible_frame,
    visible_screens,
    window_panes,
    write_json,
)
from iterm_agents.models import AgentInfo, AgentState, AgentType, GitInfo, SessionGroup, SessionRow
from iterm_agents.processes import codex_session_id, foreground_arguments
from iterm_agents.recovery import register_panel, register_reload_menu
from iterm_agents.screen_signals import (
    cursor_activity_signature,
    cursor_turn_is_live,
    resume_ready,
    screen_shows_active_turn,
)
from iterm_agents.session_state import SessionStateTracker
from iterm_agents.ui import AGENT_MONITOR_HTML

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 0

_SHOW_TOOLBELT_ID = iterm2.mainmenu.MainMenu.Toolbelt.SHOW_TOOLBELT.value.identifier
_HOME_DIR = os.path.expanduser("~")


class SidebarState(TypedDict):
    groups: dict[str, SessionGroup]
    memberships: dict[str, str]
    order: list[tuple[str, str, list[str]]]


def _resolve_bound_port(addresses: list[object]) -> int:
    """The single port the site bound to; rejects ambiguous runner state."""
    ports = {
        address[1]
        for address in addresses
        if isinstance(address, tuple) and len(address) >= 2 and isinstance(address[1], int)
    }
    if not ports:
        raise RuntimeError("iterm_agents: failed to determine bound port")
    if len(ports) != 1:
        raise RuntimeError(f"iterm_agents: multiple bound ports detected: {sorted(ports)}")
    return ports.pop()


async def _session_variable(session: iterm2.session.Session, name: str) -> object:
    """Fetch one session variable, or None when the read fails."""
    try:
        return await session.async_get_variable(name)
    except Exception:
        return None


def _panes_are_stacked(root: iterm2.session.Splitter, above_id: str, below_id: str) -> bool:
    children = root.children
    if not root.vertical and any(
        isinstance(above, iterm2.session.Session)
        and above.session_id == above_id
        and isinstance(below, iterm2.session.Session)
        and below.session_id == below_id
        for above, below in pairwise(children)
    ):
        return True
    return any(
        _panes_are_stacked(child, above_id, below_id)
        for child in children
        if isinstance(child, iterm2.session.Splitter)
    )


@dataclass
class ResumeQueue:
    window: str
    total: int
    id: str = field(default_factory=lambda: uuid4().hex)
    gate: asyncio.Event = field(default_factory=asyncio.Event)
    index: int = 0
    agent: str = ""
    session_id: str = ""
    issue: str = ""
    stopped: bool = False
    destinations: dict[str, str] = field(default_factory=dict)

    @property
    def target(self) -> str:
        return self.destinations.get(self.session_id, self.window)

    def status(self) -> str:
        return json.dumps(
            {
                "id": self.id,
                "index": self.index,
                "total": self.total,
                "agent": self.agent,
                "session": self.session_id,
                "target": self.target,
                "paused": not self.gate.is_set(),
                "issue": self.issue,
            }
        )


class AgentMonitorServer:
    """Coordinate panel requests, session scans, and iTerm2 focus events.

    Shared state belongs to the iTerm2 event loop. Blocking process and Git
    reads run in worker threads and return values without mutating it.
    Scans are serialized, but focus events can patch the layout while a
    scan awaits RPCs; the focus epoch prevents older snapshots winning.
    """

    _SCAN_CACHE_TTL = 0.9
    _SCAN_RPC_CONCURRENCY = 4
    _GIT_CACHE_TTL = 5.0
    _GIT_BUDGET = 0.2
    _FOCUS_TIMEOUT = 2.0
    _SCAN_TIMEOUT = 6.0
    _MONITOR_RETRY_DELAY = 1.0
    _STALE_AFTER = 15.0
    _HEALTH_INTERVAL = 15.0
    _PANEL_TIMEOUT = 60.0
    _RECOVERY_COOLDOWN = 300.0

    def __init__(
        self,
        connection: iterm2.connection.Connection,
        port: int = DEFAULT_PORT,
        host: str = DEFAULT_HOST,
    ) -> None:
        """Store config and scan state; nothing connects until start()."""
        self.connection = connection
        self.host = host
        self.port = port
        # SSE and WebSocket panels share routing and window ownership.
        self._sse_clients: weakref.WeakSet[web.StreamResponse] = weakref.WeakSet()
        self._sse_window_ids: weakref.WeakKeyDictionary[web.StreamResponse, str] = (
            weakref.WeakKeyDictionary()
        )
        self._sse_focus_ids: weakref.WeakKeyDictionary[web.StreamResponse, str] = (
            weakref.WeakKeyDictionary()
        )
        self._sending_focus: set[web.StreamResponse] = set()
        # Keep observations separate so acknowledgements can update the shared display rows.
        self._session_state = SessionStateTracker()
        self._groups: dict[str, SessionGroup] = {}
        self._session_group_ids: dict[str, str] = {}
        self._item_order: dict[tuple[str, str], list[str]] = {}
        self._sidebar_path: Path | None = None
        self._closing_sessions: set[str] = set()
        self._moving_group_pane = False
        self._layout_lock = asyncio.Lock()
        self._resume_queue: ResumeQueue | None = None
        self._layout_dialog_windows: set[str] = set()
        self._cursor_footer: dict[str, tuple[int, str, float]] = {}
        self._scan_lock = asyncio.Lock()
        self._scan_rpc_gate = asyncio.Semaphore(self._SCAN_RPC_CONCURRENCY)
        self._scan_cache: tuple[float, list[SessionRow]] = (0.0, [])
        self._scan_refresh_task: asyncio.Task[None] | None = None
        self._process_task: asyncio.Task[list[AgentInfo]] | None = None
        self._scanner_task: asyncio.Task[None] | None = None
        self._published: list[SessionRow] | None = None
        self._last_change = time.monotonic()
        self._counts: Counter[str] = Counter()
        self._scan_ms: deque[float] = deque(maxlen=128)
        self._activation_ms: deque[float] = deque(maxlen=128)
        # None means the window layout has not yet been observed.
        self._window_ids: set[str] | None = None
        self._toolbelt_ready_windows: set[str] = set()
        self._git_cache: dict[str, tuple[float, GitInfo]] = {}
        self._keystroke_task: asyncio.Task[None] | None = None
        self._focus_task: asyncio.Task[None] | None = None
        self._focus_worker_task: asyncio.Task[None] | None = None
        self._focus_refresh_task: asyncio.Task[None] | None = None
        self._focus_refresh_pending = False
        self._focus_epoch = 0
        self._pending_focus: tuple[str, str] | None = None
        # Remember selected tabs and panes even in inactive windows.
        self._iterm_app: iterm2.app.App | None = None
        self._focused_by_window: dict[str, str] = {}
        self._active_sessions_by_tab: dict[str, str] = {}
        self._selected_tabs_by_window: dict[str, str] = {}
        self._tab_window_ids: dict[str, str] = {}
        self._session_tab_ids: dict[str, str] = {}
        self._session_window_ids: dict[str, str] = {}
        self._sessions_by_id: dict[str, iterm2.session.Session] = {}
        self._detached_tasks: set[asyncio.Task[None]] = set()
        self._scan_error: str | None = None
        self._scan_started_at: float | None = None
        self._scan_stage: str | None = None
        self._monitor_states: dict[str, str] = {}
        self._health_task: asyncio.Task[None] | None = None
        self._panel_health: weakref.WeakKeyDictionary[web.StreamResponse, dict[str, Any]] = (
            weakref.WeakKeyDictionary()
        )
        self._last_panel_recovery = -float("inf")
        self._panel_recoveries = 0
        self._panel_views: dict[str, dict[str, Any]] = {}
        self._disconnected_panels: dict[str, float] = {}
        self._panel_recovery_candidate: tuple[str, float] | None = None
        self._runner: web.AppRunner | None = None
        self._git_tasks: dict[str, asyncio.Task[GitInfo | None]] = {}
        self._git_gate = asyncio.Semaphore(4)

    @property
    def url(self) -> str:
        """Base URL the panel WebView loads."""
        return f"http://{self.host}:{self.port}/"

    async def start(self) -> None:
        """Start HTTP, register the Agents tool, and open every toolbelt."""
        self._load_sidebar(layout_path().with_name("sidebar.json"))
        app = web.Application()
        app.router.add_get("/", self._handle_index)
        app.router.add_get("/api/sessions", self._handle_sessions)
        app.router.add_get("/api/panel-window", self._handle_panel_window)
        app.router.add_get("/api/focus", self._handle_focus)
        app.router.add_get("/api/clear", self._handle_clear)
        app.router.add_get("/api/label", self._handle_label)
        app.router.add_post("/api/groups", self._handle_group)
        app.router.add_get("/layout", self._handle_layout_page)
        app.router.add_post("/api/layout", self._handle_layout)
        app.router.add_get("/api/events", self._handle_sse)
        app.router.add_get("/api/ws", self._handle_ws)
        app.router.add_get("/api/diagnostics", self._handle_diagnostics)

        runner = web.AppRunner(app)
        self._runner = runner
        await runner.setup()
        site = web.TCPSite(runner, self.host, self.port)
        await site.start()
        self.port = _resolve_bound_port(runner.addresses)

        recovering = os.environ.get("ITERM_AGENTS_RECOVERY") == "1"
        await register_panel(self.connection, self.url, reveal=not recovering)
        await register_reload_menu(self.connection, self.url)

        if recovering:
            # A replacement monitor must leave manually hidden Toolbelts alone.
            app_state = await iterm2.app.async_get_app(self.connection)
            if app_state is not None:
                self._toolbelt_ready_windows.update(w.window_id for w in app_state.terminal_windows)
        else:
            self._toolbelt_ready_windows.update(await self._ensure_toolbelts_visible(None))
        self._keystroke_task = asyncio.create_task(
            self._supervise_monitor("keyboard", self._monitor_keystroke)
        )
        self._focus_task = asyncio.create_task(
            self._supervise_monitor("focus", self._monitor_focus_changes)
        )
        self._health_task = asyncio.create_task(
            self._supervise_monitor("panels", self._monitor_panel_health)
        )
        self._scanner_task = asyncio.create_task(
            self._supervise_monitor("scanner", self._monitor_sessions)
        )

    async def stop(self) -> None:
        """Cancel workers and close clients before releasing the listening port."""
        tasks: set[asyncio.Task[Any]] = set(self._detached_tasks)
        tasks.update(self._git_tasks.values())
        tasks.update(
            task
            for task in (
                self._keystroke_task,
                self._focus_task,
                self._health_task,
                self._focus_worker_task,
                self._focus_refresh_task,
                self._scan_refresh_task,
                self._process_task,
                self._scanner_task,
            )
            if task is not None
        )
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        for client in list(self._sse_clients):
            if isinstance(client, web.WebSocketResponse):
                await client.close()
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None

    async def _supervise_monitor(
        self, name: str, monitor: Callable[[], Coroutine[Any, Any, None]]
    ) -> None:
        """Transient monitor failures must not silently disable a feature."""
        delay = self._MONITOR_RETRY_DELAY
        while True:
            self._monitor_states[name] = "running"
            started = time.monotonic()
            try:
                await monitor()
            except asyncio.CancelledError:
                self._monitor_states[name] = "stopped"
                raise
            except Exception as error:
                print(f"iterm-agents: {name} monitor restarting ({type(error).__name__})")
            self._monitor_states[name] = "retrying"
            if time.monotonic() - started > 60:
                delay = self._MONITOR_RETRY_DELAY
            await asyncio.sleep(delay)
            delay = min(30, delay * 2)

    async def _ensure_toolbelt_visible(self) -> None:
        """Show the Toolbelt in the key window if it's not already visible.

        The Show Toolbelt item is disabled while iTerm2 is in the background.
        Selecting it then raises MenuItemException and used to take the whole
        monitor down. A failed open leaves the registered Agents panel in place.
        """
        if _SHOW_TOOLBELT_ID is None:
            return
        try:
            state = await iterm2.mainmenu.MainMenu.async_get_menu_item_state(
                self.connection,
                _SHOW_TOOLBELT_ID,
            )
            if not state.checked:
                await iterm2.mainmenu.MainMenu.async_select_menu_item(
                    self.connection,
                    _SHOW_TOOLBELT_ID,
                )
        except iterm2.mainmenu.MenuItemException:
            return

    async def _ensure_toolbelts_visible(
        self, window_ids: set[str] | None, *, activate_windows: bool = True
    ) -> set[str]:
        """Show the Toolbelt in each window; returns ids confirmed showing it.

        Toolbelt visibility is per window and Show Toolbelt only toggles the
        key window's, so each other target is briefly made key first, then the
        original key window is restored. `None` means every window. While
        iTerm2 is in the background the item is disabled; bail before
        activating anything and let the caller retry unconfirmed ids later.
        Background scans use activate_windows=False and wait for the user
        to activate a new window instead of stealing and restoring focus.
        """
        ensured: set[str] = set()
        if _SHOW_TOOLBELT_ID is None:
            return ensured
        try:
            iterm2_app = await iterm2.app.async_get_app(self.connection)
        except Exception:
            return ensured
        if iterm2_app is None:
            return ensured
        self._iterm_app = iterm2_app

        try:
            gate = await iterm2.mainmenu.MainMenu.async_get_menu_item_state(
                self.connection,
                _SHOW_TOOLBELT_ID,
            )
        except iterm2.mainmenu.MenuItemException:
            return ensured
        if not gate.enabled:
            return ensured

        key_id = (
            iterm2_app.current_window.window_id if iterm2_app.current_window is not None else None
        )
        targets = [
            w
            for w in iterm2_app.terminal_windows
            if (window_ids is None or w.window_id in window_ids)
            and (activate_windows or w.window_id == key_id)
        ]
        targets.sort(key=lambda w: w.window_id != key_id)
        activated_other = False
        try:
            for window in targets:
                try:
                    if window.window_id != key_id:
                        await window.async_activate()
                        activated_other = True
                        await iterm2_app.async_refresh_focus()
                        if iterm2_app.current_terminal_window_id != window.window_id:
                            # Another space, a hotkey window, or closed: the
                            # menu item would hit the wrong window.
                            continue
                    state = (
                        gate
                        if window.window_id == key_id
                        else await iterm2.mainmenu.MainMenu.async_get_menu_item_state(
                            self.connection,
                            _SHOW_TOOLBELT_ID,
                        )
                    )
                    if not state.checked:
                        await iterm2.mainmenu.MainMenu.async_select_menu_item(
                            self.connection,
                            _SHOW_TOOLBELT_ID,
                        )
                    ensured.add(window.window_id)
                except Exception:
                    continue
        finally:
            if activated_other and key_id is not None:
                key_window = iterm2_app.get_window_by_id(key_id)
                if key_window is not None:
                    with contextlib.suppress(Exception):
                        await key_window.async_activate()
        return ensured

    async def _monitor_keystroke(self) -> None:
        """Monitor for Cmd+Shift+M to send focus event to WebView via SSE."""
        pattern = iterm2.keyboard.KeystrokePattern()  # type: ignore[no-untyped-call]
        pattern.required_modifiers = [
            iterm2.keyboard.Modifier.COMMAND,
            iterm2.keyboard.Modifier.SHIFT,
        ]
        pattern.characters = ["m"]

        try:
            async with iterm2.keyboard.KeystrokeMonitor(self.connection) as monitor:
                while True:
                    keystroke = await monitor.async_get()
                    if (
                        keystroke.characters == "m"
                        and iterm2.keyboard.Modifier.COMMAND in keystroke.modifiers
                        and iterm2.keyboard.Modifier.SHIFT in keystroke.modifiers
                    ):
                        await self._ensure_toolbelt_visible()
                        window_id = await self._current_window_id()
                        if window_id:
                            await self._broadcast_sse("focus-search", window_id=window_id)
        except Exception as e:
            print(f"iterm-agents: keystroke monitor error: {e}")

    async def _monitor_focus_changes(self) -> None:
        """Push focus-marker updates; RPC-heavy paths run detached so neither
        the monitor loop nor the pane-switch flow ever waits on them."""
        try:
            async with iterm2.focus.FocusMonitor(self.connection) as monitor:
                while True:
                    update = await monitor.async_get_next_update()
                    if update.active_session_changed:
                        if self._patch_focused_session(update.active_session_changed.session_id):
                            await self._broadcast_focus(wait=False)
                        else:
                            self._focus_epoch += 1
                            self._queue_focus_refresh()
                    elif update.selected_tab_changed:
                        if self._patch_selected_tab(update.selected_tab_changed.tab_id):
                            await self._broadcast_focus(wait=False)
                        else:
                            self._focus_epoch += 1
                            self._queue_focus_refresh()
                    elif update.window_changed:
                        # Switching key windows does not change either one's
                        # selected tab or pane. Keep their markers untouched.
                        window_id = update.window_changed.window_id
                        if self._window_ids is None or window_id not in self._window_ids:
                            self._queue_focus_refresh()
        except Exception as e:
            print(f"iterm-agents: focus monitor error: {e}")

    def _queue_focus_refresh(self) -> None:
        """One snapshot worker, with one trailing refresh for newer events."""
        self._focus_refresh_pending = True
        if self._focus_refresh_task is None or self._focus_refresh_task.done():
            self._focus_refresh_task = asyncio.create_task(self._drain_focus_refreshes())
            self._detached_tasks.add(self._focus_refresh_task)
            self._focus_refresh_task.add_done_callback(self._detached_tasks.discard)

    async def _drain_focus_refreshes(self) -> None:
        try:
            while self._focus_refresh_pending:
                self._focus_refresh_pending = False
                await asyncio.wait_for(self._refresh_focused_rows(), timeout=self._FOCUS_TIMEOUT)
        except Exception as error:
            # A disconnected API or closing window must not stop the focus
            # monitor; another event can retry once iTerm becomes available.
            print(f"iterm-agents: focus refresh error: {error}")
        finally:
            self._focus_refresh_task = None

    def _spawn_detached(self, coro: Coroutine[Any, Any, None]) -> None:
        """Run a coroutine detached, keeping a reference until it completes."""
        task = asyncio.create_task(coro)
        self._detached_tasks.add(task)
        task.add_done_callback(self._detached_done)

    def _detached_done(self, task: asyncio.Task[Any]) -> None:
        self._detached_tasks.discard(task)
        if not task.cancelled() and (error := task.exception()) is not None:
            print(f"iterm-agents: background task failed ({type(error).__name__})")

    def _patch_focused_session(self, session_id: str, *, select_tab: bool = False) -> bool:
        """Move the marker to a newly active session without any RPC.

        Uses the session map from the last scan; returns False for a session
        the map does not know so the caller can rescan instead.
        """
        if session_id not in self._sessions_by_id:
            return False
        window_id = self._session_window_ids.get(session_id)
        if window_id is None:
            return False
        self._focus_epoch += 1
        tab_id = self._session_tab_ids.get(session_id)
        if tab_id is not None:
            self._active_sessions_by_tab[tab_id] = session_id
            if select_tab:
                self._selected_tabs_by_window[window_id] = tab_id
            if self._selected_tabs_by_window.get(window_id) != tab_id:
                # A hidden tab can change its active pane without changing
                # the window's visible pane. Remember it for the next switch.
                return True
        self._focused_by_window[window_id] = session_id
        self._apply_focused_cache()
        return True

    def _patch_selected_tab(self, tab_id: str) -> bool:
        """Select a known tab using its remembered pane, with no iTerm RPC."""
        window_id = self._tab_window_ids.get(tab_id)
        if window_id is None:
            return False
        self._focus_epoch += 1
        self._selected_tabs_by_window[window_id] = tab_id
        session_id = self._active_sessions_by_tab.get(tab_id, "")
        if session_id:
            self._focused_by_window[window_id] = session_id
        else:
            self._focused_by_window.pop(window_id, None)
        self._apply_focused_cache()
        return True

    def _index_layout(self, app: iterm2.app.App, *, preserve_focus: bool = False) -> None:
        """Keep topology and every tab's focus warm, including inactive windows."""
        self._iterm_app = app
        self._window_ids = {w.window_id for w in app.terminal_windows}
        tabs = [(window.window_id, tab) for window in app.terminal_windows for tab in window.tabs]
        self._tab_window_ids = {tab.tab_id: window_id for window_id, tab in tabs}
        self._session_tab_ids = {
            session.session_id: tab.tab_id for _, tab in tabs for session in tab.sessions
        }
        self._session_window_ids = {
            session.session_id: window_id for window_id, tab in tabs for session in tab.sessions
        }
        self._sessions_by_id = {
            session.session_id: session for _, tab in tabs for session in tab.sessions
        }
        active = {tab.tab_id: tab.active_session_id or "" for _, tab in tabs}
        selected = {
            window.window_id: window.current_tab.tab_id
            for window in app.terminal_windows
            if window.current_tab is not None
        }
        if preserve_focus:
            # An event arrived while the layout RPC was running. Its focus
            # wins, provided the referenced tabs and panes still exist.
            active.update(
                (tab_id, session_id)
                for tab_id, session_id in self._active_sessions_by_tab.items()
                if self._session_tab_ids.get(session_id) == tab_id
            )
            selected.update(
                (window_id, tab_id)
                for window_id, tab_id in self._selected_tabs_by_window.items()
                if self._tab_window_ids.get(tab_id) == window_id
            )
        self._active_sessions_by_tab = active
        self._selected_tabs_by_window = selected
        self._focused_by_window = {
            window_id: active[tab_id]
            for window_id, tab_id in selected.items()
            if active.get(tab_id)
        }
        self._apply_focused_cache()

    async def _refresh_focused_rows(self) -> None:
        """Recompute focused ids from a fresh snapshot and push them out."""
        epoch = self._focus_epoch
        iterm2_app = await iterm2.app.async_get_app(self.connection)
        if iterm2_app is None:
            return
        if epoch != self._focus_epoch:
            # A newer pane event already patched the cache while this RPC
            # was in flight. A trailing snapshot resolves the latest tab.
            self._focus_refresh_pending = True
            return
        self._index_layout(iterm2_app)
        await self._broadcast_focus()

    def _apply_focused_cache(self) -> None:
        """Update the focused flags on the cached scan in place."""
        for row in self._scan_cache[1]:
            session_id = str(row["id"])
            window_id = self._session_window_ids.get(session_id)
            row["focused"] = self._focused_by_window.get(window_id or "") == session_id

    async def _broadcast_focus(self, *, wait: bool = True) -> None:
        """Keep at most one focus writer per panel, even in a burst of tab changes."""
        sends = []
        for client in list(self._sse_clients):
            window_id = self._sse_window_ids.get(client, "")
            session_id = self._focused_by_window.get(window_id, "")
            if not window_id or client in self._sending_focus:
                continue
            if self._sse_focus_ids.get(client) == session_id:
                continue
            self._sending_focus.add(client)
            send = self._send_focus(client, window_id)
            if wait:
                sends.append(send)
            else:
                self._spawn_detached(send)
        if sends:
            await asyncio.gather(*sends)

    async def _send_focus(self, client: web.StreamResponse, window_id: str) -> None:
        try:
            while client in self._sse_clients:
                session_id = self._focused_by_window.get(window_id, "")
                if self._sse_focus_ids.get(client) == session_id:
                    return
                data = {"window_id": window_id, "focused": [session_id] if session_id else []}
                await self._send_panel_event(client, "focus-changed", data)
                if client in self._sse_clients:
                    self._sse_focus_ids[client] = session_id
        finally:
            self._sending_focus.discard(client)

    async def _broadcast_sse(
        self, event: str, data: object = None, *, window_id: str | None = None
    ) -> None:
        """Send an event, optionally restricted to panels bound to one window."""
        await asyncio.gather(
            *(
                self._send_panel_event(client, event, data)
                for client in list(self._sse_clients)
                if window_id is None or self._sse_window_ids.get(client) == window_id
            )
        )

    async def _send_panel_event(
        self, client: web.StreamResponse, event: str, data: object = None
    ) -> None:
        payload = {} if data is None else data
        try:
            if isinstance(client, web.WebSocketResponse):
                send = client.send_json({"event": event, "data": payload})
            else:
                # Older pages may reconnect before iTerm reloads their HTML.
                send = client.write(f"event: {event}\ndata: {json.dumps(payload)}\n\n".encode())
            await asyncio.wait_for(send, timeout=2)
        except Exception:
            self._counts["send_failures"] += 1
            self._sse_clients.discard(client)
            self._sse_window_ids.pop(client, None)
            self._sse_focus_ids.pop(client, None)
            if isinstance(client, web.WebSocketResponse):
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(client.close(), timeout=1)

    async def _handle_ws(self, request: web.Request) -> web.WebSocketResponse:
        """Push events without occupying WebKit's finite HTTP request slots."""
        response = web.WebSocketResponse(heartbeat=30, max_msg_size=32768)
        await response.prepare(request)
        self._sse_clients.add(response)
        owner = request.query.get("window", "")
        self._sse_window_ids[response] = owner
        local_view = request.headers.get("Origin") == self.url.rstrip("/")
        if local_view:
            self._disconnected_panels.pop(owner, None)
        self._panel_health[response] = {
            "seen": time.monotonic(),
            "frame_wait_ms": 0,
            "visible": False,
            "busy": False,
            "data_age_ms": None,
        }
        try:
            if local_view and owner in self._panel_views:
                await self._send_panel_event(response, "view-state", self._panel_views[owner])
            await self._broadcast_focus()
            async for message in response:
                if message.type != web.WSMsgType.TEXT:
                    continue
                try:
                    data = message.json()
                except (ValueError, TypeError):
                    continue
                if not isinstance(data, dict):
                    continue
                if data.get("event") == "view-state":
                    if (
                        local_view
                        and owner in (self._window_ids or ())
                        and isinstance(data.get("search"), str)
                        and all(
                            isinstance(data.get(key), list)
                            and all(isinstance(item, str) for item in data[key])
                            for key in ("repos", "groups")
                        )
                    ):
                        self._panel_views[owner] = {
                            key: data[key] for key in ("search", "repos", "groups")
                        }
                elif data.get("event") == "panel-health":
                    age = data.get("data_age_ms")
                    wait = data.get("frame_wait_ms", 0)
                    visible = data.get("visible") is True
                    blank_since = self._panel_health[response].get("blank_since")
                    if visible and data.get("layout_ok") is False:
                        if blank_since is None:
                            blank_since = time.monotonic()
                    else:
                        blank_since = None
                    if local_view and visible:
                        self._disconnected_panels.pop(owner, None)
                    self._panel_health[response] = {
                        "seen": time.monotonic(),
                        "frame_wait_ms": wait if isinstance(wait, int) and wait >= 0 else 0,
                        "visible": visible,
                        "blank_since": blank_since,
                        "busy": data.get("busy") is True,
                        "data_age_ms": age if isinstance(age, (int, float)) and age >= 0 else None,
                    }
        finally:
            self._sse_clients.discard(response)
            self._sse_window_ids.pop(response, None)
            self._sse_focus_ids.pop(response, None)
            health = self._panel_health.pop(response, None)
            # A terminated WebContent process cannot answer the next probe.
            # Remember only confirmed, idle owners, never the dead socket.
            if (
                local_view
                and owner in (self._window_ids or ())
                and health
                and health["visible"]
                and not health["busy"]
            ):
                self._disconnected_panels[owner] = time.monotonic()
                self._counts["visible_disconnects"] += 1
        return response

    async def _monitor_panel_health(self) -> None:
        """Probe JS at low frequency; a live socket alone proves no UI health."""
        previous_tick = time.monotonic()
        while True:
            await asyncio.sleep(self._HEALTH_INTERVAL)
            now = time.monotonic()
            await self._check_panel_health(now, previous_tick)
            previous_tick = now
            await self._broadcast_sse("health-check")

    def _stalled_panels(self, now: float) -> set[str]:
        panels = [
            (self._sse_window_ids.get(client, ""), health)
            for client, health in list(self._panel_health.items())
            if client in self._sse_clients
        ]
        # Registration can rebuild all panels. Never discard an active edit,
        # search, or a panel known to be hidden; only repair a confirmed owner.
        if any(health["busy"] for _, health in panels):
            return set()
        stalled = {
            owner
            for owner, lost in self._disconnected_panels.items()
            if now - lost > self._PANEL_TIMEOUT
        }
        healthy = set()
        for owner, health in panels:
            if not owner or not health["visible"]:
                continue
            blank = health.get("blank_since")
            if (
                now - health["seen"] > self._PANEL_TIMEOUT
                or health["frame_wait_ms"] > self._PANEL_TIMEOUT * 1000
                or (blank is not None and now - blank > self._PANEL_TIMEOUT)
            ):
                stalled.add(owner)
            else:
                healthy.add(owner)
        # iTerm can retain the old view after replacing it.
        return stalled - healthy

    async def _check_panel_health(self, now: float, previous_tick: float) -> None:
        # Sleep/wake or a suspended event loop must get a new grace period.
        if now - previous_tick > self._HEALTH_INTERVAL * 3:
            self._panel_recovery_candidate = None
            for health in self._panel_health.values():
                health["seen"] = now
                health["frame_wait_ms"] = 0
                health["blank_since"] = None
            for owner in self._disconnected_panels:
                self._disconnected_panels[owner] = now
            return
        if now - self._last_panel_recovery < self._RECOVERY_COOLDOWN:
            return
        stalled = self._stalled_panels(now)
        if not stalled:
            self._panel_recovery_candidate = None
            return
        owner = await asyncio.wait_for(self._current_window_id(), timeout=3)
        # With no connected panels the scanner is idle. Prune closed owners
        # using the latest window list from the focus check instead.
        if self._window_ids is not None:
            for closed in self._disconnected_panels.keys() - self._window_ids:
                del self._disconnected_panels[closed]
        if owner not in stalled:
            self._panel_recovery_candidate = None
            return
        if _SHOW_TOOLBELT_ID is None:
            return
        state = await asyncio.wait_for(
            iterm2.mainmenu.MainMenu.async_get_menu_item_state(self.connection, _SHOW_TOOLBELT_ID),
            timeout=3,
        )
        if not state.enabled or not state.checked:
            if state.enabled and not state.checked:
                self._disconnected_panels.pop(owner, None)
            self._panel_recovery_candidate = None
            return
        # Give a newly foregrounded WebView a complete probe/ack round trip
        # before repairing it, even if its old visibility report was stale.
        candidate = self._panel_recovery_candidate
        if candidate is None or candidate[0] != owner:
            self._panel_recovery_candidate = (owner, now)
            return
        if now - candidate[1] < self._HEALTH_INTERVAL:
            return
        self._panel_recovery_candidate = None
        # A reconnect, poll or edit may have arrived during the native RPCs.
        if owner not in self._stalled_panels(now):
            return
        # Reserve the cooldown before calling iTerm so failures cannot loop.
        self._last_panel_recovery = now
        await register_panel(self.connection, self.url, rebuild=True)
        self._disconnected_panels.pop(owner, None)
        self._panel_recoveries += 1
        print("iterm-agents: rebuilt unresponsive Agents panels")

    async def _handle_sse(self, request: web.Request) -> web.StreamResponse:
        """SSE endpoint for pushing events to the WebView."""
        response = web.StreamResponse()
        response.content_type = "text/event-stream"
        response.headers["Cache-Control"] = "no-cache"
        response.headers["X-Accel-Buffering"] = "no"
        await response.prepare(request)
        self._sse_clients.add(response)
        self._sse_window_ids[response] = request.query.get("window", "")
        # A reconnect needs its current marker even if no pane has changed.
        await self._broadcast_focus()

        # Keep connection alive
        try:
            while True:
                await asyncio.sleep(30)
                await response.write(b": keepalive\n\n")
        except (asyncio.CancelledError, ConnectionResetError):
            pass
        finally:
            self._sse_clients.discard(response)
            self._sse_window_ids.pop(response, None)
            self._sse_focus_ids.pop(response, None)
        return response

    async def _current_window_id(self) -> str:
        """Resolve the key window once the panel has seen its own window is key."""
        # App receives layout notifications itself. Ownership validation only
        # needs fresh focus, not another full session hierarchy per activation.
        app = self._iterm_app or await iterm2.app.async_get_app(self.connection)
        if app is None:
            return ""
        self._iterm_app = app
        await app.async_refresh_focus()
        self._window_ids = {w.window_id for w in app.terminal_windows}
        return app.current_window.window_id if app.current_window is not None else ""

    async def _handle_panel_window(self, request: web.Request) -> web.Response:
        """Binding handshake; the page keeps this id for its lifetime."""
        window_id = await self._current_window_id()
        if not window_id:
            raise web.HTTPServiceUnavailable(text="No current terminal window")
        print(f"iterm-agents: panel focus binding resolved to {window_id}", flush=True)
        return web.json_response({"window_id": window_id})

    async def _handle_index(self, request: web.Request) -> web.Response:
        """Serve the single-page panel UI."""
        return web.Response(
            text=AGENT_MONITOR_HTML, content_type="text/html", headers={"Cache-Control": "no-store"}
        )

    async def _handle_diagnostics(self, request: web.Request) -> web.Response:
        """Local transport counts, without session names or terminal content."""

        def p95(samples: deque[float]) -> float | None:
            return round(sorted(samples)[-1 - len(samples) // 20], 2) if samples else None

        sockets = sum(isinstance(client, web.WebSocketResponse) for client in self._sse_clients)
        now = time.monotonic()
        return web.json_response(
            {
                "service": "iterm-agents",
                "event_streams": len(self._sse_clients) - sockets,
                "websocket_panels": sockets,
                "scan_age_seconds": now - self._scan_cache[0] if self._scan_cache[0] else None,
                "scan_in_progress_seconds": (
                    now - self._scan_started_at if self._scan_started_at is not None else None
                ),
                "scan_error": self._scan_error,
                "scan_stage": self._scan_stage,
                "monitors": dict(self._monitor_states),
                "panel_recoveries": self._panel_recoveries,
                "disconnected_panels": len(self._disconnected_panels),
                "counts": dict(self._counts),
                "scan_p95_ms": p95(self._scan_ms),
                "activation_p95_ms": p95(self._activation_ms),
                "git_pending": len(self._git_tasks),
                "panels": [
                    {
                        "js_age_seconds": now - health["seen"],
                        "frame_wait_ms": health["frame_wait_ms"],
                        "visible": health["visible"],
                        "layout_ok": health.get("blank_since") is None,
                        "data_age_ms": health["data_age_ms"],
                    }
                    for client, health in list(self._panel_health.items())
                    if client in self._sse_clients
                ],
            }
        )

    async def _monitor_sessions(self) -> None:
        """One clock for every connected panel, including suspended WebViews."""
        delay = 1.0
        while True:
            await asyncio.sleep(delay)
            delay = 1.0
            if not self._sse_clients:
                continue
            now = time.monotonic()
            remaining = self._scan_interval(now) - (now - self._scan_cache[0])
            if remaining > 0:
                delay = min(1.0, remaining)
            else:
                self._refresh_sessions_in_background()

    def _scan_interval(self, now: float) -> float:
        if self._scan_error or now - self._last_change < 60:
            return self._SCAN_CACHE_TTL
        rows = self._published or []
        if any(row.get("agent_state") == "running" for row in rows):
            return self._SCAN_CACHE_TTL
        if not any(p["visible"] for p in self._panel_health.values()):
            return 5
        return self._SCAN_CACHE_TTL if any(row.get("agent_type") for row in rows) else 3

    async def _handle_sessions(
        self, request: web.Request | None, *, force: bool = False
    ) -> web.Response:
        """Serve the last complete snapshot immediately, even during a blocked scan."""
        if request is not None:
            self._counts["session_requests"] += 1
            owner = request.query.get("window", "")
            if owner in self._disconnected_panels and request.query.get("hidden") != "1":
                # HTTP polling still works during a socket outage.
                self._disconnected_panels[owner] = time.monotonic()
        if request is not None and request.query.get("cached") == "1" and self._scan_cache[0]:
            self._refresh_sessions_in_background()
        else:
            await self._refresh_sessions(force=force)
        return self._sessions_response(request)

    async def _refresh_sessions(self, *, force: bool = False) -> None:
        async with self._scan_lock:
            timestamp, _ = self._scan_cache
            if not force and timestamp and time.monotonic() - timestamp <= self._SCAN_CACHE_TTL:
                return
            previous_error = self._scan_error
            previous_windows = self._window_ids
            self._counts["scans"] += 1
            started = self._scan_started_at = time.monotonic()
            try:
                raw = await asyncio.wait_for(self._scan_sessions(), timeout=self._SCAN_TIMEOUT)
            except Exception as error:
                self._counts["scan_failures"] += 1
                if self._scan_stage:
                    self._counts[f"scan_failures_{self._scan_stage}"] += 1
                failure = type(error).__name__
                if self._scan_error != failure:
                    print(f"iterm-agents: session scan unavailable ({failure})")
                self._scan_error = failure
                self._session_state.invalidate_observations()
                if timestamp == 0.0:
                    raise web.HTTPServiceUnavailable(text="Session scan unavailable") from error
                if not previous_error:
                    self._spawn_detached(self._broadcast_sse("sessions-changed"))
                return
            finally:
                self._scan_ms.append((time.monotonic() - started) * 1000)
                self._scan_started_at = None
                self._scan_stage = None
            self._scan_error = None
            self._scan_cache = (time.monotonic(), raw)
            if previous_error or previous_windows != self._window_ids:
                self._published = None
            self._publish_sessions(fresh=True)
            await self._broadcast_focus(wait=False)

    def _refresh_sessions_in_background(self) -> None:
        """At most one refresh; callers keep reading the completed snapshot."""
        if time.monotonic() - self._scan_cache[0] <= self._SCAN_CACHE_TTL:
            return
        if self._scan_lock.locked():
            return
        if self._scan_refresh_task is not None and not self._scan_refresh_task.done():
            return
        self._scan_refresh_task = asyncio.create_task(self._refresh_sessions())
        self._detached_tasks.add(self._scan_refresh_task)
        self._scan_refresh_task.add_done_callback(self._detached_done)

    def _publish_sessions(self, *, fresh: bool = False) -> None:
        # Identical raw samples can still confirm a turn. Only a new observation
        # advances the tracker, and all panels share the resulting display rows.
        sessions = self._display_rows(fresh=fresh)
        if self._published != sessions:
            self._published = sessions
            self._last_change = time.monotonic()
            self._counts["snapshot_changes"] += 1
            self._spawn_detached(self._broadcast_sse("sessions-changed"))

    def _display_rows(self, *, fresh: bool) -> list[SessionRow]:
        timestamp, raw = self._scan_cache
        sessions = self._session_state.apply(
            [s.copy() for s in raw], fresh=fresh, observed_at=timestamp
        )
        sidebar_items = self._sidebar_order()
        positions = {key: i for items in sidebar_items.values() for i, key in enumerate(items)}
        live_memberships = {}
        for row in sessions:
            row["focused"] = False
            group = self._group_for_row(row)
            if group is not None:
                row["group"] = group.copy()
                live_memberships[row["id"]] = group["id"]
                if (group["root_repo"], group["id"]) in self._item_order:
                    row["group_position"] = positions[self._sidebar_key(row, None)]
            if (row.get("root_repo", ""), "") in self._item_order:
                row["sidebar_position"] = positions[self._sidebar_key(row, group)]
        if fresh:
            # A live pane may report its repo only after the first scan.
            known_repos = {row["id"] for row in sessions if row.get("root_repo")}
            pending = (self._session_group_ids.keys() & self._sessions_by_id.keys()) - known_repos
            live_memberships.update((i, self._session_group_ids[i]) for i in pending)
            groups_changed = live_memberships != self._session_group_ids
            self._session_group_ids = live_memberships
            self._prune_groups()
            pending_roots = {
                self._groups[live_memberships[session_id]]["root_repo"] for session_id in pending
            }
            self._item_order = {
                scope: (
                    self._item_order[scope] if scope[0] in pending_roots else sidebar_items[scope]
                )
                for scope in self._item_order
                if scope in sidebar_items or scope[0] in pending_roots
            }
            if groups_changed:
                self._save_sidebar()
        return sessions

    def _sessions_response(self, request: web.Request | None) -> web.Response:
        timestamp = self._scan_cache[0]
        window_id = request.query.get("window", "") if request is not None else ""
        focused_id = self._focused_by_window.get(window_id)
        sessions = self._published
        if sessions is None:
            sessions = self._display_rows(fresh=False)
        if window_id:
            sessions = [
                {**row, "focused": True} if row["id"] == focused_id else row
                for row in sessions
                if row["window_id"] == window_id
            ]
        # Cached rows can predate a new window. Their absence is not evidence
        # that its confirmed binding is invalid; use the native window snapshot.
        owner = "unknown"
        if window_id and self._window_ids is not None:
            owner = "present" if window_id in self._window_ids else "missing"
        return web.json_response(
            sessions,
            headers={
                "X-Agents-Window": owner,
                "X-Agents-Resume": self._resume_queue.status()
                if self._resume_queue and self._resume_queue.window == window_id
                else "",
                "X-Agents-Stale": "1"
                if (self._scan_error or time.monotonic() - timestamp > self._STALE_AFTER)
                else "0",
                "Cache-Control": "no-store",
            },
        )

    async def _scan_sessions(self) -> list[SessionRow]:
        """Snapshot every session: variables, agent state, git, screen hints."""
        self._scan_stage = "layout"
        focus_epoch = self._focus_epoch
        iterm2_app = await iterm2.app.async_get_app(self.connection)
        if iterm2_app is None:
            raise RuntimeError("iterm-agents: session scan unavailable")
        self._index_layout(iterm2_app, preserve_focus=focus_epoch != self._focus_epoch)

        # A window opened after startup hides its toolbelt; open it once.
        # A window the user hides by hand stays marked and is not reopened.
        window_ids = {w.window_id for w in iterm2_app.terminal_windows}
        self._window_ids = window_ids
        if self._resume_queue and self._resume_queue.window not in window_ids:
            self._resume_queue.stopped = True
            self._resume_queue.gate.set()
        for closed in self._panel_views.keys() - window_ids:
            del self._panel_views[closed]
        for closed in self._disconnected_panels.keys() - window_ids:
            del self._disconnected_panels[closed]
        self._toolbelt_ready_windows.intersection_update(window_ids)
        new_window_ids = window_ids - self._toolbelt_ready_windows
        if iterm2_app.current_terminal_window_id in new_window_ids:
            self._toolbelt_ready_windows.update(
                await self._ensure_toolbelts_visible(new_window_ids, activate_windows=False)
            )

        # One RPC per pane keeps the foreground PID and status in the same observation.
        all_sessions = list(self._sessions_by_id.values())
        self._scan_stage = "variables"
        variables = await asyncio.gather(
            *(self._scan_session_variables(s.session_id) for s in all_sessions),
            return_exceptions=True,  # Keep sibling RPCs under the scan deadline if one pane closes.
        )
        session_map: dict[int, iterm2.session.Session] = {}
        session_paths: dict[int, str] = {}
        foreground: dict[int, int] = {}
        working: set[int] = set()
        for session, result in zip(all_sessions, variables, strict=True):
            if isinstance(result, BaseException):
                raise result
            pid, path, job, status = result
            if isinstance(pid, int):
                session_map[pid] = session
                session_paths[pid] = path if isinstance(path, str) else ""
                if isinstance(job, int) and job > 0:
                    foreground[pid] = job
                    if status == "working":
                        working.add(pid)

        # Native process reads and fallback subprocesses are blocking, so
        # keep detection off the event loop to let focus requests proceed.
        self._scan_stage = "processes"
        agents = await self._scan_agents(set(session_map)) if session_map else []
        agent_by_session_pid: dict[int, AgentInfo] = {}
        for detected in agents:
            shell = detected.session_pid
            if shell is None:
                continue
            # A background CLI can share the shell. Only the foreground job owns its status.
            if detected.pid == foreground.get(shell):
                if shell in working:
                    detected.state = AgentState.RUNNING
            elif shell in agent_by_session_pid:
                continue
            agent_by_session_pid[shell] = detected

        # Focus events update these maps during the scan. Do not reapply the
        # earlier layout snapshot after variables and process reads finish.
        focused_ids = set(self._focused_by_window.values())

        # Resolve each directory once before rows share its cached Git info.
        git_paths = set(session_paths.values()) - {""}
        self._scan_stage = "git"
        git_by_path = dict(
            zip(
                git_paths,
                await asyncio.gather(*(self._git_for(path) for path in git_paths)),
                strict=True,
            )
        )
        self._scan_stage = "screens"
        sessions_info = await asyncio.gather(
            *(
                self._session_row(
                    pid,
                    session,
                    session_paths[pid],
                    agent_by_session_pid.get(pid),
                    session.session_id in focused_ids,
                    git_by_path.get(session_paths[pid]),
                    self._session_window_ids.get(session.session_id, ""),
                )
                for pid, session in session_map.items()
            )
        )

        # Keep cached observations only while their owners are present.
        cursor_sessions = {row["id"] for row in sessions_info if row["agent_type"] == "cursor"}
        self._cursor_footer = {
            session_id: entry
            for session_id, entry in self._cursor_footer.items()
            if session_id in cursor_sessions
        }
        self._git_cache = {
            path: entry for path, entry in self._git_cache.items() if path in git_paths
        }

        # Rows keep pane order (window, tab, session) so a status change
        # never moves a card out from under the cursor.
        return sessions_info

    async def _scan_agents(self, pids: set[int]) -> list[AgentInfo]:
        # Cancelling a scan cannot stop a blocked thread. Never reuse its stale observation.
        if self._process_task is not None and not self._process_task.done():
            raise asyncio.TimeoutError("Previous process scan still outstanding")
        self._process_task = asyncio.create_task(asyncio.to_thread(detect_agents, pids))
        try:
            return await asyncio.shield(self._process_task)
        except asyncio.CancelledError:
            self._process_task.add_done_callback(self._detached_done)
            raise

    async def _scan_session_variables(
        self, session_id: str
    ) -> tuple[object, object, object, object]:
        """Unset variables are null. A failed RPC cannot establish that a pane has no PID."""
        async with self._scan_rpc_gate:
            result = await iterm2.rpc.async_variable(  # type: ignore[no-untyped-call]
                self.connection, session_id, gets=["pid", "path", "jobPid", "status"]
            )
        response = result.variable_response
        if response.status != iterm2.api_pb2.VariableResponse.OK:
            raise iterm2.rpc.RPCException("Session variables unavailable")
        pid, path, job, status = map(json.loads, response.values)
        return pid, path, job, status

    async def _git_for(self, path: str) -> GitInfo | None:
        """Repo info for a path, cached briefly; sessions rarely move."""
        now = time.monotonic()
        cached = self._git_cache.get(path)
        if cached is not None and now - cached[0] < self._GIT_CACHE_TTL:
            return cached[1]
        task = self._git_tasks.get(path)
        if task is None:
            task = asyncio.create_task(self._read_git(path))
            self._git_tasks[path] = task
        try:
            return await asyncio.wait_for(asyncio.shield(task), self._GIT_BUDGET)
        except asyncio.TimeoutError:
            self._counts["git_timeouts"] += 1
            return cached[1] if cached else None

    async def _read_git(self, path: str) -> GitInfo | None:
        """Bound queued work as well as the number of outstanding disk reads."""
        try:
            await asyncio.wait_for(self._git_gate.acquire(), self._GIT_BUDGET)
            try:
                info = await asyncio.to_thread(get_git_info, path)
            finally:
                self._git_gate.release()
            self._git_cache[path] = (time.monotonic(), info)
            return info
        except Exception:
            self._counts["git_failures"] += 1
            cached = self._git_cache.get(path)
            return cached[1] if cached else None
        finally:
            self._git_tasks.pop(path, None)

    async def _session_row(
        self,
        pid: int,
        session: iterm2.session.Session,
        path: str,
        agent: AgentInfo | None,
        focused: bool,
        git: GitInfo | None,
        window_id: str = "",
    ) -> SessionRow:
        """Build one session's API row, upgrading idle agents via the screen."""
        agent_state = agent.state.value if agent else ""
        if agent is not None and agent.state in (AgentState.IDLE, AgentState.UNKNOWN):
            if agent.agent_type is AgentType.CURSOR:
                agent_state = await self._cursor_state_from_screen(session, agent)
            # shortcut: Claude screens confirm known turns; never-started turns need events.
            elif agent.agent_type is not AgentType.CLAUDE or self._session_state.was_running(
                session.session_id, agent.agent_type.value, agent.pid
            ):
                agent_state = await self._screen_hint_state(session, agent.agent_type, agent_state)

        return {
            "id": session.session_id,
            "window_id": window_id,
            "name": session.name or "",
            "path": path.replace(_HOME_DIR, "~") if path else "",
            "repo": git.repo if git else "",
            "branch": git.branch if git else "",
            "root_repo": git.root_repo.replace(_HOME_DIR, "~") if git else "",
            "agent_type": agent.agent_type.value if agent else "",
            "agent_pid": agent.pid if agent else 0,
            "agent_state": agent_state,
            "pid": pid,
            "focused": focused,
        }

    def _window_sessions(self, window_id: str) -> set[str]:
        # iTerm updates its layout between scans. Never act on a card that has moved.
        if self._iterm_app is None:
            return {r["id"] for r in self._scan_cache[1] if r["window_id"] == window_id}
        window = self._iterm_app.get_window_by_id(window_id)
        if window is None:
            return set()
        return {s.session_id for tab in window.tabs for s in tab.sessions}

    async def _handle_focus(self, request: web.Request) -> web.Response:
        """Queue a pane focus and clear its done mark without blocking the UI."""
        session_id = request.query.get("session", "")
        if not session_id:
            return web.Response(text="no session id", status=400)
        owner = request.query.get("window", "")
        if owner and session_id not in self._window_sessions(owner):
            raise web.HTTPConflict(text="Session moved to another window")
        if self._session_state.acknowledge(session_id):
            self._publish_sessions()

        # While iTerm is activating a pane, only the newest queued click matters.
        self._pending_focus = session_id, owner
        if self._focus_worker_task is None or self._focus_worker_task.done():
            self._focus_worker_task = asyncio.create_task(self._drain_focus_requests())
        return web.Response(text="ok")

    async def _drain_focus_requests(self) -> None:
        """Activate the current target, coalescing queued clicks to the latest."""
        try:
            while self._pending_focus is not None:
                session_id, owner = self._pending_focus
                self._pending_focus = None
                try:
                    started = time.monotonic()
                    await asyncio.wait_for(
                        self._activate_session(session_id, owner), self._FOCUS_TIMEOUT
                    )
                    self._activation_ms.append((time.monotonic() - started) * 1000)
                    self._counts["activations"] += 1
                except Exception:
                    self._counts["activation_failures"] += 1
                    if owner and not self._pending_focus:
                        self._spawn_detached(self._broadcast_sse("focus-failed", window_id=owner))
        finally:
            self._focus_worker_task = None

    async def _activate_session(self, session_id: str, owner: str) -> None:
        """Activate one session, using the cached object before a full lookup."""

        if owner and session_id not in self._window_sessions(owner):
            raise LookupError("Session moved while activation was queued")
        # Fast path: the session object from the last scan activates in a
        # single RPC — a fresh app snapshot costs hundreds of ms.
        session = self._sessions_by_id.get(session_id)
        if session is not None:
            try:
                await session.async_activate()
            except Exception:
                pass  # closed between scan and click; fall through to lookup
            else:
                if self._patch_focused_session(session_id, select_tab=True):
                    await self._broadcast_focus(wait=False)
                return

        iterm2_app = await iterm2.app.async_get_app(self.connection)
        if iterm2_app is None:
            raise RuntimeError("Cannot locate the session")
        self._index_layout(iterm2_app)

        for window in iterm2_app.terminal_windows:
            if owner and window.window_id != owner:
                continue
            for tab in window.tabs:
                for session in tab.sessions:
                    if session.session_id == session_id:
                        await session.async_activate()
                        if self._patch_focused_session(session_id, select_tab=True):
                            await self._broadcast_focus(wait=False)
                        return
        raise LookupError("Session closed before activation")

    async def _handle_clear(self, request: web.Request) -> web.Response:
        """Mark one session or the owning window's done sessions as read."""
        session_id = request.query.get("session", "")
        window_id = request.query.get("window", "")
        if session_id:
            if window_id and session_id not in self._window_sessions(window_id):
                raise web.HTTPConflict(text="Session is no longer in this window")
            self._session_state.acknowledge(session_id)
        elif window_id:
            for member in self._window_sessions(window_id):
                self._session_state.acknowledge(member)
        else:
            raise web.HTTPBadRequest(text="Expected a window or session")
        self._publish_sessions()
        return web.Response(text="ok")

    async def _handle_label(self, request: web.Request) -> web.Response:
        """Set or clear a session's custom label."""
        session_id = request.query.get("session", "")
        if not session_id:
            return web.Response(text="no session id", status=400)
        window_id = request.query.get("window", "")
        if window_id and session_id not in self._window_sessions(window_id):
            raise web.HTTPConflict(text="Session is no longer in this window")
        self._session_state.set_label(session_id, request.query.get("label", ""))
        self._publish_sessions()
        return web.Response(text="ok")

    async def _layout_panes(
        self, sessions: list[iterm2.session.Session], agents: dict[str, str]
    ) -> dict[str, Pane]:
        async def read(session: iterm2.session.Session) -> Pane:
            async with self._scan_rpc_gate:
                path = await _session_variable(session, "path")
            return {
                "id": session.session_id,
                "title": session.name or "Terminal",
                "agent": agents.get(session.session_id, ""),
                "path": path if isinstance(path, str) and os.path.isabs(path) else "",
                "size": [session.grid_size.width, session.grid_size.height],
                "conversation": None,
            }

        return {
            pane["id"]: pane
            for pane in await asyncio.gather(*(read(session) for session in sessions))
        }

    async def _layout_hint(self, session: iterm2.session.Session, agent: str) -> str:
        """Inspect recent output only when the user opens the conversation picker."""
        async with self._scan_rpc_gate:
            try:
                info = await session.async_get_line_info()
                history = min(40, info.scrollback_buffer_height)
                recent = await session.async_get_contents(
                    info.overflow + info.scrollback_buffer_height - history,
                    history + info.mutable_area_height,
                )
            except Exception:
                recent = []
        if recent:
            output = ""
            for line in recent:
                output += line.string.rstrip("\0").replace("\0", " ")
                output += "\n" if line.hard_eol else ""
        else:
            output = (await self._screen_text(session)) or ""
        for hint in reversed(output.splitlines()[-80:]):
            if conversation := parse_resume_hint(hint, agent):
                return resume_command(conversation)
        return ""

    def _capture_layout_groups(self, members: set[str]) -> list[GroupLayout]:
        order = self._sidebar_order()
        groups: list[GroupLayout] = []
        for root, group_order in order.items():
            if root[1]:
                continue
            for key in group_order:
                if not key.startswith("group:"):
                    continue
                group = self._groups[key.removeprefix("group:")]
                ids = [
                    item.removeprefix("session:")
                    for item in order.get((root[0], group["id"]), [])
                    if item.removeprefix("session:") in members
                ]
                if ids:
                    groups.append(
                        {
                            "name": group["name"],
                            "color": group["color"],
                            "root_repo": group["root_repo"],
                            "members": ids,
                        }
                    )
        return groups

    def _restore_layout_groups(
        self, groups: list[GroupLayout], restored: dict[str, iterm2.session.Session]
    ) -> None:
        order = self._sidebar_order()
        for group in groups:
            group_id = uuid4().hex
            root = group["root_repo"]
            ids = [restored[member].session_id for member in group["members"]]
            self._groups[group_id] = {
                "id": group_id,
                "root_repo": root,
                "name": group["name"],
                "color": group["color"],
            }
            for session_id in ids:
                self._session_group_ids[session_id] = group_id
            self._item_order[(root, group_id)] = [f"session:{session_id}" for session_id in ids]
            repo_order = order.setdefault((root, ""), [])
            repo_order.append(f"group:{group_id}")
            self._item_order[(root, "")] = repo_order

    async def _handle_layout_page(self, request: web.Request) -> web.Response:
        html = LAYOUT_DIALOG_HTML
        if request.query.get("mode") == "save":
            app = self._iterm_app or await iterm2.app.async_get_app(self.connection)
            if app is None:
                raise web.HTTPServiceUnavailable(text="Could not list terminal windows.")
            windows = []
            for window in app.terminal_windows:
                if not window.tabs:
                    continue
                tab = window.current_tab or window.tabs[0]
                session = tab.current_session
                windows.append(
                    {
                        "id": window.window_id,
                        "title": session.name if session else "",
                        "tabs": len(window.tabs),
                        "panes": sum(len(t.sessions) for t in window.tabs),
                    }
                )
            if len(windows) > 1:
                windows.sort(key=lambda w: w["id"] != request.query.get("window"))
                encoded = json.dumps(windows).replace("<", r"\u003c")
                html = html.replace(
                    "const availableWindows = [];", f"const availableWindows = {encoded};"
                )
        return web.Response(
            text=html,
            content_type="text/html",
            headers={"Cache-Control": "no-store", "X-Frame-Options": "DENY"},
        )

    async def _open_layout_dialog(self, data: dict[str, Any]) -> web.Response:
        window_id, mode = data.get("window"), data.get("mode")
        if not isinstance(window_id, str) or mode not in ("save", "resume"):
            raise web.HTTPBadRequest(text="Expected a terminal window and layout action.")
        if window_id in self._layout_dialog_windows:
            raise web.HTTPConflict(text="A layout dialog is already open for this window.")
        self._layout_dialog_windows.add(window_id)
        try:
            app = await iterm2.app.async_get_app(self.connection)
            window = app.get_window_by_id(window_id) if app is not None else None
            if window is None:
                raise web.HTTPNotFound(text="This terminal window is no longer available.")
            query = urlencode({"window": window_id, "mode": mode})
            message = await show_layout_dialog(
                f"{self.url}layout?{query}", await window.async_get_frame()
            )
        except web.HTTPException:
            raise
        except Exception as error:
            print(f"iterm-agents: layout dialog failed ({type(error).__name__})", flush=True)
            raise web.HTTPBadGateway(text="Could not open the layout dialog. Try again.") from error
        finally:
            self._layout_dialog_windows.discard(window_id)
        return web.json_response({"message": message})

    async def _handle_layout(self, request: web.Request) -> web.Response:
        """Save or restore a local layout snapshot."""
        if request.headers.get("Origin") != self.url.rstrip("/"):
            raise web.HTTPForbidden(text="Layout requests must come from the Agents panel.")
        if request.content_type != "application/json":
            raise web.HTTPUnsupportedMediaType()
        try:
            data = await request.json()
        except ValueError as error:
            raise web.HTTPBadRequest(text="Invalid JSON.") from error
        if not isinstance(data, dict):
            raise web.HTTPBadRequest(text="Expected an object.")
        action = data.get("action")
        if action == "open":
            return await self._open_layout_dialog(data)
        if action in ("pause", "continue", "stop"):
            queue = self._resume_queue
            if not queue or queue.window != data.get("window") or queue.id != data.get("queue"):
                raise web.HTTPConflict(text="This resume queue is no longer active.")
            if queue.stopped:
                raise web.HTTPConflict(text="This queue has stopped.")
            if action == "pause":
                queue.gate.clear()
            else:
                if action == "stop":
                    queue.stopped = True
                queue.gate.set()
            self._resume_changed(queue)
            return web.json_response({})
        if action not in ("inspect", "save", "load", "restore", "resume", "capture", "attach"):
            raise web.HTTPBadRequest(text="Unknown layout action.")
        if self._resume_queue and action in ("restore", "resume", "capture"):
            raise web.HTTPConflict(text="Finish the current resume queue first.")
        if self._layout_lock.locked():
            raise web.HTTPConflict(text="A layout operation is already running.")
        async with self._layout_lock:
            try:
                result = await self._edit_layout(action, data)
            except LayoutError as error:
                raise web.HTTPBadRequest(text=str(error)) from error
            except web.HTTPException:
                raise
            except Exception as error:
                print(f"iterm-agents: layout {action} failed ({type(error).__name__})", flush=True)
                message = (
                    "Restore interrupted. Check the new windows and tabs before trying again."
                    if action in ("restore", "resume")
                    else "Could not read or save the layout. Try again."
                )
                raise web.HTTPBadGateway(text=message) from error
        return web.json_response(result, headers={"Cache-Control": "no-store"})

    async def _edit_layout(self, action: str, data: dict[str, Any]) -> dict[str, Any]:
        window_id = data.get("window")
        window: iterm2.window.Window | None = None
        if action in ("inspect", "save", "restore", "resume", "capture", "attach"):
            app = await iterm2.app.async_get_app(self.connection)
            if app is None or not isinstance(window_id, str):
                raise LayoutError("Connect this Agents panel to its terminal window and try again.")
            window = app.get_window_by_id(window_id)
            if window is None or not window.tabs:
                raise LayoutError("This terminal window is no longer available.")

        if action == "inspect" and data.get("exit"):
            await self._refresh_sessions(force=True)
            if self._scan_error:
                raise LayoutError("Cannot verify agents. Try again after a successful scan.")
        if action in ("inspect", "save"):
            assert app is not None
            ids = data.get("windows", [window_id])
            if (
                not isinstance(ids, list)
                or not ids
                or not all(isinstance(i, str) for i in ids)
                or len(set(ids)) != len(ids)
            ):
                raise LayoutError("Choose one or more terminal windows.")
            sources = {}
            sessions = []
            owners = {}
            for source_id in ids:
                source = app.get_window_by_id(source_id)
                if source is None or not source.tabs:
                    raise LayoutError("A selected window closed. Open Save Layout again.")
                if any(tab.minimized_sessions for tab in source.tabs):
                    raise LayoutError("Show all panes in the selected windows before saving.")
                members = [s for t in source.tabs for s in t.root.sessions]
                sources[source_id] = {s.session_id for s in members}
                owners.update(dict.fromkeys(sources[source_id], source_id))
                sessions.extend(members)
            if len(owners) != len(sessions):
                raise LayoutError("Panes changed. Open Save Layout again.")
            agents = {row["id"]: row.get("agent_type", "") for row in self._scan_cache[1]}
            metadata = await self._layout_panes(sessions, agents)

        if action == "inspect" and data.get("exit"):
            observed = {row["id"]: row for row in self._scan_cache[1]}
            return {
                "panes": [
                    {
                        **pane,
                        "window": owners[sid],
                        "pid": observed[sid]["agent_pid"],
                        "state": observed[sid]["agent_state"],
                    }
                    for sid, pane in metadata.items()
                    if sid in observed
                    and observed[sid]["agent_type"] == pane["agent"]
                    and pane["agent"] in ("agy", "codex")
                ]
            }
        if action == "inspect":
            hints = await asyncio.gather(
                *(
                    self._layout_hint(session, agents.get(session.session_id, ""))
                    for session in sessions
                )
            )
            return {
                "panes": [
                    {**pane, "hint": hint, "window": owners[pane["id"]]}
                    for pane, hint in zip(metadata.values(), hints, strict=True)
                ]
            }

        if action == "save":
            assert app is not None
            name = data.get("name", "")
            if not isinstance(name, str) or len(name) > 80 or not name.isprintable():
                raise LayoutError("Use a layout name of up to 80 characters.")
            hints_by_id = data.get("hints", {})
            if not isinstance(hints_by_id, dict) or not hints_by_id.keys() <= metadata.keys():
                raise LayoutError("The selected panes changed. Open Save Layout again.")
            for pane_id, hint in hints_by_id.items():
                conversation = parse_resume_hint(hint) if isinstance(hint, str) else None
                if not conversation and isinstance(hint, str):
                    conversation = parse_resume_hint(hint, agents.get(pane_id, ""))
                if conversation is None:
                    raise LayoutError(
                        f"Enter a valid resume command for {metadata[pane_id]['title']}."
                    )
                metadata[pane_id]["conversation"] = conversation
            saved_windows: list[WindowLayout] = []
            for source_id, member_ids in sources.items():
                source = app.get_window_by_id(source_id)
                if source is None:
                    raise LayoutError("A selected window closed. Open Save Layout again.")
                frame = await source.async_get_frame()
                tabs = source.tabs
                if (
                    not tabs
                    or any(tab.minimized_sessions for tab in tabs)
                    or member_ids != {s.session_id for t in tabs for s in t.root.sessions}
                ):
                    raise LayoutError("Panes changed. Open Save Layout again.")
                saved_windows.append(
                    {
                        "source": source_id,
                        "origin": [int(frame.origin.x), int(frame.origin.y)],
                        "size": [int(frame.size.width), int(frame.size.height)],
                        "active_tab": next(
                            (i for i, t in enumerate(tabs) if t == source.current_tab), 0
                        ),
                        "tabs": [
                            {
                                "root": capture_tree(t.root, metadata),
                                "active": t.active_session_id or "",
                            }
                            for t in tabs
                        ],
                        "groups": self._capture_layout_groups(member_ids),
                    }
                )
            saved: Layout = {
                **saved_windows[0],
                "additional_windows": saved_windows[1:],
                "name": name.strip(),
                "saved_at": time.time(),
                "id": uuid4().hex,
            }
            await asyncio.to_thread(save_layout, saved)
            if data.get("exit"):
                return {"layout": saved["id"]}
            return {
                "tabs": sum(len(w["tabs"]) for w in saved_windows),
                "groups": sum(len(w["groups"]) for w in saved_windows),
                "conversations": len(hints_by_id),
            }

        history = await asyncio.to_thread(load_history)
        if action == "load":
            entries = []
            for item in history:
                previews = [
                    {"tabs": len(w["tabs"]), "groups": w["groups"], "panes": list(window_panes(w))}
                    for w in layout_windows(item)
                ]
                entries.append(
                    {
                        "id": item["id"],
                        "name": item["name"],
                        "saved_at": item["saved_at"],
                        **({"windows": previews} if len(previews) > 1 else previews[0]),
                    }
                )
            return {"history": entries}
        snapshot = next((item for item in history if item["id"] == data.get("layout")), None)
        if snapshot is None:
            raise web.HTTPConflict(text="This layout is no longer saved. Open Resume again.")
        windows = layout_windows(snapshot)
        multi = len(windows) > 1
        saved_panes = {pane["id"]: pane for w in windows for pane in window_panes(w)}
        if action == "attach":
            commands = data.get("hints")
            if (
                not isinstance(commands, dict)
                or not commands
                or not commands.keys() <= saved_panes.keys()
            ):
                raise LayoutError("Choose a saved pane.")
            for sid, hint in commands.items():
                pane = saved_panes[sid]
                agent = pane["agent"]
                if agent not in ("agy", "codex") or pane["conversation"]:
                    raise LayoutError("This pane already has a conversation or is unsupported.")
                parsed = parse_resume_hint(hint, agent) if isinstance(hint, str) else None
                if not parsed:
                    raise LayoutError(f"Paste a valid {agent} command for {pane['title']}.")
                pane["conversation"] = parsed
            await asyncio.to_thread(save_layout, snapshot)
            return {}
        if action == "capture":
            assert window is not None and isinstance(window_id, str)
            sid = data.get("pane")
            if not isinstance(sid, str) or sid not in saved_panes:
                raise LayoutError("Choose a saved pane.")
            if not any(
                w.get("source", window_id) == window_id
                and any(p["id"] == sid for p in window_panes(w))
                for w in windows
            ):
                raise LayoutError("Pane moved or closed.")
            pane = saved_panes[sid]
            agent = pane["agent"]
            if agent not in ("agy", "codex") or pane["conversation"]:
                raise LayoutError("This pane cannot be captured.")
            session = next(
                (s for t in window.tabs for s in t.sessions if s.session_id == sid), None
            )
            if not session:
                raise LayoutError("Pane moved or closed.")
            if not pane["path"]:
                raise LayoutError("Working directory unavailable. Left open.")
            pid = data.get("pid")
            if type(pid) is not int or pid <= 0:
                raise LayoutError("Missing agent process.")
            await self._refresh_sessions(force=True)

            def matches(*, idle: bool) -> bool:
                return (
                    not self._scan_error
                    and sid in self._window_sessions(window_id)
                    and any(
                        r["id"] == sid
                        and r["window_id"] == window_id
                        and r["agent_type"] == agent
                        and r["agent_pid"] == pid
                        and (not idle or r["agent_state"] == "idle")
                        for r in self._scan_cache[1]
                    )
                )

            if not matches(idle=False):
                raise LayoutError("Agent changed. Left open.")
            presaved: Conversation | None = None
            if agent == "codex":
                reference = await asyncio.to_thread(codex_session_id, pid)
                if reference and matches(idle=False):
                    presaved = {"agent": "codex", "reference": reference}
                    pane["conversation"] = presaved
                    await asyncio.to_thread(save_layout, snapshot)
            try:
                if not matches(idle=True):
                    raise LayoutError("Agent changed or busy. Left open.")
                captured = await asyncio.wait_for(
                    capture_exit(
                        self.connection, session, agent, lambda: matches(idle=True), pid, presaved
                    ),
                    timeout=15,
                )
            except Exception as error:
                reason = (
                    str(error)
                    if isinstance(error, LayoutError)
                    else "Exit unconfirmed. Check the pane."
                )
                if presaved:
                    return {"warning": reason}
                raise LayoutError(reason) from error
            if not presaved:
                pane["conversation"] = captured
                await asyncio.to_thread(save_layout, snapshot)
            if agent == "codex":
                # A late terminal device reply can land in the shell's editable input.
                with contextlib.suppress(asyncio.TimeoutError):
                    text = await asyncio.wait_for(self._screen_text(session), timeout=1)
                    if text and re.search(r"64;1;2;4;6(?:;[0-9]{1,3})+c[^\n]*$", text.rstrip()):
                        return {
                            "warning": "Exited. Check the shell for stray numbers before typing."
                        }
            return {}
        if "panes" in data:
            ids = data["panes"]
            if (
                action != "restore"
                or not isinstance(ids, list)
                or not ids
                or not all(isinstance(i, str) for i in ids)
                or len(set(ids)) != len(ids)
                or not set(ids) <= saved_panes.keys()
            ):
                raise LayoutError("Choose panes from this saved layout.")
            keep = set(ids)
            windows = [part for w in windows if (part := select_panes(w, keep))["tabs"]]
            saved_panes = {i: p for i, p in saved_panes.items() if i in keep}
        conversations = {i: pane for i, pane in saved_panes.items() if pane["conversation"]}
        selected = data.get("selected")
        if (
            not isinstance(selected, list)
            or not all(isinstance(i, str) for i in selected)
            or len(set(selected)) != len(selected)
            or not set(selected) <= conversations.keys()
            or (action == "resume" and len(selected) != 1)
        ):
            raise LayoutError("Choose saved conversations to resume.")
        for pane_id in selected:
            conversation = saved_panes[pane_id]["conversation"]
            assert conversation is not None
            resume_command(conversation)
        warnings: list[str] = []
        targets = [saved_panes[selected[0]]] if action == "resume" else saved_panes.values()
        profiles = {}
        for pane in targets:
            path = pane["path"]
            if not path or not await asyncio.to_thread(os.path.isdir, path):
                label = path or pane["title"]
                warning = f"{label}: folder unavailable. Opened in the home directory."
                if warning not in warnings:
                    warnings.append(warning)
                path = _HOME_DIR
            profiles[pane["id"]] = pane_profile(path)

        assert window is not None
        destinations: dict[str, str] = {}
        if action == "resume":
            tab = await window.async_create_tab(profile_customizations=profiles[selected[0]])
            if tab is None or not tab.sessions:
                raise LayoutError("iTerm2 could not create a tab for the conversation.")
            restored = {selected[0]: tab.sessions[0]}
        else:
            restore_positions = data.get("positions", True)
            if not isinstance(restore_positions, bool):
                raise LayoutError("Invalid window placement option.")
            screens = []
            if multi and restore_positions:
                screens = await asyncio.to_thread(visible_screens)
                if not screens:
                    warnings.append("Could not check displays. Used iTerm2 window placement.")
            restored = {}
            for part in windows:
                target = window
                if multi:
                    first = next(window_panes(part))
                    created = await iterm2.window.Window.async_create(
                        self.connection, profile_customizations=profiles[first["id"]]
                    )
                    if created is None or not created.tabs:
                        raise LayoutError(
                            "Could not create a window. Check any windows already opened."
                        )
                    target = created
                    if screens:
                        try:
                            await target.async_set_frame(visible_frame(part, screens))
                        except Exception:
                            warnings.append("Could not restore a window position.")
                opened = await restore_tabs(target, part, profiles, warnings, new_window=multi)
                restored.update(opened)
                if multi:
                    for session in opened.values():
                        destinations[session.session_id] = target.window_id
            async with self._scan_lock:
                app = await iterm2.app.async_get_app(self.connection)
                if app is not None:
                    self._index_layout(app)
                self._restore_layout_groups([g for w in windows for g in w["groups"]], restored)
                if not self._save_sidebar():
                    warnings.append("Could not save custom groups for the next monitor restart.")

        if selected:
            assert isinstance(window_id, str)
            queue = self._resume_queue = ResumeQueue(
                window_id, len(selected), destinations=destinations
            )
            queue.gate.set()
            chosen = set(selected)
            steps = [(restored[i], pane) for i, pane in conversations.items() if i in chosen]
            self._spawn_detached(self._run_resumes(queue, steps))
        self._spawn_detached(self._refresh_sessions(force=True))
        return {"warnings": warnings}

    def _resume_changed(self, queue: ResumeQueue) -> None:
        self._spawn_detached(self._broadcast_sse("sessions-changed", window_id=queue.window))

    async def _wait_ready(
        self, session: iterm2.session.Session, conversation: Conversation, queue: ResumeQueue
    ) -> None:
        agent = conversation["agent"]
        expected = shlex.split(resume_command(conversation))
        sent = time.monotonic()
        while True:
            await asyncio.sleep(0.5)
            if queue.stopped:
                return
            await self._refresh_sessions()
            observed, rows = self._scan_cache
            if self._scan_error or observed <= sent:
                continue
            pid = next(
                (
                    r["agent_pid"]
                    for r in rows
                    if r["id"] == session.session_id
                    and r["window_id"] == queue.target
                    and r["agent_type"] == agent
                ),
                0,
            )
            if pid <= 0:
                continue
            if agent not in ("codex", "agy"):
                return
            args = await asyncio.to_thread(foreground_arguments, pid, agent)
            if args is None:
                prompt = await async_get_last_prompt(self.connection, session.session_id)
                if not prompt or prompt.state != PromptState.RUNNING:
                    continue
                if shlex.split(prompt.command or "") != expected:
                    continue
            elif args != expected[1:]:
                continue
            if resume_ready(agent, await self._screen_text(session) or ""):
                return

    async def _run_resumes(
        self, queue: ResumeQueue, steps: list[tuple[iterm2.session.Session, Pane]]
    ) -> None:
        failures = 0
        try:
            for index, (session, pane) in enumerate(steps, 1):
                await asyncio.wait_for(queue.gate.wait(), timeout=300)
                if queue.stopped or queue.window not in (self._window_ids or ()):
                    queue.stopped = True
                    break
                conversation = pane["conversation"]
                assert conversation
                queue.index, queue.agent, queue.issue = index, conversation["agent"], ""
                queue.session_id = session.session_id
                self._resume_changed(queue)

                def allowed(session: iterm2.session.Session = session) -> bool:
                    return not queue.stopped and session.session_id in self._window_sessions(
                        queue.target
                    )

                try:
                    queue.issue = await asyncio.wait_for(
                        resume_in_pane(self.connection, session, pane, allowed), timeout=8
                    )
                    if not queue.issue:
                        await asyncio.wait_for(
                            self._wait_ready(session, conversation, queue), timeout=15
                        )
                except Exception:
                    queue.issue = "Startup unconfirmed. Check the pane."
                if queue.issue and not queue.stopped:
                    failures += 1
                    queue.gate.clear()
                    self._resume_changed(queue)
                    await asyncio.wait_for(queue.gate.wait(), timeout=300)
                if queue.stopped:
                    break
                if index < queue.total:
                    await asyncio.sleep(0.5)
        except asyncio.TimeoutError:
            queue.stopped = True
        finally:
            self._resume_queue = None
            self._resume_changed(queue)
            message = "Resume stopped." if queue.stopped else "Resume complete."
            if failures:
                message += f" {failures} unconfirmed."
            await self._broadcast_sse("resume-finished", message, window_id=queue.window)

    def _load_sidebar(self, path: Path) -> None:
        self._sidebar_path = path
        try:
            saved: SidebarState = json.loads(path.read_text())
            groups = saved["groups"]
            if not isinstance(groups, dict) or any(
                not isinstance(group, dict)
                or not all(
                    isinstance(group.get(key), str) for key in ("id", "root_repo", "name", "color")
                )
                for group in groups.values()
            ):
                raise ValueError("Invalid saved groups")
            memberships = {i: group for i, group in saved["memberships"].items() if group in groups}
            order = {(root, group): items for root, group, items in saved["order"]}
        except FileNotFoundError:
            return
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            print(f"iterm-agents: sidebar state load failed ({type(error).__name__})", flush=True)
        else:
            self._groups, self._session_group_ids, self._item_order = groups, memberships, order

    def _save_sidebar(self) -> bool:
        if self._sidebar_path is None:
            return True
        state: SidebarState = {
            "groups": self._groups,
            "memberships": self._session_group_ids,
            "order": [(root, group, items) for (root, group), items in self._item_order.items()],
        }
        try:
            write_json(self._sidebar_path, state)
        except OSError as error:
            print(f"iterm-agents: sidebar state save failed ({type(error).__name__})", flush=True)
            return False
        return True

    def _prune_groups(self) -> None:
        used = set(self._session_group_ids.values())
        self._groups = {key: group for key, group in self._groups.items() if key in used}

    def _group_for_row(self, row: SessionRow) -> SessionGroup | None:
        group = self._groups.get(self._session_group_ids.get(row["id"], ""))
        if group is not None and group["root_repo"] == row.get("root_repo", ""):
            return group
        return None

    @staticmethod
    def _sidebar_key(row: SessionRow, group: SessionGroup | None) -> str:
        return f"group:{group['id']}" if group else f"session:{row['id']}"

    def _sidebar_order(self) -> dict[tuple[str, str], list[str]]:
        """List the top-level items in each repo and the sessions inside each group."""
        items_by_scope: dict[tuple[str, str], dict[str, None]] = {}
        for row in self._scan_cache[1]:
            repo = row.get("root_repo", "")
            group = self._group_for_row(row)
            items_by_scope.setdefault((repo, ""), {})[self._sidebar_key(row, group)] = None
            if group is not None:
                members = items_by_scope.setdefault((repo, group["id"]), {})
                members[self._sidebar_key(row, None)] = None
        order = {}
        for scope, items in items_by_scope.items():
            saved = [key for key in self._item_order.get(scope, []) if key in items]
            order[scope] = list(dict.fromkeys([*saved, *items]))
        return order

    async def _close_group(
        self, group_id: str, confirmed: object, rows: dict[str, SessionRow]
    ) -> web.Response:
        if (
            not isinstance(confirmed, list)
            or not confirmed
            or not all(isinstance(session, str) for session in confirmed)
        ):
            raise web.HTTPBadRequest(text="Expected confirmed session IDs")
        if group_id:
            members = [
                row["id"]
                for row in rows.values()
                if (group := self._group_for_row(row)) is not None and group["id"] == group_id
            ]
        else:
            members = list(dict.fromkeys(confirmed))
            if not set(members) <= rows.keys():
                raise web.HTTPConflict(text="Selected sessions changed")
        if sorted(confirmed) != sorted(members):
            raise web.HTTPConflict(text="Group membership changed")
        if self._closing_sessions.intersection(members):
            raise web.HTTPConflict(text="Some sessions are already being closed")

        self._closing_sessions.update(members)
        try:
            result = await iterm2.rpc.async_close(  # type: ignore[no-untyped-call]
                self.connection, sessions=members, force=False
            )
            statuses = result.close_response.statuses
            if len(statuses) != len(members):
                raise web.HTTPBadGateway(text="iTerm2 did not confirm the close result")
            closed = sum(status == iterm2.api_pb2.CloseResponse.OK for status in statuses)
        finally:
            self._closing_sessions.difference_update(members)
        self._spawn_detached(self._refresh_sessions(force=True))
        return web.json_response({"closed": closed, "total": len(members)})

    async def _move_session_into_tab(
        self,
        source_id: str,
        destination_ids: list[str],
        *,
        window_id: str,
        before: bool,
    ) -> bool:
        app = await iterm2.app.async_get_app(self.connection)
        source = app.get_session_by_id(source_id, include_buried=False) if app else None
        destination_id = destination_ids[-1]
        destination = app.get_session_by_id(destination_id, include_buried=False) if app else None
        if app is None or source is None or destination is None:
            raise web.HTTPNotFound(text="A session is no longer available.")
        source_window, source_tab = app.get_window_and_tab_for_session(source)
        destination_window, destination_tab = app.get_window_and_tab_for_session(destination)
        if window_id and any(
            window is None or window.window_id != window_id
            for window in (source_window, destination_window)
        ):
            raise web.HTTPConflict(text="A pane moved to another window.")
        if source_tab is None or destination_tab is None:
            raise web.HTTPConflict(text="A session no longer belongs to a tab.")
        if not set(destination_ids) <= {pane.session_id for pane in destination_tab.sessions}:
            raise web.HTTPConflict(text="Drop onto a session card to choose the destination tab.")
        above_id, below_id = (source_id, destination_id) if before else (destination_id, source_id)
        if source_tab.tab_id == destination_tab.tab_id and _panes_are_stacked(
            destination_tab.root,
            above_id,
            below_id,
        ):
            return False
        # iTerm2 can report a native tab's tmux window ID as the string "-1".
        if any(tab.tmux_window_id not in (None, "-1") for tab in (source_tab, destination_tab)):
            raise web.HTTPUnprocessableEntity(text="Move tmux panes from iTerm2.")

        destination_tab_id = destination_tab.tab_id
        # iTerm2's move_session reverses the before flag for top-to-bottom splits.
        await app.async_move_session(source, destination, split_vertically=False, before=not before)
        # iTerm2 can decline a split without returning an RPC error.
        result = await iterm2.rpc.async_list_sessions(self.connection)  # type: ignore[no-untyped-call]
        for window in result.list_sessions_response.windows:
            for tab in window.tabs:
                if tab.tab_id == destination_tab_id:
                    root = iterm2.session.Splitter.from_node(  # type: ignore[no-untyped-call]
                        tab.root,
                        self.connection,
                    )
                    if _panes_are_stacked(root, above_id, below_id):
                        return True
        raise web.HTTPBadGateway(text="iTerm2 did not confirm the pane move.")

    async def _move_group_pane(
        self,
        group: SessionGroup | None,
        source_id: str,
        destination_id: object,
        before: object,
        rows: dict[str, SessionRow],
        window_id: str,
    ) -> bool:
        if not source_id or not isinstance(destination_id, str) or source_id == destination_id:
            raise web.HTTPBadRequest(text="Expected two distinct sessions.")
        if not isinstance(before, bool):
            raise web.HTTPBadRequest(text="Expected a before flag.")
        if source_id not in rows or (destination_id and destination_id not in rows):
            raise web.HTTPNotFound(text="A session is no longer available.")
        if group is None or rows[source_id].get("root_repo", "") != group["root_repo"]:
            raise web.HTTPConflict(text="The destination must still be in a group in this repo.")
        scope = (group["root_repo"], group["id"])
        source_key = f"session:{source_id}"
        items = [item for item in self._sidebar_order().get(scope, []) if item != source_key]
        members = [key for item in items if (key := item.removeprefix("session:")) in rows]
        if not members or (destination_id and destination_id not in members):
            raise web.HTTPConflict(text="The destination is no longer in that group.")
        destinations = [destination_id] if destination_id else members
        if self._layout_lock.locked() or self._closing_sessions.intersection(
            [source_id, *destinations]
        ):
            raise web.HTTPConflict(text="A layout or close operation is already running.")
        self._moving_group_pane = True
        try:
            async with self._layout_lock:
                moved = await asyncio.wait_for(
                    self._move_session_into_tab(
                        source_id, destinations, window_id=window_id, before=before
                    ),
                    6,
                )
        except iterm2.capabilities.AppVersionTooOld as error:
            raise web.HTTPNotImplemented(text="Upgrade iTerm2 to move panes.") from error
        except web.HTTPException:
            raise
        except Exception as error:
            raise web.HTTPBadGateway(text="iTerm2 did not confirm the pane move.") from error
        finally:
            self._moving_group_pane = False
        self._session_group_ids[source_id] = group["id"]
        anchor = items.index(f"session:{destinations[-1]}")
        items.insert(anchor if before else anchor + 1, source_key)
        self._item_order[scope] = items
        return moved

    def _group_for_edit(self, group: SessionGroup, rows: dict[str, SessionRow]) -> SessionGroup:
        # Keep a split group intact until a window changes its appearance or position.
        old_id = group["id"]
        members = {sid for sid, gid in self._session_group_ids.items() if gid == old_id}
        if members <= rows.keys():
            return group
        new_id = uuid4().hex
        root = group["root_repo"]
        order = self._sidebar_order()
        items = order[(root, "")]
        items.insert(items.index(f"group:{old_id}") + 1, f"group:{new_id}")
        self._item_order[(root, "")] = items
        local = members & rows.keys()
        self._item_order[(root, new_id)] = [
            key for key in order[(root, old_id)] if key.removeprefix("session:") in local
        ]
        for sid in local:
            self._session_group_ids[sid] = new_id
        self._groups[new_id] = {**group, "id": new_id}
        return self._groups[new_id]

    async def _handle_group(self, request: web.Request) -> web.Response:
        """Edit repo-scoped groups of live session cards."""
        if request.content_type != "application/json":
            raise web.HTTPUnsupportedMediaType()
        try:
            data = await request.json()
        except ValueError as error:
            raise web.HTTPBadRequest(text="Invalid JSON") from error
        if not isinstance(data, dict):
            raise web.HTTPBadRequest(text="Expected an object")

        action = data.get("action")
        window_id = data.get("window", "")
        session_id = data.get("session", "")
        group_id = data.get("group", "")
        name = data.get("name", "")
        color = data.get("color", "")
        fields = (action, window_id, session_id, group_id, name, color)
        if not all(isinstance(v, str) for v in fields):
            raise web.HTTPBadRequest(text="Expected text fields")
        name = name.strip()
        if action in ("create", "rename") and not 1 <= len(name) <= 40:
            raise web.HTTPBadRequest(text="Group names must be 1 to 40 characters")
        if action in ("create", "recolor") and not re.fullmatch(r"#[0-9a-f]{6}", color):
            raise web.HTTPBadRequest(text="Invalid group color")

        if action in ("close", "move-pane") and request.headers.get("Origin") != self.url.rstrip(
            "/"
        ):
            raise web.HTTPForbidden(text="This action must come from the Agents panel.")
        if self._moving_group_pane:
            raise web.HTTPConflict(text="A pane move is already running.")
        live = self._window_sessions(window_id) if window_id else None
        by_id = {r["id"]: r for r in self._scan_cache[1] if live is None or r["id"] in live}
        local_groups = {
            group["id"] for row in by_id.values() if (group := self._group_for_row(row))
        }
        group = self._groups.get(group_id) if group_id in local_groups else None
        if action == "close":
            return await self._close_group(group_id, data.get("sessions"), by_id)

        pane_moved = None
        if action == "move-pane":
            pane_moved = await self._move_group_pane(
                group,
                session_id,
                data.get("destination", ""),
                data.get("before", False),
                by_id,
                window_id,
            )
        elif action in ("create", "move"):
            ids = data.get("sessions", [session_id])
            if not isinstance(ids, list) or not ids or not all(isinstance(i, str) for i in ids):
                raise web.HTTPBadRequest(text="Expected session IDs")
            if any(i not in by_id for i in ids):
                raise web.HTTPNotFound(text="Session is no longer available")
            rows = [by_id[i] for i in ids]
            row = rows[0]
            repo = row.get("root_repo", "")
            if any(r.get("root_repo", "") != repo for r in rows):
                raise web.HTTPConflict(text="Sessions must share a repo")
            if action == "create":
                group_id = uuid4().hex
                scope = (repo, "")
                items = self._sidebar_order()[scope]
                anchor = self._sidebar_key(row, self._group_for_row(row))
                items.insert(items.index(anchor) + 1, f"group:{group_id}")
                self._item_order[scope] = items
                self._groups[group_id] = {
                    "id": group_id,
                    "root_repo": repo,
                    "name": name,
                    "color": color,
                }
            elif group_id and (group is None or group["root_repo"] != repo):
                raise web.HTTPConflict(text="That group is no longer in this repo")
            for moved in ids:
                if group_id:
                    self._session_group_ids[moved] = group_id
                else:
                    self._session_group_ids.pop(moved, None)
        elif action == "reorder":
            target, before = data.get("target"), data.get("before")
            if not isinstance(target, str) or not isinstance(before, bool):
                raise web.HTTPBadRequest(text="Expected a target item and a before flag")
            if not session_id and group is None:
                raise web.HTTPNotFound(text="Group is no longer available")
            source = f"session:{session_id}" if session_id else f"group:{group_id}"
            local_keys = {f"session:{i}" for i in by_id} | {f"group:{i}" for i in local_groups}
            if source not in local_keys or target not in local_keys:
                raise web.HTTPConflict(text="Item is no longer in this window")
            for scope, items in self._sidebar_order().items():
                if source in items and target in items:
                    if source != target:
                        if not session_id and group is not None:
                            group = self._group_for_edit(group, by_id)
                            source = f"group:{group['id']}"
                        if source in items:
                            items.remove(source)
                        items.insert(items.index(target) + (0 if before else 1), source)
                        self._item_order[scope] = items
                    break
            else:
                raise web.HTTPConflict(text="Items must be available in the same repo or group")
        elif action in ("rename", "recolor", "ungroup"):
            if group is None:
                raise web.HTTPNotFound(text="Group is no longer available")
            if action != "ungroup":
                group = self._group_for_edit(group, by_id)
            if action == "rename":
                group["name"] = name
            elif action == "recolor":
                group["color"] = color
            else:
                self._session_group_ids = {
                    session: key
                    for session, key in self._session_group_ids.items()
                    if key != group_id or session not in by_id
                }
        else:
            raise web.HTTPBadRequest(text="Unknown group action")

        self._prune_groups()
        self._publish_sessions()
        if not self._save_sidebar():
            raise web.HTTPInsufficientStorage(text="Could not save groups for the next restart.")
        if pane_moved is not None:
            return web.json_response({"moved": pane_moved})
        return web.Response(status=204)

    async def _screen_text(self, session: iterm2.session.Session) -> str | None:
        """The session's visible screen as text, or None when the read fails."""
        async with self._scan_rpc_gate:
            try:
                screen = await session.async_get_screen_contents()
                # iTerm uses NULs for blank terminal cells.
                return "\n".join(
                    screen.line(index).string.replace("\0", " ")
                    for index in range(screen.number_of_lines)
                )
            except Exception:
                return None

    async def _screen_hint_state(
        self,
        session: iterm2.session.Session,
        agent_type: AgentType,
        agent_state: str,
    ) -> str:
        """Upgrade an idle session while its live-turn hint is on screen."""
        text = await self._screen_text(session)
        if not text or text.isspace():
            return AgentState.UNKNOWN.value
        if screen_shows_active_turn(agent_type, text):
            return AgentState.RUNNING.value
        return agent_state

    async def _cursor_state_from_screen(
        self, session: iterm2.session.Session, agent: AgentInfo
    ) -> str:
        """Upgrade an idle Cursor session only while its footer is still moving."""
        text = await self._screen_text(session)
        if not text or text.isspace():
            return AgentState.UNKNOWN.value
        signature = cursor_activity_signature(text)
        session_id = session.session_id
        now = time.monotonic()
        if signature is None:
            self._cursor_footer.pop(session_id, None)
            return agent.state.value
        previous = self._cursor_footer.get(session_id)
        if previous is None or previous[:2] != (agent.pid, signature):
            self._cursor_footer[session_id] = (agent.pid, signature, now)
            return AgentState.RUNNING.value
        if cursor_turn_is_live(signature, previous[1], now - previous[2]):
            return AgentState.RUNNING.value
        return agent.state.value
