"""Save iTerm windows and rebuild their tabs with fresh terminal sessions."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shlex
import subprocess
from collections.abc import Callable, Iterator
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TypedDict, TypeGuard, cast

from iterm2.connection import Connection
from iterm2.profile import InitialWorkingDirectory, LocalWriteOnlyProfile, Profile
from iterm2.prompt import PromptState, async_get_last_prompt, async_get_prompt_by_id
from iterm2.screen import ScreenContents
from iterm2.session import Session, Splitter
from iterm2.transaction import Transaction
from iterm2.util import Frame, Point, Size
from iterm2.window import Window

from iterm_agents.processes import foreground_agent
from iterm_agents.screen_signals import codex_exit_staged, empty_agent_prompt


class LayoutError(ValueError):
    """A layout operation the panel can explain to the user."""


class Conversation(TypedDict):
    agent: str
    reference: str


class Pane(TypedDict):
    agent: str
    id: str
    title: str
    path: str
    size: list[int]
    conversation: Conversation | None


class Split(TypedDict):
    vertical: bool
    children: list[Pane | Split]


class TabLayout(TypedDict):
    root: Pane | Split
    active: str


class GroupLayout(TypedDict):
    name: str
    color: str
    root_repo: str
    members: list[str]


class WindowLayout(TypedDict):
    source: str
    origin: list[int]
    size: list[int]
    active_tab: int
    tabs: list[TabLayout]
    groups: list[GroupLayout]


class Layout(WindowLayout):
    name: str
    saved_at: float
    id: str
    # The first window stays at the top level for older monitors.
    additional_windows: list[WindowLayout]


def layout_windows(layout: Layout) -> list[WindowLayout]:
    return [layout, *layout.get("additional_windows", [])]


def window_panes(window: WindowLayout) -> Iterator[Pane]:
    for tab in window["tabs"]:
        yield from panes(tab["root"])


_RESUME = {"devin": "-r", "codex": "resume", "claude": "--resume", "agy": "--conversation"}
_UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
_SESSION_ID = re.compile(rf"Session ID:\s*({_UUID})", re.IGNORECASE)


def resume_command(conversation: Conversation) -> str:
    agent, reference = conversation["agent"], conversation["reference"]
    if (
        agent not in _RESUME
        or not 1 <= len(reference) <= 120
        or not reference.isprintable()
        or reference.startswith("-")
        or not reference.strip()
        or (agent in ("devin", "agy") and not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*", reference))
    ):
        raise LayoutError(
            "Enter a resume command for a specific Devin, Codex, agy, or Claude session."
        )
    return shlex.join((agent, _RESUME[agent], reference))


def parse_resume_hint(hint: str, agent: str = "") -> Conversation | None:
    """Extract a conversation reference from one CLI hint or a pasted command."""
    line = hint.strip(" \t│┃║╭╮╰╯")
    line = re.sub(r"^(?:To continue this session, run:?|Resume this session with:)\s+", "", line)
    if agent in ("codex", "claude") and (match := _SESSION_ID.fullmatch(line)):
        return {"agent": agent, "reference": match[1]}
    line = re.split(r"\s+resumes this session\b", line, maxsplit=1)[0]
    if len(line) > 256 or not line.isprintable():
        return None
    try:
        parts = shlex.split(line)
    except ValueError:
        return None
    if len(parts) == 2 and parts[0] == "agy" and "=" in parts[1]:
        parts = ["agy", *parts[1].split("=", 1)]
    if len(parts) != 3:
        return None
    name, option, reference = parts
    if agent and name != agent:
        return None
    if _RESUME.get(name) != option and (name, option) not in {
        ("agy", "--resume"),
        ("agy", "-r"),
        ("devin", "--resume"),
        ("claude", "-r"),
    }:
        return None
    conversation: Conversation = {"agent": name, "reference": reference}
    try:
        resume_command(conversation)
    except LayoutError:
        return None
    return conversation


def is_split(node: Pane | Split) -> TypeGuard[Split]:
    return "children" in node


def panes(node: Pane | Split) -> Iterator[Pane]:
    if is_split(node):
        for child in node["children"]:
            yield from panes(child)
    else:
        yield cast(Pane, node)


def capture_tree(splitter: Splitter, metadata: dict[str, Pane]) -> Pane | Split:
    children = [
        capture_tree(child, metadata) if isinstance(child, Splitter) else metadata[child.session_id]
        for child in splitter.children
    ]
    if not children:
        raise LayoutError("The window has an empty tab. Close it and try again.")
    if len(children) == 1:
        return children[0]
    return {"vertical": splitter.vertical, "children": children}


def layout_path() -> Path:
    return Path.home() / "Library/Application Support/iterm-agents/layout.json"


def load_history() -> list[Layout]:
    path = layout_path()
    try:
        with path.open() as stream:
            latest = json.load(stream)
            history = latest.pop("history", [])
            latest.setdefault("saved_at", os.fstat(stream.fileno()).st_mtime)
            latest.setdefault("name", "")
            return [latest, *history]
    except FileNotFoundError:
        return []
    except (ValueError, AttributeError, TypeError) as error:
        raise LayoutError("Could not read layout history. Check layout.json.") from error


def save_layout(layout: Layout) -> None:
    # Keep the latest snapshot at the top level for older monitors.
    history = load_history()
    for index, old in enumerate(history):
        if old["id"] == layout["id"]:
            history[index] = layout
            break
    else:
        history.insert(0, layout)
    write_json(layout_path(), {**history[0], "history": history[1:30]})


def _extent(node: Pane | Split, axis: int) -> int:
    if not is_split(node):
        return max(1, cast(Pane, node)["size"][axis])
    combine = sum if node["vertical"] == (axis == 0) else max
    return combine(_extent(child, axis) for child in node["children"])


def _prune(node: Pane | Split, keep: set[str], size: list[int]) -> Pane | Split | None:
    if not is_split(node):
        pane = cast(Pane, node)
        return {**pane, "size": size} if pane["id"] in keep else None

    children = [child for child in node["children"] if any(p["id"] in keep for p in panes(child))]
    if not children:
        return None
    if len(children) == 1:
        return _prune(children[0], keep, size)

    # Divide the freed space in proportion to each surviving branch's original span.
    axis = 0 if node["vertical"] else 1
    spans = [_extent(child, axis) for child in children]
    total = sum(spans)
    result: list[Pane | Split] = []
    offset = used = 0
    for child, span in zip(children, spans, strict=True):
        child_size = size.copy()
        offset += span
        edge = round(size[axis] * offset / total)
        child_size[axis] = edge - used
        used = edge
        branch = _prune(child, keep, child_size)
        assert branch is not None
        result.append(branch)
    return {"vertical": node["vertical"], "children": result}


def select_panes(layout: WindowLayout, keep: set[str]) -> WindowLayout:
    """Rebuild only the selected tabs, panes and group memberships."""
    tabs: list[TabLayout] = []
    active_tab = 0
    for index, tab in enumerate(layout["tabs"]):
        root = tab["root"]
        if not all(p["id"] in keep for p in panes(root)):
            subset = _prune(root, keep, [_extent(root, 0), _extent(root, 1)])
            if subset is None:
                continue
            root = subset
        if index == layout["active_tab"]:
            active_tab = len(tabs)
        active = tab["active"] if tab["active"] in keep else next(panes(root))["id"]
        tabs.append({"root": root, "active": active})
    groups: list[GroupLayout] = []
    for group in layout["groups"]:
        members = [member for member in group["members"] if member in keep]
        if members:
            groups.append({**group, "members": members})
    return {**layout, "tabs": tabs, "active_tab": active_tab, "groups": groups}


def write_json(path: Path, data: object) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(data, stream)
            stream.flush()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def pane_profile(path: str) -> LocalWriteOnlyProfile:
    profile = LocalWriteOnlyProfile()  # type: ignore[no-untyped-call]
    profile.set_use_custom_command(Profile.USE_CUSTOM_COMMAND_DISABLED)
    profile.set_initial_directory_mode(InitialWorkingDirectory.INITIAL_WORKING_DIRECTORY_CUSTOM)
    profile.set_custom_directory(path)
    return profile


async def fill_split(
    node: Pane | Split,
    first: Session,
    profiles: dict[str, LocalWriteOnlyProfile],
    restored: dict[str, Session],
) -> None:
    """Create siblings before adding any perpendicular splits inside them."""
    if not is_split(node):
        restored[cast(Pane, node)["id"]] = first
        return
    children = node["children"]
    anchors = [first]
    for child in children[1:]:
        new = await anchors[-1].async_split_pane(
            vertical=node["vertical"],
            profile_customizations=profiles[next(panes(child))["id"]],
        )
        anchors.append(new)
    for child, anchor in zip(children, anchors, strict=True):
        await fill_split(child, anchor, profiles, restored)


def visible_screens() -> list[list[int]]:
    script = """
        ObjC.import('AppKit');
        JSON.stringify($.NSScreen.screens.js.map(screen => {
          const {origin, size} = screen.visibleFrame;
          return [origin.x, origin.y, size.width, size.height];
        }))
    """
    try:
        output = subprocess.check_output(
            ["/usr/bin/osascript", "-l", "JavaScript", "-e", script],
            timeout=3,
            stderr=subprocess.DEVNULL,
        )
        screens: list[list[int]] = json.loads(output)
        return screens
    except (OSError, subprocess.SubprocessError, ValueError):
        return []


def visible_frame(layout: WindowLayout, screens: list[list[int]]) -> Frame:
    x, y = layout["origin"]
    width, height = layout["size"]

    def overlap(screen: list[int]) -> int:
        left, bottom, w, h = screen
        dx = min(x + width, left + w) - max(x, left)
        dy = min(y + height, bottom + h) - max(y, bottom)
        return max(0, dx) * max(0, dy)

    left, bottom, w, h = max(screens, key=overlap)
    width, height = min(width, w), min(height, h)
    x = max(left, min(x, left + w - width))
    y = max(bottom, min(y, bottom + h - height))
    return Frame(Point(x, y), Size(width, height))


async def restore_tabs(
    window: Window,
    layout: WindowLayout,
    profiles: dict[str, LocalWriteOnlyProfile],
    warnings: list[str],
    *,
    new_window: bool = False,
) -> dict[str, Session]:
    tabs = layout["tabs"]
    restored: dict[str, Session] = {}
    for index, saved_tab in enumerate(tabs, start=0 if new_window else len(window.tabs)):
        root = saved_tab["root"]
        tab = (
            window.tabs[0]
            if index == 0 and new_window
            else await window.async_create_tab(
                index=index, profile_customizations=profiles[next(panes(root))["id"]]
            )
        )
        if tab is None or not tab.sessions:
            raise LayoutError("iTerm2 could not open a saved tab in this window.")
        await fill_split(root, tab.sessions[0], profiles, restored)
        if is_split(root):
            for pane in panes(root):
                restored[pane["id"]].preferred_size = Size(*pane["size"])
            try:
                await tab.async_update_layout()
            except Exception:
                if "iTerm2 could not restore the saved pane sizes." not in warnings:
                    warnings.append("iTerm2 could not restore the saved pane sizes.")
        if saved_tab["active"] in restored:
            await restored[saved_tab["active"]].async_activate(
                select_tab=False, order_window_front=False
            )
    active_tab = tabs[layout["active_tab"]]
    active_pane = active_tab["active"] or next(panes(active_tab["root"]))["id"]
    await restored[active_pane].async_activate()
    return restored


async def resume_in_pane(
    connection: Connection, session: Session, pane: Pane, allowed: Callable[[], bool]
) -> str:
    """Send once, only to an untouched prompt in the newly restored pane."""
    conversation = pane["conversation"]
    assert conversation is not None
    command = resume_command(conversation)
    path = pane["path"]
    for _ in range(20):
        prompt = await async_get_last_prompt(connection, session.session_id)
        if prompt is not None:
            if prompt.state != PromptState.EDITING or prompt.command:
                return "Shell busy or input present."
            directory = prompt.working_directory
            if not path:
                return "Saved directory unavailable."
            if directory is not None and await asyncio.to_thread(os.path.samefile, directory, path):
                async with Transaction(connection):
                    current = await async_get_last_prompt(connection, session.session_id)
                    if (
                        not allowed()
                        or not current
                        or current.unique_id != prompt.unique_id
                        or current.working_directory != prompt.working_directory
                        or current.state != PromptState.EDITING
                        or current.command
                    ):
                        return "Pane changed."
                    await session.async_send_text(command + "\n", suppress_broadcast=True)
                return ""
        await asyncio.sleep(0.25)
    return "Check the saved directory and iTerm2 Shell Integration."


def exit_hint(output: str, agent: str) -> Conversation | None:
    """Only accept the CLI's final, specific exit instruction."""
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    if not lines:
        return None
    if agent == "codex":
        if re.match(r"^Token usage: total=[0-9,]+ input=[0-9,]+ ", lines[-1]):
            lines.pop()
        if lines and lines[-1].startswith("Or run codex resume --all and select "):
            lines.pop()
        if not lines:
            return None
        command = lines[-1]
        if match := _SESSION_ID.fullmatch(command):
            return {"agent": agent, "reference": match[1]}
        if len(lines) > 1 and lines[-2] in ("To continue this session, run:", "To reconnect, run:"):
            command = lines[-2] + " " + command
        match = re.fullmatch(
            rf"To (?:continue this session|reconnect), run:? +codex resume ({_UUID})",
            command,
            re.IGNORECASE,
        )
        if match:
            return {"agent": agent, "reference": match[1]}
    if agent == "agy":
        # A shell hook may print a status line before iTerm marks the next prompt.
        marker = "Resume with -c (or command below):"
        if lines.count(marker) == 1 and marker in lines[-3:-1]:
            commands = [hint for line in lines if (hint := parse_resume_hint(line, agent))]
            if len(commands) == 1:
                return parse_resume_hint(lines[lines.index(marker) + 1], agent)
    return None


def _exit_references(lines: list[str], agent: str) -> set[str]:
    return {
        hint["reference"]
        for end in range(1, len(lines) + 1)
        if (hint := exit_hint("\n".join(lines[max(0, end - 2) : end]), agent))
    }


async def finished_hint(
    connection: Connection, session: Session, agent: str, prompt_id: str, next_line: int
) -> Conversation | None:
    previous = await async_get_prompt_by_id(connection, session.session_id, prompt_id)
    if not previous or previous.state != PromptState.FINISHED:
        return None
    span = previous.output_range
    # iTerm can include the next prompt in the finished output range.
    end = min(next_line, span.end.y + int(span.end.x > 0))
    start = max(span.start.y, end - 12)
    if end <= start:
        return None
    recent = await session.async_get_contents(start, end - start)
    output = "".join(line.string.rstrip("\0") + ("\n" if line.hard_eol else "") for line in recent)
    hint = exit_hint(output, agent)
    if hint and agent == "codex" and len(_exit_references(output.splitlines(), agent)) > 1:
        return None
    return hint


def _codex_cursor(screen: ScreenContents, *, staged: bool) -> bool:
    # The cursor is absolute, including scrollback. A slash-menu entry is not input.
    cursor = screen.cursor_coord
    row = cursor.y - screen.windowed_coord_range.coordRange.start.y
    if not 0 <= row < screen.number_of_lines:
        return False
    line = screen.line(row).string.replace("\0", " ").rstrip()
    if staged:
        return line.lstrip() == "\u203a /exit" and cursor.x == len(line)
    return line.lstrip().startswith("\u203a") and cursor.x == line.index("\u203a") + 2


async def capture_exit(
    connection: Connection,
    session: Session,
    agent: str,
    allowed: Callable[[], bool],
    pid: int,
    saved: Conversation | None,
) -> Conversation:
    """Send /exit once. A missing shell mark is common in full-screen CLIs."""
    sid = session.session_id
    native = await asyncio.to_thread(foreground_agent, pid, agent)
    async with Transaction(connection):
        prompt = None if saved else await async_get_last_prompt(connection, sid)
        prompt_id = None
        if prompt and prompt.state == PromptState.RUNNING and prompt.unique_id:
            executable = (prompt.command or "").strip().split(maxsplit=1)
            names = ("agy", "antigravity") if agent == "agy" else ("codex",)
            if executable and os.path.basename(executable[0]) in names:
                prompt_id = prompt.unique_id
        if native is None and (agent == "codex" or not prompt_id):
            raise LayoutError("Cannot verify the foreground agent. Left open.")
        screen = await session.async_get_screen_contents()
        lines = [screen.line(i).string.replace("\0", " ") for i in range(screen.number_of_lines)]
        before = "\n".join(lines)
        if agent == "codex" and codex_exit_staged(before):
            raise LayoutError("Clear the existing /exit in this pane before trying again.")
        if (
            not allowed()
            or not empty_agent_prompt(agent, before)
            or (agent == "codex" and not _codex_cursor(screen, staged=False))
        ):
            raise LayoutError("Agent changed or input is present. Left open.")
        await session.async_send_text(
            "/exit" if agent == "codex" else "/exit\r", suppress_broadcast=True
        )

    if agent == "codex":
        # Codex treats Enter in a typing burst as a pasted newline.
        for attempt in range(8):
            await asyncio.sleep(0.35 if attempt == 0 else 0.15)
            if native is None or await asyncio.to_thread(foreground_agent, pid, agent) != native:
                raise LayoutError("Agent changed. Enter was not sent.")
            async with Transaction(connection):
                screen = await session.async_get_screen_contents()
                text = "\n".join(
                    screen.line(i).string.replace("\0", " ") for i in range(screen.number_of_lines)
                )
                if not allowed():
                    raise LayoutError("Pane changed or busy. Enter was not sent.")
                # Wait only for a stale frame. Never repeat input or submit an edit.
                if text == before:
                    continue
                if not codex_exit_staged(text) or not _codex_cursor(screen, staged=True):
                    raise LayoutError("Input changed. Check the pane. Enter was not sent.")
                await session.async_send_text("\r", suppress_broadcast=True)
                break
        else:
            raise LayoutError("Cannot confirm /exit. Check the pane. Enter was not sent.")

    for _ in range(40):
        await asyncio.sleep(0.25)
        try:
            await asyncio.to_thread(os.getpgid, pid)
        except ProcessLookupError:
            break
    else:
        raise LayoutError("Exit unconfirmed. Check the pane.")
    if saved:
        return saved

    # A returned shell can take a moment to draw its prompt after process exit.
    previous_text = "".join(line.rstrip() for line in lines)
    for _ in range(6):
        current = await async_get_last_prompt(connection, sid) if prompt_id else None
        if prompt_id and current and current.unique_id and current.unique_id != prompt_id:
            hint = await finished_hint(
                connection, session, agent, prompt_id, current.prompt_range.start.y
            )
            previous = previous_text if agent == "codex" else _exit_references(lines, agent)
            if hint and hint["reference"] not in previous:
                return hint
            break
        if not prompt_id or not current:
            after = await session.async_get_screen_contents()
            rows = (after.line(i) for i in range(after.number_of_lines))
            output = "".join(
                row.string.rstrip("\0") + ("\n" if row.hard_eol else "") for row in rows
            )
            tail = output.rstrip().splitlines()[-6:]
            hints = _exit_references(tail, agent)
            if len(hints) == 1:
                reference = hints.pop()
                if reference not in previous_text:
                    return {"agent": agent, "reference": reference}
        await asyncio.sleep(0.25)
    raise LayoutError("Agent exited. Resume ID unavailable.")
