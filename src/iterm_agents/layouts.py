"""Save one iTerm window and rebuild it with fresh terminal sessions."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shlex
from collections.abc import Iterator
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TypedDict, TypeGuard, cast

from iterm2.connection import Connection
from iterm2.profile import InitialWorkingDirectory, LocalWriteOnlyProfile, Profile
from iterm2.prompt import PromptState, async_get_last_prompt
from iterm2.session import Session, Splitter
from iterm2.tab import Tab
from iterm2.util import Size
from iterm2.window import Window


class LayoutError(ValueError):
    """A layout operation the panel can explain to the user."""


class Conversation(TypedDict):
    agent: str
    reference: str


class Pane(TypedDict):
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


class Layout(TypedDict):
    id: str
    size: list[int]
    active_tab: int
    tabs: list[TabLayout]
    groups: list[GroupLayout]


_RESUME = {"devin": "-r", "codex": "resume", "claude": "--resume"}
_UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"


def resume_command(conversation: Conversation) -> str:
    agent, reference = conversation["agent"], conversation["reference"]
    if (
        agent not in _RESUME
        or not 1 <= len(reference) <= 120
        or not reference.isprintable()
        or reference.startswith("-")
        or not reference.strip()
        or (agent == "devin" and not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*", reference))
    ):
        raise LayoutError("Enter a resume command for a specific Devin, Codex, or Claude session.")
    return shlex.join((agent, _RESUME[agent], reference))


def parse_resume_hint(hint: str, agent: str = "") -> Conversation | None:
    """Extract a conversation reference from one CLI hint or a pasted command."""
    line = hint.strip(" \t│┃║╭╮╰╯")
    line = re.sub(r"^(?:To continue this session, run|Resume this session with:)\s+", "", line)
    if agent in ("codex", "claude") and (
        match := re.fullmatch(rf"Session ID:\s*({_UUID})", line, re.IGNORECASE)
    ):
        return {"agent": agent, "reference": match[1]}
    line = re.split(r"\s+resumes this session\b", line, maxsplit=1)[0]
    if len(line) > 256 or not line.isprintable():
        return None
    try:
        parts = shlex.split(line)
    except ValueError:
        return None
    if len(parts) != 3:
        return None
    name, option, reference = parts
    if agent and name != agent:
        return None
    if _RESUME.get(name) != option and (name, option) not in {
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


def load_layout() -> Layout | None:
    try:
        with layout_path().open() as stream:
            layout: Layout = json.load(stream)
        return layout
    except FileNotFoundError:
        return None
    except ValueError as error:
        raise LayoutError(
            "The saved layout could not be read. Save a fresh layout to replace it."
        ) from error


def save_layout(layout: Layout) -> None:
    path = layout_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(layout, stream)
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


async def restore_window(
    connection: Connection,
    layout: Layout,
    profiles: dict[str, LocalWriteOnlyProfile],
    warnings: list[str],
) -> dict[str, Session]:
    tabs = layout["tabs"]
    window = await Window.async_create(
        connection, profile_customizations=profiles[next(panes(tabs[0]["root"]))["id"]]
    )
    if window is None or not window.tabs:
        raise LayoutError("iTerm2 could not open a window for the saved layout.")
    try:
        frame = await window.async_get_frame()
        frame.size = Size(*layout["size"])
        await window.async_set_frame(frame)
    except Exception:
        warnings.append("iTerm2 could not restore the saved window size.")

    restored: dict[str, Session] = {}
    tab: Tab | None = window.tabs[0]
    for index, saved_tab in enumerate(tabs):
        root = saved_tab["root"]
        if index:
            tab = await window.async_create_tab(
                profile_customizations=profiles[next(panes(root))["id"]]
            )
        if tab is None or not tab.sessions:
            raise LayoutError("iTerm2 could only restore part of the layout. Check the new window.")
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


async def resume_in_pane(connection: Connection, session: Session, pane: Pane) -> str:
    """Wait for a fresh shell in the saved folder before sending CLI input."""
    conversation = pane["conversation"]
    assert conversation is not None
    command = resume_command(conversation)
    path = pane["path"]
    label = f"{conversation['agent']} · {conversation['reference']}"
    if not path or not os.path.isdir(path):
        return f"{label}: saved folder unavailable. Open it manually from the correct folder."
    for _ in range(20):
        prompt = await async_get_last_prompt(connection, session.session_id)
        if (
            prompt is not None
            and prompt.state in (PromptState.EDITING, PromptState.UNKNOWN)
            and prompt.working_directory
            and os.path.realpath(prompt.working_directory) == os.path.realpath(path)
            and not (prompt.command or "").strip()
        ):
            await session.async_send_text(command + "\n", suppress_broadcast=True)
            return ""
        await asyncio.sleep(0.25)
    return f"{label}: shell prompt unavailable. Run {command} in the saved folder."
