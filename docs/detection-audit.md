# Agent detection audit, 28 December 2026

Codex sometimes hid its interrupt hint while iTerm2 still reported the
foreground process as working. The updated scanner kept those turns running
across 51-, 104-, and 127-column panes. In the paired comparison below,
median scan time fell by 69%.

## What changed

- The scanner reads the shell PID, directory, foreground PID, and status in
  one request per pane. A foreground match takes priority over other agents
  under the same shell. The [iTerm2 variables](https://iterm2.com/3.7/documentation-variables.html)
  `jobPid` and `status` can establish activity even if the screen hint is
  clipped. Only [`working`](https://iterm2.com/3.7/documentation-session-status.html)
  counts. Other values leave the process and screen checks in place.
- One native IOKit snapshot covers all relevant Codex processes. If the
  API is unavailable the monitor falls back to `pmset`. A blocked worker
  cannot accumulate duplicates or publish stale results.
- Failed and blank screen reads preserve the previous activity state.
  Closing a pane during a scan leaves the other reads under the same timeout.
  Codex still needs three seconds of fresh idle observations to finish.
  Replacing a Cursor process resets its frozen-screen timer.

## CLI coverage

Each installed launcher was recognized in an isolated terminal. The listed
release is the version shown by the linked source on the audit date. No CLI
was upgraded. Where the versions differ, the newer build was not run.

| CLI | Installed | Published | Evidence beyond startup |
| --- | --- | --- | --- |
| Antigravity (`agy`) | 1.6.4 | [1.6.4](https://formulae.brew.sh/cask/antigravity-cli) | Live foreground association and idle/done status. Tests exercise cancel, queued follow-ups, missing reads, and completion. |
| Codex | 0.180.0 | [0.180.0](https://formulae.brew.sh/cask/codex) | Live active and idle panes. The parser detected an active turn at all 18 tested widths from 16 to 80 columns against a local test service. |
| Claude Code | 2.1.358 | [2.1.358](https://code.claude.com/docs/en/changelog) | A local test service reproduced the spinner without a timer. The fallback checks the interrupt footer and only reads the screen for a previously running turn. |
| Cursor Agent | 2026.11.13-eacade1 | [2026.12.23-045d656](https://formulae.brew.sh/cask/cursor-cli) | Tests cover launch scripts, unrelated Node arguments, quoted stop hints, and process replacement. |
| Devin | 3000.16.11 | [3000.18.13](https://docs.devin.ai/cli/changelog/stable) | Tests cover interrupt hints, transcript quotes, and failed reads. |
| Kimi Code | 2.9.0 | [2.11.1](https://github.com/MoonshotAI/kimi-code/blob/main/docs/en/release-notes/changelog.md) | Tests cover busy labels, spinner tips, completion labels, and quoted text near the prompt. |
| Qoder CN | 1.1.106 | [1.2.6](https://changelog.qoder.cn/en/cli) | Tests cover the versioned binary, cancel hints, quoted text, and failed reads. |

## Performance on 22 live panes

| Per scan, 120 paired observations | Original | Updated |
| --- | ---: | ---: |
| Median elapsed time | 33.05 ms | 10.23 ms |
| 95th percentile elapsed time | 44.69 ms | 15.68 ms |
| Median process detection | 22.58 ms | 4.32 ms |
| Mean CPU time including child processes | 26.96 ms | 8.95 ms |
| Metadata requests | 44 | 22 |
| Median screen reads | 7 | 3 |

The scanners disagreed on 23 individual pane readings. In each, the old
scanner reported idle, the interrupt hint was missing, and iTerm2 reported
`working` for the same Codex PID. Nine of those observations also showed a
persistent timer. For the other 14, iTerm2 supplied the activity evidence.
Several readings can belong to one turn. The three-second confirmation
window can keep a brief gap from reaching the panel as a completion alert.
These observations alone cannot establish an overall detection accuracy.

On an Apple M3 Max running macOS 27.3.1 and iTerm2 3.7.11beta1, two
read-only scanners observed the same panes about once a second. Each
had its own warm caches. Scan order alternated to reduce scheduling bias.
The baseline was commit `44ef636`. Timings cover the scan through row
construction. The running monitor and background workload can affect
latency. Panel redraw, polling delay, and completion confirmation add time
before users see a state change.

The installed monitor completed 148 scans in a separate 150-second sample
with two panels connected, two display changes, and no scan failures or
recoveries. It averaged 2.21% CPU with active agents. At the final check,
its rolling scan p95 was 79.44 ms. This reflects the running service under
load, including times when the comparison scanners were active.

The [native WebKit probes](architecture.md#measuring-changes) used 120
synthetic sessions. Both builds replaced zero unrelated cards during status,
title, focus, and unchanged updates. Search p95 was 3 ms for both. The
six-panel request took 4 ms before and 2 ms after, with a simulated activation.

All 413 tests passed on Python 3.12. Separate smoke tests exercised native
process and assertion reads and a clipped Codex status on Python 3.10 through
3.15. A separate loop of 5,000 native assertion reads took about 0.11 ms
per call. Resident memory grew by about 0.14 MiB during that short run.

## Remaining limits

Screen detection still depends on the CLI's English layout when other
signals are unavailable. A Claude turn with neither a matching foreground
status nor a `caffeinate` child can be missed. A short turn can fall entirely
between scans. Terminal status and completion indicators do not certify
that the underlying task succeeded.

The audit did not exercise authenticated model turns for every CLI, older
iTerm2 versions on hardware, Intel Macs, sleep/wake, or a 24-hour endurance
run. The active workload cannot establish idle CPU usage. Destructive pane
actions were tested only with fixtures.
