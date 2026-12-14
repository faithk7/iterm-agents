# Performance and behavior guidelines

Before changing scans, rendering, focus, or recovery, read
[the architecture and measurement notes](docs/architecture.md). Add a regression
test for the behavior or cost your change could affect.

## Keep the panel responsive

- Share one scanner across windows. Publish changes to confirmed display rows.
  An unchanged scan must still advance completion checks without waking every view.
- Keep blocking process, filesystem, and Git work off the iTerm event loop.
  Bound concurrency and waiting time. Share outstanding reads because cancelling
  an async waiter cannot stop a blocked thread.
- Keep activation independent of scans. Give immediate press feedback, serialize
  activations, and let the newest queued destination win. A slow panel must
  not hold up delivery to other windows.
- Patch status, title, label, branch, and focus in place. Rebuild only when list
  structure changes. A new card field needs both initial and incremental rendering.
  Skip hidden work and refresh on visibility or reconnect.
- Bound caches, metrics, retries, and outstanding work. Prune closed sessions and
  windows. Keep diagnostics free of terminal text, paths, search terms, and labels.

## Preserve behavior

- Only fresh observations can complete a turn. Failed or unknown observations
  interrupt confirmation. Keep the last good cards during failures and distinguish
  a successful empty scan from a failure.
- Keep focus and view state local to the owning window. A late response must
  never undo a newer focus event. Respect manually hidden Toolbelts.
- Preserve keyboard navigation, search, selection, ordering, scroll position,
  and reduced motion. Defer disruptive writes during clicks, drags, menus, and
  edits. Flush deferred changes even if no further event arrives.
- Report failed user actions. Never retry a destructive or non-idempotent action
  automatically. Retain confirmation and membership checks for closing panes.
- For performance changes, run the native WebKit benchmark below on macOS
  before and after. Check work counts as well as timing. Report any untested
  hardware or long-duration scenarios.

  `uv run pytest -qs tests/test_webkit_transport.py -k 'large_panel or six_panel'`

# Applying changes to the running panel

After editing `src/iterm_agents/`, the Agents panel keeps running the old code until the monitor is reinstalled and restarted. Do both yourself; the user does not need to quit iTerm2.

1. Run the tests: `uv run pytest -q`
2. Reinstall from this checkout: `bash install.sh --source .` (installs to `~/.local/share/iterm-agents`; keeps the existing AutoLaunch wrapper)
3. Restart the monitor with `~/.local/share/iterm-agents/venv/bin/python restart.py`.
   This stops both checkout and installed copies, launches the managed wrapper
   under a one-shot macOS job, and checks the new monitor's diagnostics.
   A background process started with `nohup` can die when the command session ends.
   Verify with `ps -axo pid,command | grep '[i]term-agents'` in a separate command.
