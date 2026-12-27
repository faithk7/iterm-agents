"""Pure screen-text signals for live agent turns.

Hints must belong to the live composer, because transcripts can quote the
same text. These parsers provide evidence of activity; completion timing
and acknowledgements belong to SessionStateTracker.
"""

from __future__ import annotations

import re

from iterm_agents.models import AgentType

# A frozen "Running N tokens" footer is a finished turn whose status line
# never cleared. Real generation changes this signature every few seconds.
CURSOR_FOOTER_STALE_SECONDS = 30.0


def screen_shows_active_turn(agent_type: AgentType, screen_text: str) -> bool:
    """True when the agent's composer footer shows a live turn."""
    if agent_type is AgentType.AGY:
        return agy_screen_shows_active_turn(screen_text)
    if agent_type is AgentType.CLAUDE:
        return claude_screen_shows_active_turn(screen_text)
    if agent_type is AgentType.CURSOR:
        return cursor_activity_signature(screen_text) is not None
    if agent_type is AgentType.DEVIN:
        return devin_screen_shows_active_turn(screen_text)
    if agent_type is AgentType.CODEX:
        return codex_screen_shows_active_turn(screen_text)
    if agent_type is AgentType.KIMI:
        return kimi_screen_shows_active_turn(screen_text)
    if agent_type is AgentType.QODERCN:
        return qodercn_screen_shows_active_turn(screen_text)
    return False


def agy_screen_shows_active_turn(screen_text: str) -> bool:
    """Match Antigravity CLI's cancel or queue hint below the live composer."""
    # shortcut: current agy footer layout, update the fixture if the footer changes.
    lines = screen_text.rstrip().rsplit("\n", 2)
    return (
        len(lines) >= 2
        and lines[-2].lstrip().startswith("──")
        and re.match(
            r"(?:esc to cancel|Press (?:up|↑) to edit queued messages)(?:\s{2,}|$)",
            lines[-1].lstrip(),
        )
        is not None
    )


def claude_screen_shows_active_turn(screen_text: str) -> bool:
    """Match the latest spinner/status above Claude's bordered composer."""
    # shortcut: current composer layout; update fixtures if Claude changes its footer.
    lines = screen_text.splitlines()
    for prompt in range(len(lines) - 1, max(len(lines) - 13, 0), -1):
        if not lines[prompt].lstrip().startswith("\u276f"):
            continue
        if not lines[prompt - 1].lstrip().startswith("──"):
            continue
        for index in range(prompt - 2, max(prompt - 14, -1), -1):
            line = lines[index].strip()
            if re.match(r"^[✢✳✶✻✽·*]\s+", line):
                if line.endswith(("…", "...")) and any(
                    "esc to interrupt" in footer for footer in lines[prompt + 1 :]
                ):
                    return True
                status = " ".join(lines[index : min(index + 3, prompt - 1)]).strip()
                return (
                    re.match(r"^[✢✳✶✻✽·*]\s+.+(?:…|\.\.\.)\s+\([0-9]+[hms]\b", status) is not None
                )
        return False
    return False


def codex_screen_shows_active_turn(screen_text: str) -> bool:
    """True while Codex's status line shows the interrupt hint.

    Narrow panes can clip even the first word of the interrupt hint.
    Require the elapsed timer and a composer or shortcuts footer below it.
    """
    lines = screen_text.splitlines()
    hint = "esc to interrupt)"
    # shortcut: bounded lookahead for wrapped queues; extend fixtures for larger Codex footers.
    for index in range(len(lines) - 1, max(len(lines) - 17, -1), -1):
        line = lines[index].lstrip()
        timer = re.search(r"\((?:\d+h )?(?:\d+m )?\d+s •", line)
        if not timer or line.startswith("\u203a"):
            continue
        suffix = line[timer.end() :].strip()
        if not suffix.startswith(hint + " ") and not (
            suffix and hint.startswith(suffix.removesuffix("…"))
        ):
            continue
        for lookahead in range(index + 1, min(index + 13, len(lines))):
            stripped = lines[lookahead].lstrip()
            if stripped.startswith("\u203a") or "? for shortcuts" in stripped:
                return True
    return False


_KIMI_BUSY = re.compile(
    r"^\s*(?:[^\w\s]+\s+)?(?:· Tip:|"
    r"(?:Working|Prompting|Orchestrating|Queued|Rate limited|Thinking|Compacting context)"
    r"(?:…|\.\.\.)(?:\s|$))"
)


def kimi_screen_shows_active_turn(screen_text: str) -> bool:
    """True while Kimi's status line shows an in-progress label.

    A live turn draws ``Working…`` (or Prompting/Orchestrating/Queued/
    Rate limited/Thinking/Compacting context, all ending in an ellipsis)
    above the composer box; while a tool runs the label is empty and the status line shows only
    the spinner and its rotating `` · Tip:`` hint. Finished turns end
    with ``Completed.``, ``Failed.`` and friends. The status line is
    redrawn in place, so it only exists on screen while the turn is
    live. Anchoring it to the composer box underneath keeps transcript
    echoes of the same label from matching.
    """
    lines = screen_text.splitlines()
    for index in range(len(lines) - 1, max(len(lines) - 24, -1), -1):
        if not _KIMI_BUSY.match(lines[index]):
            continue
        for lookahead in range(index + 1, min(index + 16, len(lines))):
            if lines[lookahead].lstrip().startswith(("╭", "│")):
                return True
    return False


def devin_screen_shows_active_turn(screen_text: str) -> bool:
    """True while Devin's status line shows the interrupt hint.

    A running turn draws ``<activity> · <elapsed> (esc twice to interrupt)``
    on the line directly above the input box. The hint is redrawn in place,
    so it only exists on screen while the turn is live. Anchoring it to the
    box border underneath keeps transcript echoes of the same string from
    matching.
    """
    lines = screen_text.splitlines()
    for index in range(len(lines) - 2, max(len(lines) - 12, -1), -1):
        if lines[index + 1].lstrip().startswith("──") and re.search(
            r"\(esc(?: twice| again)? to interrupt\)(?:\s|$)", lines[index]
        ):
            return True
    return False


def qodercn_screen_shows_active_turn(screen_text: str) -> bool:
    """Match Qoder CN's cancel hint directly above the composer border."""
    # shortcut: current Qoder CN footer; update fixtures if its composer layout changes.
    lines = screen_text.splitlines()
    for index in range(len(lines) - 2, max(len(lines) - 12, -1), -1):
        if lines[index + 1].lstrip().startswith("──") and re.search(
            r"\(esc to cancel, \d[^)]*\)(?:\s|$)", lines[index]
        ):
            return True
    return False


def cursor_activity_signature(screen_text: str) -> str | None:
    """Stable id of an in-progress Cursor turn, or None when the footer is idle.

    The live signal is ``ctrl+c to stop`` inside the composer box. A
    ``Running N tokens`` line left above that box after the turn ends does
    not count. The signature is the visible screen with insignificant
    spacing dropped. The animated spinner stays in it: during a quiet
    thinking or reconnect stall it is the only thing still moving, and a
    leftover footer frozen after the turn ends does not move at all.
    """
    footer = _cursor_footer_lines(screen_text)
    if not any(line.endswith("ctrl+c to stop") for line in footer):
        return None
    return _normalize_cursor_screen(screen_text)


def _normalize_cursor_screen(screen_text: str) -> str:
    """Drop insignificant spacing."""
    lines = (" ".join(line.split()) for line in screen_text.splitlines())
    return "\n".join(line for line in lines if line)


def cursor_turn_is_live(
    signature: str | None,
    previous: str | None,
    age_seconds: float,
    *,
    stale_after: float = CURSOR_FOOTER_STALE_SECONDS,
) -> bool:
    """A footer that still says stop, but has not changed, is a finished turn."""
    if signature is None:
        return False
    if previous != signature:
        return True
    return age_seconds < stale_after


def _cursor_footer_lines(screen_text: str) -> list[str]:
    """Only the most recent composer can own the stop hint."""
    lines = [line.strip() for line in screen_text.splitlines() if line.strip()]
    for index in range(len(lines) - 1, -1, -1):
        if lines[index].startswith(("▄▄▄", "→ ")):
            return lines[index:]
    return lines[-8:]


def _codex_resuming(text: str) -> bool:
    # Codex paints the composer before restoring the conversation.
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return any(line in ("Resuming session…", "Resuming session...") for line in lines[-6:])


def _codex_footer(line: str) -> bool:
    # Narrow panes can replace the shortcuts hint with a warning count.
    return "? for shortcuts" in line or ("⚠" in line and "f2 to view" in line)


def resume_ready(agent: str, text: str) -> bool:
    """A user can start typing or working before the next scan."""
    if screen_shows_active_turn(AgentType(agent), text):
        return True
    lines = text.rstrip().splitlines()[-8:]
    marker = "\u203a" if agent == "codex" else ">"
    return bool(
        lines
        and (agent != "codex" or not _codex_resuming(text))
        and (_codex_footer(lines[-1]) if agent == "codex" else "? for shortcuts" in lines[-1])
        and any(line.lstrip().startswith(marker) for line in lines[:-1])
    )


def codex_exit_staged(text: str) -> bool:
    """Match the actual one-line composer, excluding the slash-command menu."""
    lines = [line.strip() for line in text.rstrip().splitlines()[-4:]]
    return (
        len(lines) >= 3
        and any(
            lines[i] == "\u203a /exit" and (not lines[i + 1] or lines[i + 1].startswith("──"))
            for i in range(len(lines) - 2)
        )
        and not codex_screen_shows_active_turn(text)
    )


def empty_agent_prompt(agent: str, text: str) -> bool:
    """Require the live, empty composer before sending /exit."""
    lines = [line.strip() for line in text.rstrip().splitlines()[-6:]]
    if not lines or screen_shows_active_turn(AgentType(agent), text):
        return False
    if agent == "agy":
        return (
            len(lines) >= 4
            and lines[-4].startswith("──")
            and lines[-3] == ">"
            and lines[-2].startswith("──")
            and lines[-1].startswith("? for shortcuts")
        )
    if agent != "codex" or _codex_resuming(text) or not _codex_footer(lines[-1]):
        return False
    # The model and branch can occupy separate lines above the last hint.
    lines = lines[-5:]
    for i in range(len(lines) - 2, -1, -1):
        if lines[i].startswith("\u203a"):
            return lines[i] in (
                "\u203a",
                "\u203a Ask Codex to do anything",
                "\u203a Ask a follow-up question",
            ) and (i >= len(lines) - 3 or not lines[i + 1] or lines[i + 1].startswith("──"))
    return False
