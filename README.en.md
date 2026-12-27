# iterm-agents

[简体中文](README.md) · **English**

See which coding agents are working and which have finished a turn, right in
iTerm2. Click a session to jump to its pane, or save a workspace and reopen
just the groups you need later.

[Quick start](#quick-start) · [Using the panel](#using-the-panel) · [Save and restore layouts](#save-and-restore-layouts) · [Troubleshooting](#troubleshooting)

![Four terminal panes in iTerm2 with the Agents panel showing sessions grouped by repository on the right](docs/iterm-window.png)

## Quick start

You'll need macOS, [iTerm2](https://iterm2.com/), and Git. Install and sign in
to at least one supported CLI before you start.

**Supported CLIs** · Claude Code, Codex, Cursor Agent, Devin CLI, Kimi Code,
Qoder CN CLI, and Antigravity CLI

### 1. Set up iTerm2

- Press `Cmd+,` and enable **General → Magic → Enable Python API**.
- Choose **iTerm2 → Install Shell Integration** and follow the prompts.
  Open a new tab with `Cmd+T` so the panel can show repositories and branches.

### 2. Run the installer

Paste this command into the new tab.

```bash
curl -fsSL https://raw.githubusercontent.com/faithk7/iterm-agents/main/install.sh | bash
```

The [installer](install.sh) sets up uv, Python, and dependencies. It installs
the monitor in `~/.local/share/iterm-agents` and enables automatic startup with iTerm2.
You can run it without Homebrew or `sudo`.

### 3. Find your first session

Quit iTerm2 with `Cmd+Q` and reopen it. Look for **Agents** on the right of
each window. If it's hidden, choose **View → Show Toolbelt**.

Open a project, start a CLI such as `codex` or `claude`, and send a prompt.
Watch the session change from **running** to **done**. Click the card to
focus its pane and clear the completion mark.

## Using the panel

Each panel lists all tabs and split panes in its own window. Search, counts,
group actions, and **Mark all done in this window as read** stay in that window.
When you move a tab, its cards follow it on the next scan.

| Status | What it means |
| --- | --- |
| `running` | The agent is working on a turn. |
| `done` | The turn ended. Check the output in the pane to see whether the task succeeded. |
| `idle` | The monitor sees no active turn. |

Right-click a card and choose **Label…** to give it a name, or **Mark as read**
to clear a completion mark without switching panes.

### Find a session

Press `Cmd+Shift+M` to open the panel in the current window and focus search.
Type a session name, repository, branch, path, group, or agent.

| Shortcut | Action |
| --- | --- |
| `↑` / `↓` | Move through matching sessions |
| `Enter` | Jump to the selected pane |
| `Shift+F10` | Open the menu for the selected session or group |
| `Cmd`, `Ctrl`, or `Shift` + click | Select multiple cards for a group action |
| `Esc` | Close a menu or clear the selection and return to search |

### Organize sessions by repository

Git worktrees appear under their main repository. To group related sessions,
right-click a card and choose **Add to group… → New group…**. Give the group
a name, then drag other cards from the same repository onto the center of
its header.

- Drag a card or group header to **change the order** in the sidebar. You
  can also use **Move up** and **Move down** in the right-click menu.
- To **move the terminal pane** into another session's tab, hold `Option`
  and drag the card onto that session in a group, or choose **Move to grouped tab…**.
- Right-click a selected card to **manage several sessions** together. You
  can group cards from the same repository, remove them from groups, or close them.
- Click a group name to **collapse the group**. Right-click to rename it,
  change its color, or choose **Ungroup sessions…** to keep the panes open.
  **Close group…** closes the terminal sessions after confirmation.

The monitor saves groups and their order for live sessions across restarts.
Labels last until the session closes or the monitor restarts.

## Save and restore layouts

### Save one or more windows

**Save Layout** captures tabs, split panes, working directories, groups, and
the active tab and pane in each window. When several iTerm2 windows are open,
only the current one is checked by default. Check other windows or use
**Select all windows** to save them together. With one window open, the
selector stays hidden. Give the layout a name if you'd like.

| Save option | What reopens |
| --- | --- |
| **Save layout only** | Shells in the saved directories |
| **Choose conversations** | Selected Codex, agy, Claude Code, or Devin conversations with detected or pasted resume commands |
| **Exit & Save…** | The layout and conversations captured when selected idle Codex or agy sessions exit |

**Exit & Save…** saves the layout first. For Codex it checks the foreground
process's open filenames for a single session ID and saves it before exit.
It sends `/exit` once to each selected idle agent with a recognized empty prompt.
For Codex, it checks that the same process is still running and the input contains
only `/exit` before pressing Enter. If an earlier attempt left `/exit` in the
input, clear it before trying again.
If needed, it reads the resume command or a Codex `Session ID: <uuid>` line from
the exit output. The panel reports saved conversations and unconfirmed exits
separately. For missing IDs, paste any available commands and click **Save layout**.
You can leave any or all fields blank. Those panes reopen as shells in their
saved directories. Terminal panes stay open. Install iTerm2 Shell Integration for
automatic launches and reliable command boundaries.

### Restore a layout, group, or pane

1. Click **Resume** and pick a layout. The newest is selected by default.
2. Use **Select all panes**, the group checkboxes, or individual pane checkboxes
   to choose which panes to open. Expand a group to see its conversations.
3. Leave **Resume all** checked to start every saved conversation. Clear **Resume**
   on any pane to open a shell there, or clear **Resume all** for shells only.
4. Click **Resume** with the conversation count or **Restore layout only**.

Single-window layouts open in new tabs in the current window. Multi-window
layouts let you select entire windows and open a new window for each one
with selected panes. Existing windows and tabs stay open. Clear **Restore
window positions** to use iTerm2's default placement. If a display is missing,
the panel fits the saved windows onto an available display.

The panel where you clicked **Resume** controls the queue across all windows.
It starts conversations one at a time in saved pane order.
For Codex and agy, it checks the resume command and waits for the agent to be
ready. It can verify the command from the foreground process even when the
shell prompt is hidden.
Use **Show** to visit the current pane, **Pause** to wait before the next launch,
or **Stop** to leave the remaining panes as shells. If startup is uncertain,
check the pane and choose **Skip** to continue. The panel never resends a command
automatically. A paused queue stops after five minutes.

## Troubleshooting

| Symptom | What to try |
| --- | --- |
| Git is missing during installation | Run `xcode-select --install`, finish setup, then rerun the installer. |
| Panel is missing | Press `Cmd+Shift+M`. Check the Python API setting and try [manual startup](#manual-startup). |
| Panel is blank or frozen | Right-click **inside a terminal pane** and choose **Reload Agents Panel**. |
| **Updates paused** | Cards show the last known status. If the monitor stops responding, try [manual startup](#manual-startup). If it reports `already running`, reload the panel. |
| Repository or branch is missing | Install [Shell Integration](https://iterm2.com/documentation-shell-integration.html), open a new tab, and enter a Git repository. |
| Agent or status looks wrong | Check [supported processes and detection](#how-detection-works). |
| `already running` | A monitor is active. Open its panel with `Cmd+Shift+M`. |

<details>
<summary>Reload the panel from a terminal</summary>

With the monitor running, use the installed command below. From a source
checkout, use `uv run iterm-agents --reload-panel`.

```bash
"$HOME/.local/share/iterm-agents/venv/bin/iterm-agents" --reload-panel
```

The monitor checks for stalls in the active, visible panel and can rebuild
it automatically after a minute. Reloading keeps sessions, groups, labels,
and completion marks. Each window recovers its last synced search and
collapsed sections. Those preferences expire when the window closes or the
monitor restarts.

</details>

## How detection works

The monitor reads local processes, Git metadata, and visible terminal text
on your Mac. It serves the panel only on `127.0.0.1`. It detects agents in
local iTerm2 sessions. Remote CLIs over SSH and desktop apps are unsupported.

When iTerm2 reports [`working`](https://iterm2.com/3.7/documentation-session-status.html)
for the foreground agent, the panel can show **running** even if a narrow pane
cuts off the activity hint. The monitor also checks child processes, power
assertions, and English screen hints. CLI updates can change those hints.

<details>
<summary>Supported processes and detection details</summary>

| Agent | Detected process |
| --- | --- |
| Claude Code | `claude`, a native `claude/versions/<version>` binary, or Node running `@anthropic-ai/claude-code/cli.js` |
| Codex | `codex` |
| Cursor Agent | `cursor-agent`, or `node` / `agent` running Cursor Agent's `index.js` |
| Devin CLI | `devin` |
| Kimi Code | `kimi` or `kimi-code` |
| Qoder CN CLI | `qodercn`, `qoderclicn`, or its versioned binary |
| Antigravity CLI | `agy` or `antigravity` |

For Claude Code, either a `caffeinate` child or a matching `working` status
can identify a new turn. A spinner with a timer or interrupt hint can keep
that turn marked as running. If neither initial signal appears, the monitor
can miss the turn.

See [process detection](src/iterm_agents/detector.py), [screen signals](src/iterm_agents/screen_signals.py),
and [monitor diagnostics](docs/architecture.md#measuring-changes).

</details>

### Local data

The monitor saves layouts and sidebar settings in `~/Library/Application Support/iterm-agents/`.

- `layout.json` holds the 30 most recent manual saves, including any conversation references you chose to save.
- `sidebar.json` holds custom groups, membership, and card order for live sessions.

## Updates, startup, and uninstall

To update, rerun the [installer](#2-run-the-installer), then quit and reopen
iTerm2. AutoLaunch uses the installed executable's absolute path. If the monitor
exits unexpectedly while iTerm2 is open, AutoLaunch retries up to three times
after delays of 1, 3 and 10 seconds. Restarting clears temporary labels and
completion marks. Failed clicks are never replayed.

### Manual startup

```bash
"$HOME/.local/share/iterm-agents/venv/bin/iterm-agents"
```

Keep this tab open while the monitor runs. Press `Ctrl+C` to stop it.
The monitor selects a free port automatically. Append `--port 50123` to
choose a fixed port.

<details>
<summary>Disable automatic startup or uninstall</summary>

To disable automatic startup, remove the wrapper and restart iTerm2.

```bash
rm "$HOME/Library/Application Support/iTerm2/Scripts/AutoLaunch/iterm-agents.py"
```

To uninstall the default installation, also stop the monitor and remove
its installation folder. If you used `--install-dir`, substitute that path.

```bash
pkill -f 'bin/iterm-agents$'
rm -rf "$HOME/.local/share/iterm-agents"
```

These steps preserve your [local data](#local-data).

</details>

## Development

After configuring iTerm2, install [uv](https://docs.astral.sh/uv/getting-started/installation/)
and run the following in an iTerm2 tab.

```bash
git clone https://github.com/faithk7/iterm-agents.git
cd iterm-agents
uv sync
uv run iterm-agents
```

Restart the monitor after editing `src/`. Only one instance can run at a time.

<details>
<summary>Install from a checkout and configure AutoLaunch</summary>

- `bash install.sh --source .` installs a copy from the checkout. Run it again
  after edits. Use `--no-autolaunch` to skip wrapper setup or `--force-autolaunch`
  to replace an existing wrapper. See `bash install.sh --help` for all options.
- `uv run iterm-agents --install-autolaunch` points AutoLaunch at the checkout.
  Keep the checkout and `.venv` in place. After moving the checkout, recreate
  the environment and run `uv run iterm-agents --install-autolaunch --force`.

</details>

### Run checks

```bash
uv run pytest -q
uv run ruff check src/
uv run mypy src/
```

See the [architecture guide](docs/architecture.md) for module responsibilities,
data flow, and performance checks.

---

Derived from [it2ag](https://github.com/mkusaka/it2ag) by [@mkusaka](https://github.com/mkusaka).
[GPL-2.0](LICENSE) · [Attribution](NOTICE)
