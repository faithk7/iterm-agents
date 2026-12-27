"""Tests for composer-anchored activity signals."""

from __future__ import annotations

import pytest

from iterm_agents.models import AgentType
from iterm_agents.screen_signals import (
    cursor_activity_signature,
    cursor_turn_is_live,
    screen_shows_active_turn,
)


@pytest.mark.parametrize(
    ("agent", "screen"),
    [
        (AgentType.CODEX, '  • print("esc to interrupt)")\n\u203a Ask a question\n? for shortcuts'),
        (AgentType.CODEX, 'print("Working (6s • esc to interrupt)")\n\u203a Ask a question'),
        (AgentType.CODEX, '\u203a Working (6s • esc to interrupt)\n? for shortcuts'),
        (AgentType.CURSOR, "Use ctrl+c to stop\n▄▄▄▄▄▄\n→ Add a follow-up\n▀▀▀▀▀▀"),
        (AgentType.DEVIN, '│ print("(esc twice to interrupt)")\n──────\n❭ Ask Devin\n──────'),
        (AgentType.KIMI, '• print("Working…")\n╭───────╮\n│ >     │\n╰───────╯'),
        (AgentType.QODERCN, 'print("(esc to cancel, 5s)")\n──────\n * Type your message'),
    ],
)
def test_quoted_activity_directly_above_idle_composer(agent: AgentType, screen: str) -> None:
    assert not screen_shows_active_turn(agent, screen)


class TestAgyScreenShowsActiveTurn:
    @pytest.mark.parametrize("key", ["up", "↑"])
    def test_queued_message_key(self, key: str) -> None:
        screen = f"──────\n> \n──────\nPress {key} to edit queued messages"
        assert screen_shows_active_turn(AgentType.AGY, screen)

    @pytest.mark.parametrize("footer", ["esc to cancel", "esc to cancel    Gemini 4 Neon · high"])
    def test_cancel_hint_below_composer_is_running(self, footer: str) -> None:
        screen = f"⣯  Generating...\n──────\n> \n──────\n{footer}\n   \n"
        assert screen_shows_active_turn(AgentType.AGY, screen)

    @pytest.mark.parametrize(
        "screen",
        [
            "",
            "──────\n>\n──────\n? for shortcuts    Gemini 4 Neon · high",
            "──────\nesc to cancel\n──────\n>\n──────\n? for shortcuts",
            "──────\nPress up to edit queued messages\n──────\n>\n──────\n? for shortcuts",
            "Use esc to cancel the turn",
            "──────\nesc to cancellation settings",
        ],
    )
    def test_idle_and_transcript_hints_are_ignored(self, screen: str) -> None:
        assert not screen_shows_active_turn(AgentType.AGY, screen)


class TestQoderCNScreenShowsActiveTurn:
    @pytest.mark.parametrize("status", ["Thinking...", "Generating...", "Running tools..."])
    def test_cancel_hint_above_composer_is_running(self, status: str) -> None:
        screen = (
            f" ⠴ {status} (esc to cancel, 5m 56s)       ? for shortcuts\n"
            "────────────────────────────────────────\n"
            " YOLO Shift+Tab to Auto Mode\n"
            "────────────────────────────────────────\n"
            " *   Type your message or @path/to/file\n"
            "────────────────────────────────────────\n"
            " Qwen4-Max-Preview Model · 1M context\n"
        )
        assert screen_shows_active_turn(AgentType.QODERCN, screen)
        assert not screen_shows_active_turn(AgentType.CODEX, screen)

    @pytest.mark.parametrize(
        "screen",
        [
            "",
            " ? for shortcuts\n──────\n YOLO Shift+Tab to Auto Mode\n──────\n * Type your message",
            "Quoted: Thinking... (esc to cancel, 5s)\nAn explanation\n──────\n * Type your message",
            "Thinking... (esc to cancel, 5s)\n──────\n" + "old transcript\n" * 15,
        ],
    )
    def test_idle_and_transcript_hints_are_ignored(self, screen: str) -> None:
        assert not screen_shows_active_turn(AgentType.QODERCN, screen)


class TestScreenShowsActiveTurn:
    @pytest.mark.parametrize("status", ["Running  8.98k tokens", "Summarizing"])
    def test_cursor_running_footer(self, status: str) -> None:
        screen = "\n".join(
            [
                "  some command output",
                f"  ⠠⠜ {status}",
                "  → Add a follow-up                                       ctrl+c to stop",
                "  Grok 4.7 256K High                                      Run Everything",
            ]
        )
        assert screen_shows_active_turn(AgentType.CURSOR, screen)

    def test_cursor_idle_follow_up_is_not_running(self) -> None:
        screen = "\n".join(
            [
                "  → Add a follow-up",
                "  Grok 4.7 256K High · 35.1%                              Run Everything",
            ]
        )
        assert not screen_shows_active_turn(AgentType.CURSOR, screen)

    def test_running_mention_above_the_footer_is_ignored(self) -> None:
        older = [f"  Running {index} tokens in the transcript" for index in range(20)]
        screen = "\n".join(
            [
                *older,
                "  → Add a follow-up",
                "  Grok 4.7 256K High                                      Run Everything",
            ]
        )
        assert not screen_shows_active_turn(AgentType.CURSOR, screen)

    def test_other_agents_ignore_the_cursor_footer(self) -> None:
        screen = "  ⠠⠜ Running  8.98k tokens\n  ctrl+c to stop"
        assert not screen_shows_active_turn(AgentType.KIMI, screen)

    @pytest.mark.parametrize("status", ["Running  2.79k tokens", "Summarizing"])
    def test_leftover_running_line_above_an_idle_composer_is_ignored(self, status: str) -> None:
        screen = "\n".join(
            [
                f"  ⠰⠳ {status}",
                "  ▄▄▄▄▄▄▄▄",
                "  → Add a follow-up",
                "  ▀▀▀▀▀▀▀▀",
                "  Grok 4.7 256K High · 88.5% · 14 files edited            Run Everything",
                "  ~",
            ]
        )
        assert cursor_activity_signature(screen) is None
        assert not screen_shows_active_turn(AgentType.CURSOR, screen)

    def test_signature_tracks_the_spinner_and_a_tool_timer(self) -> None:
        first = "\n".join(
            [
                "    import asyncio 2.6s in code/iterm-agents",
                "  ⠰⠳ Running  2.79k tokens",
                "  ▄▄▄▄▄▄▄▄",
                "  → Add a follow-up                                       ctrl+c to stop",
                "  ▀▀▀▀▀▀▀▀",
                "  3 tasks",
                "  ~",
            ]
        )
        spun = first.replace("⠰⠳", "⠠⠜")
        later = first.replace("2.6s", "7.6s")
        signature = cursor_activity_signature(first)
        assert signature is not None
        # The spinner ticks while the turn lives, so it counts as motion.
        assert cursor_activity_signature(spun) != signature
        assert cursor_activity_signature(later) != signature
        # A frame redrawn with the same spinner glyph is not motion.
        assert cursor_activity_signature(first) == signature

    def test_frozen_footer_is_not_a_live_turn(self) -> None:
        signature = "Running 2.79k tokens"
        assert cursor_turn_is_live(signature, None, 0)
        assert cursor_turn_is_live(signature, signature, 29)
        assert not cursor_turn_is_live(signature, signature, 30)
        assert cursor_turn_is_live("Running 2.80k tokens", signature, 40)


class TestDevinScreenShowsActiveTurn:
    @pytest.mark.parametrize("status", ["Running tools", "Compacting"])
    def test_running_status_line_above_the_input_box(self, status: str) -> None:
        screen = "\n".join(
            [
                "  │ some tool output",
                f"  ⠀⠸ {status} · 2m 28s (esc twice to interrupt)",
                "  ─────────────────────────── (bypass permissions on) ─",
                "  ❭ Guide Devin while it works",
                "  ───────────────────────────────────────────────",
                "  SWE-2 Max                       Context: 89k / 262k tokens (34%)",
            ]
        )
        assert screen_shows_active_turn(AgentType.DEVIN, screen)

    def test_esc_again_variant_is_running(self) -> None:
        screen = "\n".join(
            [
                "  ⠀⠸ Thinking · 12s (esc again to interrupt)",
                "  ─────────────────────────── (bypass permissions on) ─",
                "  ❭ Guide Devin while it works",
                "  ───────────────────────────────────────────────",
                "  SWE-2 Max                       Context: 89k / 262k tokens (34%)",
            ]
        )
        assert screen_shows_active_turn(AgentType.DEVIN, screen)

    def test_idle_composer_is_not_running(self) -> None:
        screen = "\n".join(
            [
                "  Report updated.",
                "  ─────────────────────────── (bypass permissions on) ─",
                "  ❭ Ask Devin to build features, fix bugs, or work on your code",
                "  ───────────────────────────────────────────────",
                "  SWE-2 High                      Context: 98k / 262k tokens (37%)",
            ]
        )
        assert not screen_shows_active_turn(AgentType.DEVIN, screen)

    def test_transcript_echo_without_box_border_is_ignored(self) -> None:
        screen = "\n".join(
            [
                '  │ print("(esc twice to interrupt)")',
                "  │ Exited with code 0",
                "  ─────────────────────────── (bypass permissions on) ─",
                "  ❭ Ask Devin to build features, fix bugs, or work on your code",
                "  ───────────────────────────────────────────────",
                "  SWE-2 Max                       Context: 89k / 262k tokens (34%)",
            ]
        )
        assert not screen_shows_active_turn(AgentType.DEVIN, screen)

    def test_hint_above_the_footer_window_is_ignored(self) -> None:
        older = [f"  transcript line {index}" for index in range(15)]
        screen = "\n".join(
            [
                "  ⠀⠸ Running tools · 2m 28s (esc twice to interrupt)",
                "  ─────────────────────────── (bypass permissions on) ─",
                *older,
                "  ❭ Ask Devin to build features, fix bugs, or work on your code",
                "  ───────────────────────────────────────────────",
                "  SWE-2 Max                       Context: 89k / 262k tokens (34%)",
            ]
        )
        assert not screen_shows_active_turn(AgentType.DEVIN, screen)

    def test_other_agents_ignore_the_devin_hint(self) -> None:
        screen = "\n".join(
            [
                "  ⠀⠸ Running tools · 2m 28s (esc twice to interrupt)",
                "  ─────────────────────────── (bypass permissions on) ─",
            ]
        )
        assert not screen_shows_active_turn(AgentType.KIMI, screen)


class TestCodexScreenShowsActiveTurn:
    @pytest.mark.parametrize("hint", [" •…", " • e…", " • es…", " • esc to i"])
    def test_narrow_or_mid_resize(self, hint: str) -> None:
        screen = f"• Working (6s{hint}\n──────\n\u203a Ask Codex to do\n──────"
        assert screen_shows_active_turn(AgentType.CODEX, screen)

    def test_narrow_pane_clips_the_interrupt_hint(self) -> None:
        status = "  • Preparing local index.html (22m 44s • esc to int…  "
        composer = "\n    └ Tip: Press f3 to search.\n\n\u203a Ask Codex to do anything"
        assert screen_shows_active_turn(AgentType.CODEX, status + composer)
        assert not screen_shows_active_turn(AgentType.CODEX, status)
        assert not screen_shows_active_turn(AgentType.CODEX, "Use esc to int…" + composer)
        unrelated = status.replace("int…", "can…")
        assert not screen_shows_active_turn(AgentType.CODEX, unrelated + composer)

    @pytest.mark.parametrize("status", ["Working", "Compacting context"])
    def test_queued_message_below_the_status_line(self, status: str) -> None:
        screen = "\n".join(
            [
                f"  • {status} (3m 04s • esc to interrupt)",
                "    └ Making room to continue.",
                "",
                "  • Messages to be submitted after next tool call",
                "    (press esc to interrupt and send immediately)",
                "    ↳ The UI shows view badges on cards under review and offline,",
                "      but our current code shows counts only on published cards.",
                "      Should badges appear for every status?",
                "",
                "    ~",
                "",
                "  \u203a Ask Codex to do anything",
                "",
                "  GPT-6.1-Sol high · ~/repo · Thread title",
                "  ? for shortcuts     ⚠ 1 warning · f2 to view",
            ]
        )
        assert screen_shows_active_turn(AgentType.CODEX, screen)
        assert not screen_shows_active_turn(AgentType.CODEX, screen.split("\n", 1)[1])

    def test_working_status_line_above_the_composer(self) -> None:
        screen = "\n".join(
            [
                "  • Explored",
                "  └ Read index.tsx",
                "  • Working (4m 34s • esc to interrupt)",
                "    └ Tip: Press ⌃r to search previously entered prompts.",
                "  \u203a Ask Codex to do anything",
                "  GPT-6.1-Sol high · ~/repo · Thread title",
                "  ? for shortcuts     ⚠ 1 warning · f2 to view",
            ]
        )
        assert screen_shows_active_turn(AgentType.CODEX, screen)

    def test_shortcuts_footer_anchors_composerless_variant(self) -> None:
        screen = "\n".join(
            [
                "  • Working (8s • esc to interrupt)",
                "  Ask Codex to do anything",
                "  GPT-6.1-Sol high · ~/repo · Thread title",
                "  ← for agents · ? for shortcuts",
            ]
        )
        assert screen_shows_active_turn(AgentType.CODEX, screen)

    def test_draft_in_the_composer_still_counts(self) -> None:
        screen = "\n".join(
            [
                "  • Working (12s • esc to interrupt)",
                "  \u203a follow up on this later",
                "  GPT-6.1-Sol high · ~/repo · Thread title",
            ]
        )
        assert screen_shows_active_turn(AgentType.CODEX, screen)

    def test_idle_composer_is_not_running(self) -> None:
        screen = "\n".join(
            [
                "  • Explored",
                "  └ Read index.tsx",
                "  \u203a Ask Codex to do anything",
                "  GPT-6.1-Sol high · ~/repo · Thread title",
                "  ? for shortcuts",
            ]
        )
        assert not screen_shows_active_turn(AgentType.CODEX, screen)

    def test_transcript_echo_without_composer_is_ignored(self) -> None:
        screen = "\n".join(
            [
                '  • print("esc to interrupt)")',
                "  • Explored",
                "  └ Read index.tsx",
                "  GPT-6.1-Sol high · ~/repo · Thread title",
            ]
        )
        assert not screen_shows_active_turn(AgentType.CODEX, screen)

    def test_hint_above_the_footer_window_is_ignored(self) -> None:
        older = [f"  transcript line {index}" for index in range(15)]
        screen = "\n".join(
            [
                "  • Working (4m 34s • esc to interrupt)",
                "    └ Tip: Press ⌃r to search previously entered prompts.",
                *older,
                "  \u203a Ask Codex to do anything",
                "  GPT-6.1-Sol high · ~/repo · Thread title",
            ]
        )
        assert not screen_shows_active_turn(AgentType.CODEX, screen)

    def test_other_agents_ignore_the_codex_hint(self) -> None:
        screen = "\n".join(
            [
                "  • Working (4m 34s • esc to interrupt)",
                "  \u203a Ask Codex to do anything",
            ]
        )
        assert not screen_shows_active_turn(AgentType.DEVIN, screen)


class TestClaudeScreenShowsActiveTurn:
    def test_spinner_without_timer_requires_interrupt_footer(self) -> None:
        screen = "✳ Cultivating…\n ◐ medium · /effort\n──────\n\u276f \n──────\n ⏵⏵ auto mode on"
        assert not screen_shows_active_turn(AgentType.CLAUDE, screen)
        assert screen_shows_active_turn(AgentType.CLAUDE, screen + " · esc to interrupt · ← …")

    @pytest.mark.parametrize(
        "status",
        [
            "✻ Symbioting… (3m 14s · ↓ 3.4k tokens)",
            "✻ Compacting conversation… (3m 14s · ↓ 3.4k tokens)",
            "✢ Actioning... (5s · ↑ 12 tokens)",
            "✶ Thinking… (1m 2s · ↓ 1.2k tokens · esc to interrupt)",
            "✻ Symbioting…\n  (3m 14s · ↓ 3.4k tokens)",
        ],
    )
    def test_live_footer(self, status: str) -> None:
        screen = "\n".join(
            [
                status,
                "  └ Tip: Use /btw",
                "    for a side question",
                "",
                "──────",
                "\u276f ",
                "──────",
                "  ⏵⏵ bypass permissions on",
            ]
        )
        assert screen_shows_active_turn(AgentType.CLAUDE, screen)

    @pytest.mark.parametrize(
        "status",
        [
            "✻ Crunched for 25s · done 12:51",
            "✻ Compacted conversation for 25s · done 12:51",
            "✻ Thinking about the change",
            'print("✻ Symbioting… (3m 14s · ↓ 3.4k tokens)")',
        ],
    )
    def test_idle_and_transcript_quotes(self, status: str) -> None:
        screen = f"{status}\n\n──────\n\u276f \n──────\n? for shortcuts"
        assert not screen_shows_active_turn(AgentType.CLAUDE, screen)

    def test_older_busy_line_does_not_override_completion(self) -> None:
        screen = (
            "✻ Symbioting… (3m 14s · ↓ 3.4k tokens)\n"
            "✻ Crunched for 25s · done 12:51\n\n──────\n\u276f \n──────"
        )
        assert not screen_shows_active_turn(AgentType.CLAUDE, screen)

    def test_missing_composer_and_distant_status_are_ignored(self) -> None:
        busy = "✻ Symbioting… (3m 14s · ↓ 3.4k tokens)"
        assert not screen_shows_active_turn(AgentType.CLAUDE, busy)
        screen = "\n".join([busy, *["transcript"] * 20, "──────", "\u276f ", "──────"])
        assert not screen_shows_active_turn(AgentType.CLAUDE, screen)


class TestKimiScreenShowsActiveTurn:
    @pytest.mark.parametrize("tip", ["", " · Tip: @: mention files"])
    def test_compacting_context_above_the_composer(self, tip: str) -> None:
        screen = f"  • Compacting context…{tip}\n  ╭────────╮\n  │ >      │\n  ╰────────╯"
        assert screen_shows_active_turn(AgentType.KIMI, screen)

    def test_working_status_line_above_the_composer(self) -> None:
        screen = "\n".join(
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
        assert screen_shows_active_turn(AgentType.KIMI, screen)

    def test_orchestrating_and_rate_limited_variants(self) -> None:
        for label in (
            "Orchestrating",
            "Prompting",
            "Queued",
            "Rate limited",
            "Thinking",
        ):
            screen = "\n".join(
                [
                    f"  🌖 {label}…  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━",
                    "  ╭────────────────────────────────────────────╮",
                    "  │ >                                          │",
                    "  ╰────────────────────────────────────────────╯",
                ]
            )
            assert screen_shows_active_turn(AgentType.KIMI, screen), label

    def test_plan_mode_thinking_status_above_the_composer(self) -> None:
        screen = "\n".join(
            [
                "  ✨ list the files in this directory",
                "  ⠋ thinking…",
                "    The user asked a simple question…",
                "   ⠋ Thinking… · Tip: ask Kimi to schedule tasks",
                "  ╭────────────────────────────────────────────╮",
                "  │ >                                          │",
                "  ╰────────────────────────────────────────────╯",
                "  plan  K2.8 Preview thinking: max",
            ]
        )
        assert screen_shows_active_turn(AgentType.KIMI, screen)

    def test_lowercase_thinking_transcript_is_not_running(self) -> None:
        screen = "\n".join(
            [
                "  ⠋ thinking…",
                "    The user asked a simple question…",
                "  ╭────────────────────────────────────────────╮",
                "  │ >                                          │",
                "  ╰────────────────────────────────────────────╯",
                "  plan  K2.8 Preview thinking: max",
            ]
        )
        assert not screen_shows_active_turn(AgentType.KIMI, screen)

    def test_label_free_spinner_tip_above_the_composer(self) -> None:
        screen = "\n".join(
            [
                "  ● Running a command · $ curl -s -X POST …",
                '  ·· {"ok":true,"data":{}}',
                "  🌑 · Tip: @: mention files",
                "  ╭────────────────────────────────────────────╮",
                "  │ >                                          │",
                "  ╰────────────────────────────────────────────╯",
                "  Ask When Needed K2.8 Preview thinking: max",
            ]
        )
        assert screen_shows_active_turn(AgentType.KIMI, screen)

    def test_ascii_ellipsis_variant(self) -> None:
        screen = "\n".join(
            [
                "  🌗 Working...  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━",
                "  ╭────────────────────────────────────────────╮",
                "  │ >                                          │",
                "  ╰────────────────────────────────────────────╯",
            ]
        )
        assert screen_shows_active_turn(AgentType.KIMI, screen)

    def test_idle_composer_is_not_running(self) -> None:
        screen = "\n".join(
            [
                "  Report done.",
                "  ╭────────────────────────────────────────────╮",
                "  │ >                                          │",
                "  ╰────────────────────────────────────────────╯",
                "  Ask When Needed K3 thinking: max",
            ]
        )
        assert not screen_shows_active_turn(AgentType.KIMI, screen)

    def test_terminal_labels_are_not_running(self) -> None:
        for label in (
            "Completed.",
            "Failed.",
            "Aborted.",
            "Cancelled.",
            "Compaction complete",
            "Compaction cancelled",
        ):
            screen = "\n".join(
                [
                    f"  🌕 {label}",
                    "  ╭────────────────────────────────────────────╮",
                    "  │ >                                          │",
                    "  ╰────────────────────────────────────────────╯",
                ]
            )
            assert not screen_shows_active_turn(AgentType.KIMI, screen), label

    def test_transcript_echo_without_composer_is_ignored(self) -> None:
        screen = "\n".join(
            [
                '  • print("Working…")',
                "  transcript line",
                "  Ask When Needed K3 thinking: max",
            ]
        )
        assert not screen_shows_active_turn(AgentType.KIMI, screen)

    def test_label_above_the_footer_window_is_ignored(self) -> None:
        older = [f"  transcript line {index}" for index in range(30)]
        screen = "\n".join(
            [
                "  🌗 Working…  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━",
                *older,
                "  ╭────────────────────────────────────────────╮",
                "  │ >                                          │",
                "  ╰────────────────────────────────────────────╯",
            ]
        )
        assert not screen_shows_active_turn(AgentType.KIMI, screen)

    def test_other_agents_ignore_the_kimi_label(self) -> None:
        screen = "\n".join(
            [
                "  🌗 Working…  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━",
                "  ╭────────────────────────────────────────────╮",
                "  │ >                                          │",
                "  ╰────────────────────────────────────────────╯",
            ]
        )
        assert not screen_shows_active_turn(AgentType.CODEX, screen)


@pytest.mark.parametrize("agent,screen", [
    ("agy", "──────\n> \n──────\n? for shortcuts    Gemini"),
    ("codex", "› Ask Codex to do anything\nGPT-6\n? for shortcuts"),
])
def test_empty_prompt_requires_live_footer_and_no_draft(agent, screen):
    from iterm_agents.screen_signals import empty_agent_prompt
    assert empty_agent_prompt(agent, screen)
    assert not empty_agent_prompt(agent, screen.replace("? for shortcuts", "esc to cancel"))
    assert not empty_agent_prompt(agent, screen.replace("> ", "> draft").replace("› ", "› draft"))
    assert not empty_agent_prompt(agent, screen + "\n$ ")


def test_resume_waits_for_codex_to_finish_loading():
    from iterm_agents.screen_signals import empty_agent_prompt, resume_ready

    composer = "› Ask Codex to do anything\n\n? for shortcuts"
    loading = "Resuming session…" + "\n" * 20 + composer
    assert not resume_ready("codex", loading)
    assert not empty_agent_prompt("codex", loading)
    assert resume_ready("codex", composer)
    assert resume_ready("codex", "› draft\nGPT-6\n← for agents · ? for shortcuts   ⚠ 2 warnings")
    assert resume_ready("codex", "Working (1s • esc to interrupt)\n›")
    assert not resume_ready("codex", "› draft\n$ ")
    assert resume_ready("agy", "────\n> draft\n────\n? for shortcuts")


def test_codex_exit_requires_the_command_in_the_live_composer():
    from iterm_agents.screen_signals import codex_exit_staged, empty_agent_prompt

    assert not empty_agent_prompt("codex", "› /exit\n\nGPT-6\n? for shortcuts")
    assert codex_exit_staged("› /exit\n\nGPT-6\n⚠ 2 warnings · f2 to view")
    assert not codex_exit_staged("› /exit  exit Codex\n\nGPT-6")
    assert not codex_exit_staged("› /exit\n\nextra text\n\nGPT-6")
    assert not codex_exit_staged("› /exit\nextra text\n\nGPT-6")
    assert not codex_exit_staged("Working (2s • esc to interrupt)\n› /exit\n\nGPT-6")


@pytest.mark.parametrize("footer", [
    "GPT-6 · project\nMain [default]\n← for agents · ? for shortcuts   ⚠ 2 warnings · f2 to view",
    "GPT-6 · project\n← for agents   ⚠ 2 warnings · f2 to view",
])
def test_codex_wrapped_or_narrow_footer(footer):
    from iterm_agents.screen_signals import empty_agent_prompt, resume_ready

    text = "────\n› Ask Codex to do anything\n────\n" + footer
    assert empty_agent_prompt("codex", text)
    assert resume_ready("codex", text)
    assert not empty_agent_prompt("codex", text.replace("› Ask", "› draft Ask"))
    assert not empty_agent_prompt("codex", text.replace("anything\n", "anything\nmore text\n"))
