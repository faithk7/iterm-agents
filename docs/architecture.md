# Python architecture

The monitor observes existing iTerm2 sessions, infers agent activity, and
serves a local panel. Modules follow those responsibilities:

| Module | Responsibility |
| --- | --- |
| `__main__.py` | CLI arguments, single-instance lock, iTerm2 event-loop entry |
| `autolaunch.py` | Render and install the independent startup wrapper |
| `models.py` | Shared agent/process/Git types and the `SessionRow` JSON contract |
| `processes.py` | Blocking process snapshots via macOS libproc or `ps`, IOKit power assertions |
| `detector.py` | Process classification, ancestry, and process/assertion activity signals |
| `screen_signals.py` | Pure parsers for activity hints anchored to live composers |
| `git_info.py` | Best-effort repository metadata and main-repo worktree grouping |
| `session_state.py` | Completion confirmation, acknowledgements, and session labels |
| `server.py` | HTTP/event transport, scan/cache orchestration, and iTerm2 focus/toolbelt integration |
| `ui.py` | Embedded HTML, CSS, and JavaScript for the panel |

New code imports types and helpers from their owning modules. `detector.py`
continues to re-export its existing public types and signal helpers for
compatibility. The shared models have no iTerm2 or GitPython imports, and screen
parsers do no I/O.

## From observation to display

1. The server snapshots iTerm2's window/tab/pane layout. One RPC per pane reads
   the shell PID, directory, foreground job PID, and session status together.
   Scan RPCs share a semaphore to leave the connection available for focus requests.
2. Process detection and Git reads run through `asyncio.to_thread`. They return
   values; mutable server state stays on the iTerm2 event loop.
3. The detector associates agent processes with session shells by ancestry.
   Codex processes share one IOKit assertion snapshot, with `pmset` as a fallback.
   A matching foreground agent takes priority over background agents in the
   same shell. Only a matching PID can use iTerm2's
   [`working` status](https://iterm2.com/3.7/documentation-session-status.html)
   to mark a turn running and skip the screen read. Other statuses and missing
   variables leave process and screen checks in effect. Claude's screen check
   confirms only previously observed turns.
4. The server keeps raw observations separate from shared display rows. The
   state tracker adds labels and confirms completion before the server compares
   snapshots. Panels wait for a window binding before requesting rows. The
   server filters the shared snapshot to that window and overlays focus on
   a copy of the selected row. Cached reads cannot advance completion.
5. One supervised scanner serves connected panels at roughly one-second intervals.
   After a minute without display changes, a visible panel with no agents can
   wait three seconds. Hidden idle panels can wait five. A running agent,
   including one awaiting idle confirmation, keeps the normal cadence.
6. WebSocket events announce changes and carry window-specific focus updates.
   Visible panels reconcile every ten seconds, hidden panels every thirty.
   Without a working socket, they poll every one or five seconds respectively,
   subject to request failure backoff. Reconnect attempts back off from three
   to thirty seconds. Returning to a visible panel triggers a fresh read.

The session API uses string values for agent types and states. `running`,
`idle`, and `unknown` are observation states; `awaiting_user` is a display state
for an observed completion that has not been acknowledged. It does not imply
that the turn succeeded. Labels and acknowledgements live only in memory.

## State rules to preserve

- A fresh successful scan can advance completion state; a cached poll cannot.
  `observed_at` is the scan's monotonic timestamp, not the response time.
- Codex must remain idle for the confirmation interval across fresh scans.
  Unknown observations and failed scans reset that interval while retaining
  the previous display state. A replaced agent PID starts new tracking.
- A failed scan is different from a successful empty scan. An initial failure
  returns HTTP 503; a later failure serves the previous snapshot. A successful
  scan prunes tracking for sessions that have disappeared.
- Focus notifications can arrive while scans await RPCs. The focus epoch and
  preserved layout maps keep a newer pane or tab event from being overwritten
  by an older snapshot. Each window remembers its own selected pane.
- Toolbelts are opened once per window. Background scans do not activate other
  windows, and manually hidden toolbelts stay hidden.
- Panel actions check window membership against iTerm's live layout. If a
  group spans windows, closing or ungrouping applies only to local members.
  Renaming, recoloring, or reordering that group gives the local members
  their own group so the other window keeps its settings.
- Screen hints are tied to live composers because transcript text can quote
  the same hints. Failed or blank screen reads are unknown observations.
  A Cursor footer that stops changing expires after 30 seconds. A new PID
  starts a new timer even if its screen looks identical.

## Validation and future boundaries

Panel requests have an eight-second deadline covering response-body decoding;
scan work has a six-second deadline. A timed-out scan invalidates completion
confirmation, preserves the previous snapshot, and marks it stale. Only one
process scan can be outstanding. If it outlives the deadline, the server
discards its result and fails subsequent scans immediately while the worker
is still busy. Timed-out
Git reads remain shared so retries do not spawn additional threads for the
same blocked directory. Four Git reads may run at once. After 200 ms the scan
uses the last result for that directory or leaves metadata empty until a later
scan. A freshness header drives the panel's paused indicator. An activation
has two seconds to finish before the worker moves on to the newest click.

Keyboard, focus, and panel-health monitors run under bounded retry backoff.
The panel-health monitor exchanges application acknowledgements every 15
seconds. Visible panels request one animation frame per probe and report how
long a pending callback has waited, and whether the search box and session list
have a layout. After 60 seconds without a probe, a visible page reconnects its
socket. A missing acknowledgement, stalled frame or missing layout for over 60
seconds triggers a second check before rebuilding an active panel. If a visible,
idle panel disappears entirely, the monitor remembers its window until it
reconnects, closes or is repaired. Visible HTTP polls extend the grace period.
The checks respect hidden Toolbelts, active edits, sleep/wake grace periods,
and a five-minute recovery cooldown. Frame callbacks and layout cannot confirm
GPU output. On resume or recovery the page briefly requests a new compositing
layer, at most once per 30 seconds, keeping the existing cards intact.
Tool registration is global, so a rebuild can replace every Agents view.

`recovery.py` shares tool registration between the server, the terminal context
menu action **Reload Agents Panel**, and `--reload-panel`.
The CLI discovers and verifies the local monitor through a per-user runtime
file and bypasses the monitor's single-instance lock. Rebuilding views leaves
backend groups, labels, and completion state intact. The monitor also keeps the
last received search and collapse state in memory per live window. Only a
same-origin panel bound to that window receives it on reconnect. A restart
clears this temporary view state. Unsynced edits can be lost.

The managed AutoLaunch wrapper waits for the monitor process. An unexpected exit
gets at most three restarts per launch, after 1, 3 and 10 seconds, while iTerm2
is still running. A clean exit, SIGINT or SIGTERM stops the wrapper. A replacement
registers the new URL without opening hidden Toolbelts or replaying clicks.
Checkout restarts use the same wrapper through a one-shot launchd job so shell
cleanup cannot terminate the monitor. No login item is installed.

## Measuring changes

Run the following on the same Mac with similar load before and after a change.

```sh
uv run pytest -qs tests/test_webkit_transport.py -k 'large_panel or six_panel'
uv run pytest -q tests/test_recovery.py tests/test_ui.py tests/test_server.py
```

The native 240 px WebKit probe uses 120 synthetic sessions and 60 samples per
operation. It measures script and synchronous layout, excluding GPU presentation.
Status, title, focus, and unchanged updates must replace zero unrelated cards.
Changing search results can rebuild the list. The six-connection probe measures
the HTTP acknowledgement with a simulated activation. It cannot tell you how
long iTerm took to display a pane.

The monitor's local `/api/diagnostics` reports process-lifetime counters and
95th-percentile timings over up to 128 recent scans and successful activations.
Compare counter deltas over equal windows. With a healthy idle socket, scans
continue while snapshot changes level off and visible panels make roughly
one reconciliation request per ten seconds. A surge in Git timeouts, scan
failures, connection failures, or recoveries warrants investigation. The
`scan_stage` field and `scan_failures_*` counts distinguish layout, session
variables, process detection, Git and screen reads without logging their data.

Use these as investigation thresholds. Gate automated tests on work counts,
ordering, bounded queues and recovery because hardware speed varies.

| Check | Target |
| --- | --- |
| Press feedback and 100-session search | Under 50 ms each |
| Cached activation on a warm live monitor | p95 under 150 ms |
| Idle monitor CPU after warm-up | Average under 1% |
| Day-long run with stable session count | No sustained memory or task growth |

For endurance checks, record process CPU, resident memory, pending Git jobs,
and diagnostics after warm-up and at regular intervals for 24 hours. Include
closing and opening panes, switching windows rapidly, sleep/wake and reconnect.
Compare like workloads. Confirm an interrupted scan never creates a false done
mark and a hidden Toolbelt stays hidden. Use test fixtures for destructive
actions and blocked I/O.

Run `uv run pytest`, `uv run ruff check src/`,
`uv run ruff format --check src/`, and `uv run mypy src/`.
Tests for process snapshots, screen signals, and Git metadata sit in matching
test modules. Server tests exercise cached/fresh observations, failed scans,
focus races, and panel event routing. The native WebKit transport test requires
macOS and clang; the native process test requires macOS.

The next larger refactor would separate layout/focus tracking and panel event
clients from `AgentMonitorServer`. Keep the ordering rules above explicit at
those boundaries. HTTP runner and background-task shutdown also deserve a
single lifecycle owner before adding restart support. Moving the embedded UI
into resource files would require checking both wheel and executable packaging.
