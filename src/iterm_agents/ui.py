"""HTML UI template for the Toolbelt WebView."""

from __future__ import annotations

PANEL_CSS = """
  :root {
    color-scheme: dark;
    --canvas: #1e1e20;
    --surface: #2d2d30;
    --ink: #e6e5e3;
    --muted: #b2b1b6;
    --blue: #95cbfa;
    --ring: #70b4ef;
    --gold: #ebc781;
    --mint: #79d7bd;
    --radius: 13px;
    --pill: 9999px;
    --lift: inset 0 1px #ffffff0d, 0 3px 10px #0b0a101c, 0 12px 32px -8px #0b0a1012;
    --spring: linear(0, .14, .435, .73, .943, 1.055, 1.102, 1.094, 1.064, 1.03, 1.007, .99, 1);
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    background: var(--canvas); color: var(--ink);
    font: 12px -apple-system, BlinkMacSystemFont, sans-serif;
    -webkit-font-smoothing: antialiased;
  }
  button, input, select { font: inherit; color: inherit; border: 0; border-radius: var(--radius); }
  button { background: transparent; cursor: pointer; }
  button:disabled { opacity: .48; cursor: default; }
  :focus-visible { outline: 2px solid var(--ring); outline-offset: 1px; }
  input:where(:not([type="checkbox"])), select {
    width: 100%; padding: 7px 12px; background: var(--surface);
    box-shadow: inset 0 0 0 1px #ffffff14;
  }
  input::placeholder { color: var(--muted); }
  input:not([type="checkbox"]):focus, select:focus {
    outline: none; box-shadow: inset 0 0 0 1px var(--ring), 0 0 0 2px #70b4ef1c;
  }
  @media (prefers-reduced-motion: no-preference) {
    button { transition: transform 410ms var(--spring), background-color 150ms ease; }
    .refresh-btn:enabled:hover { transform: scale(1.05); }
    button:enabled:active, .refresh-btn:enabled:active {
      transform: scale(.95); transition-duration: 90ms;
    }
  }
"""

AGENT_MONITOR_HTML = (
    """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<style>
"""
    + PANEL_CSS
    + """
  body { padding: 6px 8px; -webkit-user-select: none; user-select: none; }
  input { -webkit-user-select: text; user-select: text; }
  .header { display: flex; gap: 6px; margin-bottom: 6px; }
  .header-actions {
    display: flex; flex: 2; padding: 3px;
    border-radius: var(--radius); background: var(--surface); box-shadow: var(--lift);
  }
  .header-actions:last-child { flex: 1; background: #283644; color: var(--blue); }
  .refresh-btn {
    flex: 1; min-width: 0; height: 27px; display: grid; place-items: center;
    border-radius: calc(var(--radius) - 3px);
  }
  .refresh-btn:hover:enabled { background: #ffffff14; }
  .refresh-btn svg { width: 15px; height: 15px; }
  .refresh-btn:focus-visible { outline-offset: -1px; }
  #toggle-repositories:not([data-expand="true"]) .repo-expand-bar { display: none; }
  .search { position: relative; margin-bottom: 6px; }
  .search svg {
    position: absolute; top: 50%; left: 11px; transform: translateY(-50%);
    color: var(--muted); pointer-events: none;
  }
  #search { padding-left: 31px; text-overflow: ellipsis; }
  .focus-hint, .connection-status {
    width: 100%; padding: 7px 12px; margin-bottom: 8px; overflow-wrap: anywhere;
    background: #ebc78118; color: var(--gold); border-radius: var(--radius); font-size: 11px;
  }
  #resume-queue { background: #70b4ef18; color: var(--ink); }
  #resume-queue progress { width: 100%; accent-color: var(--blue); }
  #resume-queue button { color: var(--blue); padding: 4px 8px; font-size: 12px; }
  .focus-hint { background: #70b4ef18; color: var(--blue); }

  .focus-hint:not([hidden]) ~ #sessions { visibility: hidden; }

  /* WebKit resolves :window-inactive from this WebView's own NSWindow, so the
     probe's scrollbar width reveals whether the panel's window is key. */
  #owner-probe {
    position: fixed; left: -100px; top: 0;
    width: 50px; height: 50px; overflow: scroll;
    contain: strict;
  }
  #owner-probe::-webkit-scrollbar { width: 1px; }
  #owner-probe::-webkit-scrollbar:window-inactive { width: 2px; }

  /* Hand is scoped to card groups: a stale hit-test after click resolves to
     the group, keeping the pointer a hand over cards only, not page margins. */
  .repo-group { margin-bottom: 6px; cursor: pointer; }
  .repo-header {
    position: sticky; top: 0; z-index: 1;
    display: flex; align-items: center; gap: 6px; padding: 3px 6px;
    background: var(--canvas); color: #dfdcae; font-weight: 600;
    border-radius: 8px;
  }
  .repo-header span:first-child { overflow-wrap: anywhere; }
  .chevron { color: var(--muted); line-height: 1; }
  .repo-header:hover { background: var(--surface); }
  .custom-group {
    margin: 4px 0; padding: 3px;
    border-radius: var(--radius);
    background: color-mix(in srgb, var(--group-color) 16%, var(--canvas));
  }
  .custom-group-header {
    position: relative; cursor: pointer; -webkit-user-drag: element;
    border-radius: 9px;
    background: color-mix(in srgb, var(--group-color) 85%, var(--canvas));
    color: var(--canvas);
  }
  .group-toggle {
    display: flex; align-items: center; gap: 5px; width: 100%; padding: 4px 8px;
    border-radius: inherit; font-size: 11px; font-weight: 600;
  }
  .group-toggle:hover { background: #ffffff1f; }
  .group-name {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .group-summary {
    margin-left: auto; color: #1e1e20e6; font-size: 10px;
    font-weight: 500; font-variant-numeric: tabular-nums; white-space: nowrap;
  }
  .agent {
    position: relative; padding: 4px 10px; margin-top: 3px;
    border-radius: 10px;
    background: var(--surface); box-shadow: var(--lift);
    cursor: pointer; -webkit-user-drag: element;
  }
  .agent.running { background: #393329; }
  .agent.awaiting-user { background: #253834; }
  .agent.selected { background: #204e70; }
  .agent:active { box-shadow: inset 0 0 0 2px var(--ring); }
  .agent:hover, .agent.focused { background-image: linear-gradient(#ffffff0e, #ffffff0e); }
  .agent.focused, .drop-target { outline: 2px solid var(--ring); outline-offset: 1px; }
  .drop-before { box-shadow: 0 -2px var(--ring); }
  .drop-after { box-shadow: 0 2px var(--ring); }
  .agent.current::before {
    content: ''; position: absolute;
    left: -4px; top: 20%; bottom: 20%; width: 3px;
    border-radius: var(--pill); background: #9c8aff;
  }
  .agent-top, .card-main {
    display: flex; align-items: center; gap: 5px;
  }
  .status {
    flex-shrink: 0; white-space: nowrap;
    font-weight: 600; font-size: 11px; line-height: 15px; color: var(--muted);
  }
  .running .status { color: var(--gold); }
  .awaiting-user .status { color: var(--mint); }
  .done-mark { width: 12px; height: 12px; vertical-align: -2px; }
  .running-dot {
    display: inline-block; width: 7px; height: 7px; margin: 0 2px 1px;
    background: currentColor; border-radius: 50%; box-shadow: 0 0 0 2px #ebc78125;
  }
  @media (prefers-reduced-motion: no-preference) {
    .running-dot { animation: pulse 1.6s ease-in-out var(--pulse-delay, 0s) infinite; }
    .agent.just-done { animation: done-glow .6s ease-out var(--flash-delay, 0s); }
  }
  @keyframes pulse { 50% { transform: scale(.8); opacity: .65; } }
  @keyframes done-glow { from { box-shadow: 0 0 12px #79d7bd70, inset 0 0 0 1px var(--mint); } }
  .agent-type, .label {
    flex-shrink: 0; margin-left: auto;
    font-size: 10px; line-height: 14px; font-weight: 500;
    padding: 0 6px; border-radius: var(--pill);
    background: #ffffff10; color: var(--muted);
  }
  .agent-type.agy { background: linear-gradient(to right, #234f85, #8d3043); color: #fff3f4; }
  .agent-type.claude { background: #57372c; color: #ffb18d; }
  .agent-type.codex { background: #233f5c; color: var(--blue); }
  .agent-type.cursor { background: #393953; color: #c7c7ff; }
  .agent-type.devin { background: #48344f; color: #e0b5f1; }
  .agent-type.kimi { background: #253450; color: #a1c2fc; }
  .agent-type.qodercn { background: #214632; color: #89e2a7; }
  .label {
    background: #dcdcaa16; color: #e6dfad; max-width: min(84px, 42%);
    overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  }
  .label-editor { position: absolute; inset: 2px 4px auto; z-index: 10; }
  .label-editor input {
    color: var(--ink); font-size: 11px; padding: 4px 8px; border-radius: 7px;
  }
  .ctx-menu {
    position: fixed;
    z-index: 20;
    min-width: min(135px, 95vw); padding: 6px;
    background: #333338fa;
    -webkit-backdrop-filter: blur(20px); backdrop-filter: blur(20px);
    border-radius: var(--radius);
    box-shadow: var(--lift), 0 10px 28px #09091138;
    outline: none;
    max-width: calc(100vw - 8px);
    max-height: calc(100vh - 8px);
    overflow: auto;
  }
  .ctx-item {
    display: block; width: 100%; text-align: left;
    padding: 6px 10px; overflow-wrap: anywhere;
  }
  .ctx-item:hover, .ctx-item:focus-visible { background: #285576; }
  .ctx-item[data-icon]::before, .ctx-menu:has([data-icon]) .ctx-item:not([data-icon])::before {
    content: attr(data-icon);
    display: inline-block;
    width: 18px; line-height: 18px; margin-right: 6px;
    border-radius: 50%; background: #ffffff0c; text-align: center; color: var(--muted);
  }
  .ctx-item:hover::before, .ctx-item:focus-visible::before { color: #fff; }
  .ctx-item[data-swatch]::before,
  .ctx-item[data-swatch]:hover::before,
  .ctx-item[data-swatch]:focus-visible::before { color: var(--swatch); }
  .ctx-message {
    max-width: 215px;
    padding: 6px 12px;
    font-size: 11px;
    overflow-wrap: anywhere;
  }
  .card-main { margin-top: 2px; gap: 6px; }
  .session-name {
    flex: 1; min-width: 0; font-size: 11px; font-weight: 500; line-height: 15px;
    overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  }
  .branch {
    flex: 1; min-width: 0;
    color: #e2a68b; font-size: 11px; line-height: 15px;
    overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  }
  .branch::before {
    content: '·'; margin-right: 5px; color: var(--muted); opacity: .6;
  }
  .count, .no-results {
    color: var(--muted); padding: 6px 0; font-size: 11px; text-align: center;
    font-variant-numeric: tabular-nums;
  }
  .no-results { padding: 16px 0; }
</style>
</head>
<body>
  <div class="header">
    <span class="header-actions">
      <button class="refresh-btn" id="collapse-groups" title="Collapse all custom groups"
              aria-label="Collapse all custom groups" onclick="collapseAllGroups()">
        <svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor"
             stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <rect x="2" y="6" width="9" height="8" rx="1.5"/>
          <path d="M5 6V3.5A1.5 1.5 0 0 1 6.5 2h6A1.5 1.5 0 0 1 14 3.5v6a1.5 1.5 0 0 1-1.5 1.5H11"/>
          <path d="M4.5 10h4"/>
        </svg>
      </button>
      <button class="refresh-btn" id="clear-all" disabled
              title="Mark all done in this window as read"
              aria-label="Mark all done in this window as read" onclick="clearAllDone()">
        <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5"
             stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <path d="m3 8 3.2 3.2L13 4.5"/>
        </svg>
      </button>
      <button class="refresh-btn" id="toggle-repositories" title="Collapse all repositories"
              aria-label="Collapse all repositories" onclick="toggleCollapseAll()" disabled>
        <svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor"
             stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <path d="M2 3.7A1.2 1.2 0 0 1 3.2 2.5h3.1l1.4 2h5.1
                   A1.2 1.2 0 0 1 14 5.7v6.6a1.2 1.2 0 0 1-1.2 1.2H3.2A1.2 1.2 0 0 1 2 12.3Z"/>
          <path d="M6 9h4"/>
          <path class="repo-expand-bar" d="M8 7v4"/>
        </svg>
      </button>
      <button class="refresh-btn" title="Refresh sessions" aria-label="Refresh sessions"
              onclick="loadSessions()">
        <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.3"
             stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <path d="M13 6a5.4 5.4 0 1 0 .2 3.5M13 2.5V6H9.5"/>
        </svg>
      </button>
    </span>
    <span class="header-actions">
      <button class="refresh-btn" title="Save Layout" aria-label="Save Layout"
              onclick="openLayoutPopup('save')">
        <svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor"
             stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <path d="M3.5 2.5h7l2 2v9h-9zM5.5 2.5v3h4v-3M5.5 13.5v-5h5v5"/>
        </svg>
      </button>
      <button class="refresh-btn" title="Resume" aria-label="Resume"
              onclick="openLayoutPopup('resume')">
        <svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor"
             stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <circle cx="8" cy="8" r="5.75"/>
          <path d="M7 5.5 10.5 8 7 10.5z"/>
        </svg>
      </button>
    </span>
  </div>
  <div class="search">
    <svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor"
         stroke-width="1.6" stroke-linecap="round" aria-hidden="true">
      <circle cx="6.8" cy="6.8" r="4.8"/><path d="m10.5 10.5 3.5 3.5"/>
    </svg>
    <input type="text" id="search" aria-label="Search sessions and groups"
           placeholder="Search sessions and groups…" oninput="searchSessions()">
  </div>
  <button class="focus-hint" id="focus-hint" onclick="bindPanelWindow()"
          aria-live="polite">Click to show sessions in this window</button>
  <div id="owner-probe" aria-hidden="true"><div style="height: 100px"></div></div>
  <div class="connection-status" id="connection-status" role="status" hidden></div>
  <div class="connection-status" id="group-status" role="status" hidden></div>
  <section id="resume-queue" class="connection-status" hidden>
    <div id="resume-note" role="status"></div>
    <progress id="resume-meter" aria-label="Resume progress"></progress>
    <button id="resume-show"
            onclick="focusSession(this.dataset.session, this.dataset.target)">Show</button>
    <button id="resume-toggle" onclick="controlResume(this.dataset.action)">Pause</button>
    <button onclick="controlResume('stop')">Stop</button>
  </section>
  <div class="connection-status" id="layout-status" role="status" hidden></div>
  <div id="sessions"><div class="no-results">Loading sessions…</div></div>
  <div class="count" id="count"></div>

  <script>
    let allSessions = [];
    let latestFocus = null;
    let renderDeferred = false;
    // Running→done transitions flash the card once. The delay keeps a re-render
    // inside the flash window from restarting it.
    const lastStates = new Map();
    const finishedAt = new Map();
    const FLASH_MS = 600;
    let focusedIndex = -1;
    // The browsing-context name survives reloads and belongs to this WebView.
    // localStorage/cookies would share ownership between different panels.
    const panelWindowPrefix = 'iterm-agents:window:';
    let panelWindowId = typeof window.name === 'string' &&
      window.name.startsWith(panelWindowPrefix)
      ? window.name.slice(panelWindowPrefix.length) : '';
    document.getElementById('focus-hint').hidden = !!panelWindowId;
    let bindingWindow = null;
    let panelFocusEpoch = 0;
    let eventsSource = null;
    let reconnectDelay = 3000;
    let reconnectTimer = null;

    // Bound the entire request, including JSON decoding. The deadline also
    // releases callers if a stalled transport fails to honour cancellation.
    async function panelRequest(url, json = false, options = {}, deadline = 8000) {
      const controller = new AbortController();
      let timer;
      try {
        return await Promise.race([
          (async () => {
            const response = await fetch(url, {...options, signal: controller.signal});
            if (response.ok === false) {
              const error = new Error('HTTP ' + response.status);
              error.status = response.status;
              throw error;
            }
            return json ? {response, data: await response.json()} : response;
          })(),
          new Promise((resolve, reject) => {
            timer = setTimeout(() => {
              controller.abort();
              reject(new Error('Request timed out'));
            }, deadline);
          }),
        ]);
      } finally {
        clearTimeout(timer);
      }
    }

    const statusTimers = new Map();
    const STATUS_MS = 5000;

    function showStatus(id, message) {
      clearTimeout(statusTimers.get(id));
      const status = document.getElementById(id);
      status.hidden = !message;
      status.textContent = message;
      if (message && id !== 'connection-status')
        statusTimers.set(id, setTimeout(() => showStatus(id, ''), STATUS_MS));
      else statusTimers.delete(id);
    }

    let lastQueue = '';
    function showQueue(value) {
      if (lastQueue === value) return;
      lastQueue = value;
      const box = document.getElementById('resume-queue');
      box.hidden = !value;
      if (!value) return;
      const queue = JSON.parse(value);
      box.dataset.queue = queue.id;
      const show = document.getElementById('resume-show');
      show.dataset.session = queue.session;
      show.dataset.target = queue.target;
      show.disabled = !queue.session;
      const meter = document.getElementById('resume-meter');
      meter.max = queue.total;
      meter.value = Math.max(0, queue.index - 1);
      const toggle = document.getElementById('resume-toggle');
      toggle.dataset.action = queue.paused ? 'continue' : 'pause';
      toggle.textContent = queue.paused ? (queue.issue ? 'Skip' : 'Continue') : 'Pause';
      document.getElementById('resume-note').textContent =
        (queue.paused ? 'Paused' : 'Starting') + ' ' + queue.agent +
        ' · ' + queue.index + '/' + queue.total + (queue.issue ? ' · ' + queue.issue : '');
    }

    async function controlResume(action) {
      const queue = document.getElementById('resume-queue').dataset.queue;
      try {
        await panelRequest('/api/layout', false, {
          method: 'POST', headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({action, queue, window: panelWindowId}),
        });
      } catch {
        showStatus('layout-status', 'Could not update the resume queue.');
      }
      loadSessions(true);
    }

    let layoutPopupPending = false;

    async function openLayoutPopup(mode) {
      if (layoutPopupPending) return;
      layoutPopupPending = true;
      showStatus('layout-status', '');
      try {
        if (!(await bindPanelWindow())) {
          throw new Error('Connect the Agents panel to this window and try again.');
        }
        const response = await fetch('/api/layout', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({action: 'open', mode, window: panelWindowId}),
        });
        if (!response.ok) throw new Error(await response.text());
        showStatus('layout-status', (await response.json()).message);
      } catch (error) {
        showStatus('layout-status', error.message);
      } finally {
        layoutPopupPending = false;
      }
    }

    let lastConnectionMessage = '';

    function connectionStatus(message) {
      if (message === lastConnectionMessage) return;
      if (!message && !document.hidden) requestRepaint();
      lastConnectionMessage = message;
      showStatus('connection-status', message);
    }

    function panelUrl(path) {
      return panelWindowId ? path + '?window=' + encodeURIComponent(panelWindowId) : path;
    }

    // Passing stillOwner marks a background attempt: it may recheck a bound
    // panel and stays silent, since the next activation retries anyway.
    async function bindPanelWindow(stillOwner) {
      if (panelWindowId && !stillOwner) return true;
      if (bindingWindow) return bindingWindow;
      const hint = document.getElementById('focus-hint');
      if (!stillOwner) hint.textContent = 'Connecting to this window…';
      const epoch = panelFocusEpoch;
      bindingWindow = (async () => {
        try {
          const {data} = await panelRequest('/api/panel-window', true);
          // WKWebView's hasFocus() can stay false after a real click. A blur
          // during the handshake, rather than that flag, invalidates ownership.
          if (!data.window_id || epoch !== panelFocusEpoch ||
              (stillOwner && !stillOwner())) return false;
          if (data.window_id === panelWindowId) return true;
          if (panelWindowId) resetView();
          panelWindowId = data.window_id;
          latestFocus = null;
          window.name = panelWindowPrefix + panelWindowId;
          hint.hidden = true;
          connectEvents();
          loadSessions();
          return true;
        } catch(e) {
          return false;
        }
      })();
      try {
        return await bindingWindow;
      } finally {
        bindingWindow = null;
        if (!panelWindowId && !stillOwner) {
          hint.textContent = 'Could not connect to this window. Click to retry.';
        }
      }
    }

    // Unlike hasFocus(), this needs no click: it reads only whether the
    // panel's own window is key, so other panels' windows cannot claim it.
    function ownerWindowIsKey() {
      const probe = document.getElementById('owner-probe');
      // WebKit re-resolves the scrollbar style only when it is rebuilt.
      probe.style.overflow = 'hidden';
      void probe.offsetWidth;
      probe.style.overflow = '';
      return probe.offsetWidth - probe.clientWidth === 1;
    }
    // WebKit drops a rule it cannot parse. Without :window-inactive every
    // panel would read as key and claim the current window, so leave binding
    // to clicks instead.
    const ownerProbeSupported = [...document.styleSheets].some(sheet =>
      [...sheet.cssRules].some(rule => (rule.selectorText || '').includes(':window-inactive')));
    let ownerWasKey = false;
    let lastOwnerProbeAt = -Infinity;
    let lastKeyAt = Date.now();
    function checkOwnerWindow() {
      if (document.hidden || !ownerProbeSupported || bindingWindow) return;
      // First binding stays fast; afterwards this only repairs ownership.
      // Pane markers arrive over the event connection and never wait on the scrollbar probe.
      const now = Date.now();
      if (now - lastOwnerProbeAt < (panelWindowId ? 1000 : 250)) return;
      lastOwnerProbeAt = now;
      const isKey = ownerProbeSupported && ownerWindowIsKey();
      if (isKey) {
        if (now - lastKeyAt > 30000) requestRepaint();
        lastKeyAt = now;
      }
      // Unbound panels retry while key; bound ones recheck once per
      // activation so a wrong binding corrects itself.
      if (isKey && (!panelWindowId || !ownerWasKey)) bindPanelWindow(ownerWindowIsKey);
      ownerWasKey = isKey;
    }
    setInterval(checkOwnerWindow, 250);

    // Auto-focus search input when the Toolbelt panel gets focus.
    // Use multiple strategies since embedded WebViews may not fire focus events.
    // Never steal focus from an open context menu or label editor.
    function focusSearch() {
      if (pointerDown || ctxMenu || labelEditorOpen || dragging) return;
      document.getElementById('search').focus({ preventScroll: true });
    }
    let hadFocus = document.hasFocus();
    window.addEventListener('focus', focusSearch);
    document.addEventListener('visibilitychange', () => {
      if (!document.hidden) focusSearch();
    });
    setInterval(() => {
      if (document.hidden) return;
      const hasFocus = document.hasFocus();
      if (hasFocus && !hadFocus) focusSearch();
      hadFocus = hasFocus;
    }, 200);

    document.addEventListener('keydown', (e) => {
      bindPanelWindow();
      // The context menu and label editor handle their own keys.
      if (ctxMenu || labelEditorOpen) return;
      if (e.key === 'Enter' && e.target?.closest?.('button')) return;
      const items = getAgentElements();
      const search = document.getElementById('search');

      if (e.key === 'ContextMenu' || (e.shiftKey && e.key === 'F10')) {
        const target = e.target?.closest?.('.custom-group-header') || items[focusedIndex];
        if (!target) return;
        e.preventDefault();
        const {left, bottom} = target.getBoundingClientRect();
        openActions(target, left, bottom);
      } else if (e.key === 'ArrowDown') {
        e.preventDefault();
        if (items.length === 0) return;
        focusedIndex = Math.min(focusedIndex + 1, items.length - 1);
        updateFocus(items);
      } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        if (focusedIndex <= 0) {
          // Go back to search box
          focusedIndex = -1;
          clearFocus(items);
          search.focus();
        } else {
          focusedIndex--;
          updateFocus(items);
        }
      } else if (e.key === 'Enter' && focusedIndex >= 0 && focusedIndex < items.length) {
        e.preventDefault();
        items[focusedIndex].click();
      } else if (e.key === 'Escape') {
        clearSelection();
        focusedIndex = -1;
        clearFocus(items);
        search.focus();
        search.select();
      }
    });

    function getAgentElements() {
      return [...document.querySelectorAll('.agent')];
    }

    function updateFocus(items) {
      clearFocus(items);
      if (focusedIndex >= 0 && focusedIndex < items.length) {
        items[focusedIndex].classList.add('focused');
        items[focusedIndex].scrollIntoView({ block: 'nearest' });
        // Remove focus from search so arrow keys don't move cursor
        document.getElementById('search').blur();
      }
    }

    function clearFocus(items) {
      for (const el of items) el.classList.remove('focused');
    }

    // A refresh rewriting the row eats the click, so defer DOM writes until
    // the button is released. Click fires just after pointerup, so keep
    // suppressing briefly or a refresh in that gap still swallows the click.
    let pointerDown = false;
    let pointerSeq = 0;
    let cardPress = null;
    document.addEventListener('pointerdown', (e) => {
      bindPanelWindow();
      pointerDown = true;
      const seq = ++pointerSeq;
      // Window changes can interrupt pointerup/click in the Toolbelt WebView.
      // Bound the render guard even when the release event never arrives.
      setTimeout(() => releasePointer(seq), 1000);
      const card = e.target.closest && e.target.closest('.agent');
      cardPress = card && !ctxMenu && !labelEditorOpen && e.button === 0 &&
        !isSelectClick(e) && !e.target.closest('.label-editor') &&
        (!e.pointerType || e.pointerType === 'mouse')
        ? {session: card.dataset.session, x: e.clientX, y: e.clientY, activated: false}
        : null;
    }, true);
    function releasePointer(seq) {
      if (pointerSeq !== seq) return;
      pointerDown = false;
      if (renderDeferred) renderSessions(filteredSessions());
    }
    function matchesCardPress(e, card) {
      return cardPress && card?.dataset.session === cardPress.session &&
        Math.abs(e.clientX - cardPress.x) < 5 && Math.abs(e.clientY - cardPress.y) < 5;
    }
    document.addEventListener('pointerup', (e) => {
      const seq = pointerSeq;
      setTimeout(() => releasePointer(seq), 300);
      // Activate on release before an iTerm window switch can swallow the click.
      const card = e.target.closest?.('.agent');
      if (e.button === 0 && matchesCardPress(e, card) &&
          !e.target.closest('.label-editor')) {
        cardPress.activated = true;
        focusSession(cardPress.session);
      }
    }, true);
    document.addEventListener('pointercancel', () => {
      pointerDown = false;
      cardPress = null;
    }, true);
    window.addEventListener('blur', () => {
      pointerDown = false;
      panelFocusEpoch++;
    });

    // Collapsed repositories and groups persist across re-renders.
    const collapsedRepos = new Set();
    const collapsedGroups = new Set();
    let viewEdited = false;
    let viewTimer = null;
    function resetView() {
      showQueue('');
      clearTimeout(viewTimer);
      viewEdited = false;
      collapsedRepos.clear();
      collapsedGroups.clear();
      document.getElementById('search').value = '';
      selectedSessions.clear();
      lastStates.clear();
      finishedAt.clear();
      allSessions = [];
      hasSessionSnapshot = false;
      renderSessions([]);
    }

    function saveView() {
      if (!panelWindowId || eventsSource?.socket.readyState !== 1) return;
      const message = JSON.stringify({
        event: 'view-state', search: document.getElementById('search').value,
        repos: [...collapsedRepos], groups: [...collapsedGroups],
      });
      if (new TextEncoder().encode(message).length < 32768) eventsSource.socket.send(message);
    }

    function viewChanged() {
      viewEdited = true;
      clearTimeout(viewTimer);
      viewTimer = setTimeout(saveView, 150);
    }
    let closingGroup = false;
    let dragging = null;
    let dropTarget = null;
    let dropStyle = '';
    const groupColors = [
      ['Blue', '#79b8f3'], ['Orange', '#f1ad79'], ['Green', '#71c9a2'],
      ['Purple', '#c1a0ec'], ['Yellow', '#e2c477'], ['Pink', '#eaa1c5'],
      ['Teal', '#5bc8d8'], ['Coral', '#f08383'], ['Lime', '#aad96c'],
      ['Fuchsia', '#e88be6'], ['Indigo', '#909ff8'], ['Slate', '#b5bfc9'],
    ];
    const sessionsPanel = document.getElementById('sessions');
    const repoToggle = document.getElementById('toggle-repositories');

    sessionsPanel.addEventListener('click', (e) => {
      const groupToggle = e.target.closest('.group-toggle');
      if (groupToggle) {
        const id = groupToggle.closest('.custom-group').dataset.group;
        if (!collapsedGroups.delete(id)) collapsedGroups.add(id);
        viewChanged();
        filterSessions(true);
        if (e.detail === 0) {
          document.querySelector(`.custom-group[data-group="${id}"] .group-toggle`)
            ?.focus({preventScroll: true});
        }
        return;
      }
      const header = e.target.closest('.repo-header');
      if (header) {
        toggleGroup(header.parentElement.dataset.key);
        return;
      }
      const card = e.target.closest('.agent');
      if (card && isSelectClick(e)) {
        selectCard(card);
        return;
      }
      if (card) {
        clearSelection();
        const clickedSessionId = card.dataset.session;
        const keyboardClick = e.detail === 0;
        const alreadyActivated = !keyboardClick && cardPress?.activated &&
          matchesCardPress(e, card);
        cardPress = null;
        if (alreadyActivated) return;
        const hit = !keyboardClick && document.elementFromPoint && Number.isFinite(e.clientX)
          ? document.elementFromPoint(e.clientX, e.clientY) : null;
        const hitCard = hit && hit.closest ? hit.closest('.agent') : null;
        // elementFromPoint reflects the card currently visible beneath the
        // pointer. This avoids both stale WebKit click targets and stale press
        // state carried across an iTerm window switch.
        const sessionId = hitCard ? hitCard.dataset.session : clickedSessionId;
        focusSession(sessionId);
      }
    });

    // Selected session IDs; persists across re-renders like the collapsed sets.
    const selectedSessions = new Set();
    const isSelectClick = e => e.metaKey || e.ctrlKey || e.shiftKey;

    function selectCard(card) {
      const id = card.dataset.session;
      if (!selectedSessions.delete(id)) selectedSessions.add(id);
      filterSessions(true);
    }

    function clearSelection() {
      if (!selectedSessions.size) return;
      selectedSessions.clear();
      filterSessions(true);
    }

    // Keep polling from replacing cards while a menu or editor is open.
    let ctxMenu = null;
    let labelEditorOpen = false;

    sessionsPanel.addEventListener('contextmenu', (e) => {
      const target = e.target.closest('.custom-group-header, .agent');
      if (!target) return;
      e.preventDefault();
      if (selectedSessions.size > 1 && selectedSessions.has(target.dataset.session)) {
        openSelectionMenu(e.clientX, e.clientY);
      } else {
        openActions(target, e.clientX, e.clientY);
      }
    });

    function openActions(target, x, y) {
      if (target.classList.contains('agent')) openCtxMenu(target.dataset.session, x, y);
      else openGroupMenu(target, x, y);
    }

    sessionsPanel.addEventListener('dragstart', (e) => {
      const source = e.target.closest('.custom-group-header, .agent');
      if (!source) return;
      if (ctxMenu || labelEditorOpen) {
        e.preventDefault();
        return;
      }
      cardPress = null;
      dragging = {
        repo: source.closest('.repo-group').dataset.key,
        group: source.closest('.custom-group')?.dataset.group || '',
        session: source.closest('.agent')?.dataset.session || '',
        pane: e.altKey && source.classList.contains('agent'),
      };
      pointerDown = false;
      e.dataTransfer.effectAllowed = dragging.pane ? 'copyMove' : 'move';
      // WebKit needs a payload to start a drag. Keep the IDs in the panel.
      e.dataTransfer.setData('text/plain', dragging.session ? 'Move session' : 'Move group');
    });

    function insertionTarget(area, target, rect, clientY) {
      const before = clientY < rect.top + rect.height / 2;
      return {area, target, before, style: before ? 'drop-before' : 'drop-after'};
    }

    function dragDestination(e) {
      if (!dragging || e.target.closest('.repo-group')?.dataset.key !== dragging.repo) return null;
      const card = e.target.closest('.agent');
      const groupArea = e.target.closest('.custom-group');
      const group = groupArea?.dataset.group || '';
      if (dragging.pane) {
        const destination = card?.dataset.session || '';
        if (!group || destination === dragging.session) return null;
        const placement = card
          ? insertionTarget(card, destination, card.getBoundingClientRect(), e.clientY)
          : {area: groupArea, before: false, style: 'drop-target'};
        return {...placement, group, destination, movePane: true};
      }
      if (dragging.session) {
        if (group === dragging.group) {
          if (!card || card.dataset.session === dragging.session) return null;
          return insertionTarget(card, `session:${card.dataset.session}`,
            card.getBoundingClientRect(), e.clientY);
        }
        const header = e.target.closest('.custom-group-header');
        if (!dragging.group && header) {
          const rect = header.getBoundingClientRect();
          // The center accepts a new member, while the edges place a loose card beside the group.
          if (Math.abs(e.clientY - rect.top - rect.height / 2) > rect.height / 4)
            return insertionTarget(groupArea, `group:${group}`, rect, e.clientY);
        }
        const area = groupArea || e.target.closest('.repo-header');
        return area ? {area, group, style: 'drop-target'} : null;
      }
      if (group === dragging.group) return null;
      if (groupArea) return insertionTarget(groupArea, `group:${group}`,
        groupArea.querySelector('.custom-group-header').getBoundingClientRect(), e.clientY);
      return card ? insertionTarget(card, `session:${card.dataset.session}`,
        card.getBoundingClientRect(), e.clientY) : null;
    }

    function highlightDropTarget(target, style = '') {
      if (dropTarget === target && dropStyle === style) return;
      dropTarget?.classList.remove(dropStyle);
      dropTarget = target;
      dropStyle = style;
      dropTarget?.classList.add(style);
    }

    sessionsPanel.addEventListener('dragover', (e) => {
      const destination = dragDestination(e);
      highlightDropTarget(destination?.area || null, destination?.style);
      if (!destination) return;
      e.preventDefault();
      // macOS WebKit can limit the native drag operation to copy while Option is held.
      e.dataTransfer.dropEffect = destination.movePane && e.dataTransfer.effectAllowed === 'copy'
        ? 'copy' : 'move';
    });
    sessionsPanel.addEventListener('dragleave', (e) => {
      if (dropTarget && !dropTarget.contains(e.relatedTarget)) highlightDropTarget(null);
    });
    sessionsPanel.addEventListener('drop', (e) => {
      const destination = dragDestination(e);
      if (!destination) return;
      e.preventDefault();
      const {session, group} = dragging;
      dragging = null;
      highlightDropTarget(null);
      if (destination.movePane) {
        movePaneIntoGroup(
          session, destination.destination, destination.group, destination.before,
        );
        return;
      }
      editGroup(destination.target ? {
        action: 'reorder', ...(session ? {session} : {group}),
        target: destination.target, before: destination.before,
      } : {action: 'move', session, group: destination.group});
    });
    document.addEventListener('dragend', () => {
      dragging = null;
      highlightDropTarget(null);
    });

    // A menu entry that asks "Cancel / <label>" before running a group change.
    function confirmItem(label, message, run, x, y) {
      return [`${label}…`, () => openMenu([['Cancel', () => {}], [label, run]], x, y, message)];
    }

    function openCtxMenu(sessionId, x, y) {
      const session = allSessions.find(s => s.id === sessionId);
      const items = [
        ['Add to group…', () => openGroupPicker(session, x, y)],
        ['Label…', () => openLabelEditor(sessionId)],
        ['Focus session', () => focusSession(sessionId)],
      ];
      if (session?.group) {
        items.splice(1, 0, confirmItem('Remove from group',
          `Remove this session from “${session.group.name}”?`,
          () => editGroup({action: 'move', session: sessionId}), x, y));
      }
      if (session?.agent_state === 'awaiting_user')
        items.push(['Mark as read', () => markSessionRead(sessionId)]);
      if (session) {
        const siblings = itemsInRepo(session.root_repo || '');
        const targets = siblings.flatMap(([, rows]) => rows)
          .filter(row => row.group && row.id !== sessionId);
        if (targets.length) items.push(['Move to grouped tab…', () => openMenu(
          targets.map(row => [`${row.group.name} · ${row.label || row.name || 'Terminal'}`,
            () => movePaneIntoGroup(sessionId, row.id, row.group.id)]), x, y,
          'Choose a destination pane')]);
        const keys = session.group
          ? (siblings.find(([key]) => key === `group:${session.group.id}`)?.[1] || [])
            .map(row => `session:${row.id}`)
          : siblings.map(([key]) => key);
        addReorderActions(items, keys, `session:${sessionId}`, {session: sessionId});
      }
      openMenu(items, x, y);
    }

    function sidebarItems(sessions) {
      const items = new Map();
      for (const s of sessions) {
        const key = s.group ? `group:${s.group.id}` : `session:${s.id}`;
        if (!items.has(key)) items.set(key, []);
        items.get(key).push(s);
      }
      for (const rows of items.values()) {
        rows.sort((a, b) => (a.group_position ?? 0) - (b.group_position ?? 0));
      }
      return [...items].sort(([, a], [, b]) =>
        (a[0].sidebar_position ?? 0) - (b[0].sidebar_position ?? 0));
    }

    function itemsInRepo(repo) {
      return sidebarItems(allSessions.filter(s => (s.root_repo || '') === repo));
    }

    function addReorderActions(items, keys, key, source) {
      const index = keys.indexOf(key);
      if (index < 0) return;
      const above = keys[index - 1];
      const below = keys[index + 1];
      if (above) items.push(['Move up', () => editGroup({
        action: 'reorder', ...source, target: above, before: true,
      })]);
      if (below) items.push(['Move down', () => editGroup({
        action: 'reorder', ...source, target: below, before: false,
      })]);
    }

    function openGroupPicker(session, x, y) {
      if (session) pickGroup([session], x, y);
    }

    function nextGroupColor(repo, anchorId) {
      const repoCounts = new Map();
      const globalCounts = new Map();
      const seenGroups = new Set();
      for (const s of allSessions) {
        if (!s.group || seenGroups.has(s.group.id)) continue;
        seenGroups.add(s.group.id);
        const color = s.group.color;
        globalCounts.set(color, (globalCounts.get(color) || 0) + 1);
        if ((s.root_repo || '') === repo)
          repoCounts.set(color, (repoCounts.get(color) || 0) + 1);
      }
      const repoItems = itemsInRepo(repo);
      const anchorIndex = repoItems.findIndex(([, rows]) =>
        rows.some(s => s.id === anchorId));
      const adjacent = new Set();
      if (anchorIndex >= 0) {
        for (let i = anchorIndex; i >= 0; i--) {
          if (repoItems[i][1][0].group) {
            adjacent.add(repoItems[i][1][0].group.color);
            break;
          }
        }
        for (let i = anchorIndex + 1; i < repoItems.length; i++) {
          if (repoItems[i][1][0].group) {
            adjacent.add(repoItems[i][1][0].group.color);
            break;
          }
        }
      }
      let bestColor = groupColors[0][1];
      let bestScore = null;
      for (const [, color] of groupColors) {
        const score = [
          repoCounts.get(color) || 0,
          adjacent.has(color) ? 1 : 0,
          globalCounts.get(color) || 0,
        ];
        if (!bestScore ||
            score[0] < bestScore[0] ||
            (score[0] === bestScore[0] && (
              score[1] < bestScore[1] ||
              (score[1] === bestScore[1] && score[2] < bestScore[2])
            ))) {
          bestScore = score;
          bestColor = color;
        }
      }
      return bestColor;
    }

    function pickGroup(sessions, x, y) {
      const ids = sessions.map(s => s.id);
      const repo = sessions[0].root_repo || '';
      const groups = itemsInRepo(repo)
        .map(([, rows]) => rows[0].group).filter(Boolean);
      const items = [['New group…', () => openTextEditor(
        sessionCard(ids[0]), '', 'Group name', name => {
          if (name) editGroup({action: 'create', sessions: ids, name,
            color: nextGroupColor(repo, ids[0])});
        })]];
      for (const group of groups) {
        if (sessions.some(s => s.group?.id !== group.id))
          items.push([group.name, () => editGroup({
            action: 'move', sessions: ids, group: group.id,
          })]);
      }
      openMenu(items, x, y);
    }

    function openSelectionMenu(x, y) {
      const sessions = allSessions.filter(s => selectedSessions.has(s.id));
      if (!sessions.length) return;
      const ids = sessions.map(s => s.id);
      const count = `${ids.length} ${ids.length === 1 ? 'session' : 'sessions'}`;
      const items = [];
      // Groups are repo-scoped, so grouping only applies to one repo's sessions.
      if (new Set(sessions.map(s => s.root_repo || '')).size === 1)
        items.push([`Add ${count} to group…`, () => pickGroup(sessions, x, y)]);
      if (sessions.some(s => s.group))
        items.push(confirmItem('Remove from group', `Remove ${count} from their groups?`,
          () => editGroup({action: 'move', sessions: ids}), x, y));
      if (!closingGroup) {
        items.push([`Close ${count}…`, () => openMenu([
          ['Cancel', () => {}],
          [`Close ${count}`, () => {
            selectedSessions.clear();
            editGroup({action: 'close', sessions: ids});
          }],
        ], x, y, `Close ${count}? Running commands may stop.`)]);
      }
      items.push(['Clear selection', clearSelection]);
      openMenu(items, x, y);
    }

    function openGroupMenu(header, x, y) {
      const id = header.closest('.custom-group').dataset.group;
      const itemsInOrder = itemsInRepo(header.closest('.repo-group').dataset.key);
      const index = itemsInOrder.findIndex(([key]) => key === `group:${id}`);
      const group = itemsInOrder[index]?.[1][0].group;
      if (!group) return;
      const items = [
        ['Rename group…', () => openTextEditor(header, group.name, 'Group name', name => {
          if (name) editGroup({action: 'rename', group: id, name});
        })],
        ['Change color…', () => openMenu(groupColors.map(([name, color]) =>
          [name, () => editGroup({action: 'recolor', group: id, color}), color]), x, y)],
      ];
      addReorderActions(items, itemsInOrder.map(([key]) => key), `group:${id}`, {group: id});
      items.push(confirmItem('Ungroup sessions',
        `Dissolve “${group.name}”? Its sessions stay open.`,
        () => editGroup({action: 'ungroup', group: id}), x, y));
      if (!closingGroup) {
        items.push(['Close group…', () => {
          const sessions = itemsInOrder[index][1].map(s => s.id);
          const count = `${sessions.length} ${sessions.length === 1 ? 'session' : 'sessions'}`;
          openMenu([
            ['Cancel', () => {}],
            [`Close ${count}`, () => editGroup({action: 'close', group: id, sessions})],
          ], x, y, `Close “${group.name}” and its ${count}? Running commands may stop.`);
        }]);
      }
      openMenu(items, x, y);
    }

    // Leading glyph per action, drawn from data-icon so the label text stays plain.
    const menuIcons = [
      [/^Cancel/, '↩'], [/^Close/, '✕'], [/^Add .*group/, '⊕'], [/^New group/, '+'],
      [/^(Label|Rename)/, '✎'], [/^Focus/, '◎'], [/^Remove from group/, '⊖'],
      [/^Ungroup/, '⊘'], [/^Mark as read/, '✓'], [/^Move to/, '⇥'],
      [/^Move up/, '↑'], [/^Move down/, '↓'],
      [/^Change color/, '◐'], [/^Clear selection/, '↺'],
    ];

    function openMenu(items, x, y, message = '') {
      closeCtxMenu();
      closeLabelEditor();
      const menu = document.createElement('div');
      menu.className = 'ctx-menu';
      if (message) {
        const prompt = document.createElement('div');
        prompt.className = 'ctx-message';
        prompt.textContent = message;
        menu.appendChild(prompt);
        menu.setAttribute('role', 'group');
        menu.setAttribute('aria-label', message);
      }
      for (const [label, action, swatch] of items) {
        const item = document.createElement('button');
        item.type = 'button';
        item.className = 'ctx-item';
        item.textContent = label;
        const icon = swatch ? '●' : menuIcons.find(([re]) => re.test(label))?.[1];
        if (icon) item.dataset.icon = icon;
        if (swatch) {
          item.dataset.swatch = '';
          item.style.setProperty('--swatch', swatch);
        }
        item.addEventListener('click', (e) => {
          e.stopPropagation();
          closeCtxMenu();
          action();
        });
        menu.appendChild(item);
      }
      document.body.appendChild(menu);
      menu.style.left = Math.max(4, Math.min(x, window.innerWidth - menu.offsetWidth - 4)) + 'px';
      menu.style.top = Math.max(4, Math.min(y, window.innerHeight - menu.offsetHeight - 4)) + 'px';
      // Focus the menu so the webview actually receives the Esc key — a
      // right-click alone does not move keyboard focus off the terminal.
      menu.tabIndex = -1;
      ctxMenu = menu;
      (message ? menu.querySelector('.ctx-item') : menu).focus({ preventScroll: true });
    }

    function movePaneIntoGroup(session, destination, group, before = false) {
      return editGroup({action: 'move-pane', session, destination, group, before});
    }

    async function editGroup(change) {
      const closing = change.action === 'close';
      const movingPane = change.action === 'move-pane';
      if (closing) {
        if (closingGroup) return;
        closingGroup = true;
        showStatus('group-status', 'Waiting for iTerm2 to close sessions…');
      } else if (!closingGroup) {
        showStatus('group-status', '');
      }
      let message;
      try {
        if (!panelWindowId) throw new Error('Window unavailable');
        const result = await panelRequest('/api/groups', closing || movingPane, {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({...change, window: panelWindowId}),
        }, closing ? 120000 : 8000);
        if (closing) {
          const {closed, total} = result.data;
          message = closed === total ? '' : `Closed ${closed} of ${total} sessions.`;
        } else if (movingPane) {
          message = result.data.moved ? 'Pane moved.' : 'Pane is already in that position.';
        }
      } catch (error) {
        if (error.status === 507) {
          message = 'Changes applied. Could not save them for the next restart.';
        } else if (closing) {
          message = error.status === 409
            ? `${change.group ? 'Group' : 'Selection'} changed or is closing. ` +
              'Check its sessions and try again.'
            : 'Could not confirm the close result. Check which sessions are still open.';
        } else if (movingPane) {
          if (error.status === 501) message = 'Upgrade iTerm2 to move panes.';
          else if (error.status === 422) message = 'Move tmux panes from iTerm2.';
          else if (error.status === 409 && !change.destination)
            message = 'Drop onto a session card to choose the destination tab.';
          else message = 'Could not confirm the pane move. Check the sessions and try again.';
        } else {
          message = change.action === 'reorder'
            ? 'Could not reorder items. Try again.' : 'Could not update group. Try again.';
        }
      } finally {
        if (closing) closingGroup = false;
      }
      if (message !== undefined) showStatus('group-status', message);
      await loadSessions();
    }

    function closeCtxMenu() {
      if (ctxMenu) { ctxMenu.remove(); ctxMenu = null; }
    }

    // While a menu or the label editor is open, the first outside click is
    // spent dismissing it — captured here so it can't also jump to a session,
    // toggle a group, or hit a header button underneath.
    document.addEventListener('click', (e) => {
      if (ctxMenu) {
        if (ctxMenu.contains(e.target)) return;
        e.preventDefault();
        e.stopPropagation();
        closeCtxMenu();
      } else if (labelEditorOpen && !e.target.closest('.label-editor')) {
        e.preventDefault();
        e.stopPropagation();
        closeLabelEditor();
      }
    }, true);
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') closeCtxMenu();
    });
    // Clicks outside the webview never reach the page; the window blur does.
    window.addEventListener('blur', closeCtxMenu);

    async function markSessionRead(sessionId) {
      try {
        await panelRequest(panelUrl('/api/clear') + '&session=' + encodeURIComponent(sessionId));
      } catch(e) {
        showStatus('group-status', 'Could not mark the session as read.');
        return;
      }
      acknowledgeCard(sessionId);
    }

    function acknowledgeCard(sessionId) {
      const s = allSessions.find(x => x.id === sessionId);
      if (!s || s.agent_state !== 'awaiting_user') return;
      s.agent_state = 'idle';
      s.awaiting_user = false;
      lastStates.set(sessionId, 'idle');
      finishedAt.delete(sessionId);
      renderSessions(filteredSessions());
    }

    function sessionCard(sessionId) {
      return document.querySelector(`.agent[data-session="${CSS.escape(sessionId)}"]`);
    }

    function openLabelEditor(sessionId) {
      const session = allSessions.find(s => s.id === sessionId);
      openTextEditor(sessionCard(sessionId), session?.label || '', 'Label…',
        label => saveLabel(sessionId, label));
    }

    function openTextEditor(anchor, value, title, save) {
      if (!anchor || !anchor.isConnected) return;
      closeLabelEditor();
      const wrap = document.createElement('div');
      wrap.className = 'label-editor';
      const input = document.createElement('input');
      input.value = value;
      input.placeholder = title;
      input.setAttribute('aria-label', title);
      input.maxLength = 40;
      wrap.appendChild(input);
      wrap.addEventListener('click', e => e.stopPropagation());
      anchor.appendChild(wrap);
      labelEditorOpen = true;
      input.focus();
      input.select();
      input.addEventListener('keydown', (e) => {
        e.stopPropagation();
        if (e.isComposing) return;
        if (e.key === 'Enter') {
          closeLabelEditor();
          save(input.value.trim());
        }
        else if (e.key === 'Escape') closeLabelEditor();
      });
      input.addEventListener('blur', () => setTimeout(() => {
        if (wrap.isConnected) closeLabelEditor();
      }, 100));
    }

    function closeLabelEditor() {
      const ed = document.querySelector('.label-editor');
      if (ed) ed.remove();
      labelEditorOpen = false;
    }

    async function saveLabel(sessionId, label) {
      try {
        await panelRequest(panelUrl('/api/label') + '&session=' + encodeURIComponent(sessionId) +
                    '&label=' + encodeURIComponent(label));
      } catch(e) {
        showStatus('group-status', 'Could not save the label.');
        return;
      }
      await loadSessions(true);
    }

    function toggleGroup(key) {
      if (collapsedRepos.has(key)) collapsedRepos.delete(key);
      else collapsedRepos.add(key);
      viewChanged();
      filterSessions(true);
    }

    function collapseAllGroups() {
      for (const session of allSessions) {
        if (session.group) collapsedGroups.add(session.group.id);
      }
      viewChanged();
      filterSessions(true);
    }

    function toggleCollapseAll() {
      const keys = [...document.querySelectorAll('.repo-group')]
        .map(g => g.dataset.key);
      const expand = repoToggle.dataset.expand === 'true';
      for (const key of keys) {
        if (expand) collapsedRepos.delete(key);
        else collapsedRepos.add(key);
      }
      if (expand) collapsedGroups.clear();
      viewChanged();
      filterSessions(true);
    }

    let loadingSessions = false;
    let reloadSessionsPending = false;
    let hasSessionSnapshot = false;
    let sessionFailures = 0;
    let nextSessionRetryAt = 0;
    let lastSuccessfulPollAt = 0;

    async function loadSessions(force) {
      if (!panelWindowId) return;
      if (!force && Date.now() < nextSessionRetryAt) return;
      if (loadingSessions) {
        reloadSessionsPending = true;
        return;
      }
      loadingSessions = true;
      const requestedWindowId = panelWindowId;
      const requestedFocus = latestFocus;
      try {
        const url = panelUrl('/api/sessions');
        const {response: res, data: sessions} = await panelRequest(
          url + '&cached=1' +
          (document.hidden ? '&hidden=1' : ''), true);
        if (!Array.isArray(sessions)) throw new Error('Invalid session snapshot');
        // A previous owner's request may finish after rebinding.
        if (requestedWindowId !== panelWindowId) return;
        // Old rows can predate this window. Only the native window snapshot
        // can invalidate its binding; never guess from a missing cached row.
        if (res.headers?.get('X-Agents-Window') === 'missing') {
          resetView();
          panelWindowId = '';
          latestFocus = null;
          window.name = '';
          const hint = document.getElementById('focus-hint');
          hint.hidden = false;
          hint.textContent = 'Click to show sessions in this window';
          connectEvents();
          return;
        }
        const progress = res.headers?.get('X-Agents-Resume');
        showQueue(progress?.startsWith('{') ? progress : '');
        const live = new Set();
        for (const s of sessions) {
          live.add(s.id);
          if (latestFocus && requestedFocus !== latestFocus) s.focused = latestFocus.has(s.id);
          if (lastStates.get(s.id) === 'running' && s.agent_state === 'awaiting_user')
            finishedAt.set(s.id, Date.now());
          else if (s.agent_state !== 'awaiting_user') finishedAt.delete(s.id);
          lastStates.set(s.id, s.agent_state);
        }
        for (const id of lastStates.keys()) {
          if (!live.has(id)) {
            lastStates.delete(id);
            finishedAt.delete(id);
            selectedSessions.delete(id);
          }
        }
        allSessions = sessions;
        renderSessions(filteredSessions());
        hasSessionSnapshot = true;
        sessionFailures = 0;
        nextSessionRetryAt = 0;
        lastSuccessfulPollAt = Date.now();
        connectionStatus(res.headers?.get('X-Agents-Stale') === '1'
          ? 'Updates paused. Showing the last available statuses.' : '');
      } catch(e) {
        if (requestedWindowId !== panelWindowId) return;
        sessionFailures++;
        nextSessionRetryAt = Date.now() + Math.min(15000, 1000 * 2 ** (sessionFailures - 1));
        connectionStatus(sessionFailures >= 3
          ? 'Updates paused. Check that iterm-agents is running.'
          : 'Updates paused. Reconnecting…');
        if (!hasSessionSnapshot) {
          document.getElementById('sessions').innerHTML =
            '<div class="no-results">Waiting for sessions…</div>';
        }
      } finally {
        loadingSessions = false;
        // Binding or a scan update can arrive during the first fetch. Retry
        // immediately instead of leaving a new panel blank until the next poll.
        if (reloadSessionsPending || requestedWindowId !== panelWindowId) {
          reloadSessionsPending = false;
          loadSessions();
        }
      }
    }

    function filteredSessions() {
      const q = document.getElementById('search').value.toLowerCase();
      return q
        ? allSessions.filter(s =>
            [s.name, s.repo, s.branch, s.path, s.agent_type, s.root_repo, s.group?.name].some(
              v => v && v.toLowerCase().includes(q)
            ))
        : allSessions;
    }

    function searchSessions() {
      viewChanged();
      if (document.getElementById('search').value) {
        for (const session of filteredSessions()) {
          collapsedRepos.delete(session.root_repo || '');
          if (session.group) collapsedGroups.delete(session.group.id);
        }
      }
      filterSessions(true);
    }

    function filterSessions(force) {
      focusedIndex = -1;
      renderSessions(filteredSessions(), force);
    }

    let lastRenderedInput = '';
    let lastFocusedSessionId = '';
    let pendingFocusReveal = '';
    const displayedRows = new Map();

    // Rebuild only for structural changes. Keep cards under the pointer stable.
    function renderKey(sessions) {
      const layout = sessions.map(s => [
        s.id, s.repo, s.root_repo, s.group, s.sidebar_position, s.group_position,
      ]);
      return JSON.stringify([
        layout, [...collapsedRepos], [...collapsedGroups], [...selectedSessions],
      ]);
    }

    function patchCards(sessions) {
      const groups = new Map();
      let cards;
      for (const s of sessions) {
        const prev = displayedRows.get(s.id);
        const statusChanged = prev.agent_state !== s.agent_state;
        const contentChanged = prev.name !== s.name || prev.path !== s.path ||
          prev.branch !== s.branch || prev.label !== s.label || prev.agent_type !== s.agent_type;
        if (!statusChanged && !contentChanged) continue;
        if (statusChanged && s.group) groups.set(s.group.id, []);
        cards ??= new Map(getAgentElements().map(el => [el.dataset.session, el]));
        const card = cards.get(s.id);
        displayedRows.set(s.id, {...s});
        if (!card) continue;
        const meta = stateMeta(s.agent_state);
        if (contentChanged) card.innerHTML = cardBody(s, meta);
        if (!statusChanged) continue;
        for (const cls of ['running', 'idle', 'awaiting-user'])
          card.classList.toggle(cls, cls === meta.cls);
        if (!contentChanged) card.querySelector('.status').innerHTML = meta.icon + ' ' + meta.label;
        const age = Date.now() - (finishedAt.get(s.id) ?? -Infinity);
        card.classList.toggle('just-done', age < FLASH_MS);
        if (age < FLASH_MS) card.style.setProperty('--flash-delay', -age + 'ms');
      }
      if (groups.size) {
        for (const s of sessions) groups.get(s.group?.id)?.push(s);
        for (const [id, rows] of groups) {
          const summary = document.querySelector(
            `.custom-group[data-group="${CSS.escape(id)}"] .group-summary`);
          if (summary) summary.textContent = groupSummary(rows);
        }
      }
    }

    function buildHtml(sessions) {
      // Group by root_repo
      const groups = new Map();
      const noRepo = [];
      for (const s of sessions) {
        const key = s.root_repo || '';
        if (!key) { noRepo.push(s); continue; }
        if (!groups.has(key)) groups.set(key, []);
        groups.get(key).push(s);
      }

      // Alphabetical group order: stable across status changes, so a cleared
      // or finished agent never shifts a card out from under the cursor.
      const sortedKeys = [...groups.keys()].sort((a, b) => a.localeCompare(b));

      let html = '';
      for (const key of sortedKeys) {
        const items = groups.get(key);
        const repoName = items[0].repo || key.split('/').pop() || key;
        html += renderGroup(repoName, key, items);
      }
      if (noRepo.length > 0) {
        html += renderGroup('(no repo)', '', noRepo);
      }
      return html;
    }

    function renderSessions(sessions, force) {
      const focusedId = allSessions.find(s => s.focused)?.id || '';
      if (focusedId !== lastFocusedSessionId) {
        lastFocusedSessionId = focusedId;
        pendingFocusReveal = focusedId;
        document.querySelectorAll('.agent').forEach(el =>
          el.classList.toggle('current', el.dataset.session === focusedId));
      }
      // A deferred change may be the final event until the next fallback poll.
      renderDeferred = !force && !!(pointerDown || labelEditorOpen || ctxMenu || dragging);
      if (!renderDeferred) {
        const reveal = sessions.find(s => s.id === pendingFocusReveal);
        if (reveal) {
          collapsedRepos.delete(reveal.root_repo || '');
          if (reveal.group) collapsedGroups.delete(reveal.group.id);
        }
        const key = renderKey(sessions);
        if (key !== lastRenderedInput) {
          const html = sessions.length ? buildHtml(sessions)
            : '<div class="no-results">No sessions found</div>';
          // Keep pulses in phase across structural changes.
          sessionsPanel.style.setProperty('--pulse-delay', `${-(Date.now() % 1600)}ms`);
          sessionsPanel.innerHTML = html;
          focusedIndex = -1;
          displayedRows.clear();
          for (const s of sessions) displayedRows.set(s.id, {...s});
          lastRenderedInput = key;
          const expand = sessions.length > 0 &&
            sessions.every(s => collapsedRepos.has(s.root_repo || ''));
          repoToggle.dataset.expand = String(expand);
          repoToggle.title = expand ? 'Expand all repositories' : 'Collapse all repositories';
          repoToggle.setAttribute('aria-label', repoToggle.title);
          repoToggle.disabled = sessions.length === 0;
        } else {
          patchCards(sessions);
        }
        if (reveal) {
          const card = document.querySelector('.agent.current');
          if (card) {
            const rect = card.getBoundingClientRect();
            if (rect.top < 0 || rect.bottom > window.innerHeight) {
              window.scrollTo({
                top: Math.max(0, window.scrollY + rect.top - window.innerHeight / 5),
              });
            }
            pendingFocusReveal = '';
          }
        }
      }

      const running = sessions.filter(s => s.agent_state === 'running').length;
      const awaiting = sessions.filter(s => s.agent_state === 'awaiting_user').length;
      document.getElementById('clear-all').disabled = awaiting === 0;
      const withAgent = sessions.filter(s => s.agent_type).length;
      const count = document.getElementById('count');
      const summary =
        sessions.length ? `${running} running / ${awaiting} done / ` +
        `${withAgent} agents / ${sessions.length} sessions` : '';
      if (count.textContent !== summary) count.textContent = summary;
    }

    function renderGroup(repoName, repoPath, items) {
      const isCollapsed = collapsedRepos.has(repoPath);
      const sessionsHtml = isCollapsed ? '' : sidebarItems(items).map(([, rows]) =>
        rows[0].group ? renderCustomGroup(rows) : renderCard(rows[0])).join('');
      const escapedPath = esc(repoPath).replace(/"/g, '&quot;');
      const titleAttr = repoPath ? ` title="${escapedPath}"` : '';
      const chevron = isCollapsed ? '&#9656;' : '&#9662;';

      return `<div class="repo-group" data-key="${escapedPath}">
        <div class="repo-header"${titleAttr}>
          <span>${esc(repoName)}</span>
          <span class="chevron">${chevron}</span>
        </div>
        ${sessionsHtml}
      </div>`;
    }

    function groupSummary(items) {
      const running = items.filter(s => s.agent_state === 'running').length;
      const done = items.filter(s => s.agent_state === 'awaiting_user').length;
      const statuses = [running && `${running} running`, done && `${done} done`];
      return statuses.filter(Boolean).join(' · ') ||
        `${items.length} ${items.length === 1 ? 'session' : 'sessions'}`;
    }

    function renderCustomGroup(items) {
      const group = items[0].group;
      const collapsed = collapsedGroups.has(group.id);
      const chevron = collapsed ? '&#9656;' : '&#9662;';
      const name = esc(group.name).replace(/"/g, '&quot;');
      return `<div class="custom-group" data-group="${group.id}"
                   style="--group-color:${group.color}">
        <div class="custom-group-header" draggable="true">
          <button type="button" class="group-toggle" aria-expanded="${!collapsed}" title="${name}">
            <span class="group-name">${name}</span>
            <span class="group-summary">${groupSummary(items)}</span>
            <span aria-hidden="true">${chevron}</span>
          </button>
        </div>
        ${collapsed ? '' : items.map(renderCard).join('')}
      </div>`;
    }

    function cardBody(s, meta) {
      const typeBadge = s.agent_type
        ? `<span class="agent-type ${s.agent_type}">${s.agent_type}</span>`
        : '';
      const attr = value => value.replace(/"/g, '&quot;');
      const branch = s.branch ? esc(s.branch) : '';
      const branchChip = branch
        ? `<span class="branch" title="${attr(branch)}">${branch}</span>`
        : '';
      const label = s.label ? esc(s.label) : '';
      const labelChip = label
        ? `<span class="label" title="${attr(label)}">${label}</span>`
        : '';
      const displayName = (s.name || '')
        .replace(/\\s+\\|.*$/, '')
        .replace(/\\s+—\\s+[~/].*$/, '')
        .replace(/\\p{L}/u, c => c.toLowerCase());
      const name = s.name && s.name !== s.path ? esc(displayName) : '';
      const nameEl = name
        ? `<div class="session-name" title="${attr(name)}">${name}</div>`
        : '';
      const mainRow = nameEl || labelChip
        ? `<div class="card-main">${nameEl}${labelChip}</div>`
        : '';
      return `<div class="agent-top">
          <span class="status">${meta.icon} ${meta.label}</span>
          ${branchChip}
          ${typeBadge}
        </div>
        ${mainRow}`;
    }

    function renderCard(s) {
      const meta = stateMeta(s.agent_state);
      const flashAge = Date.now() - (finishedAt.get(s.id) ?? -Infinity);
      const flashing = flashAge < FLASH_MS;
      const current = s.focused ? ' current' : '';
      const selected = selectedSessions.has(s.id) ? ' selected' : '';
      const flashStyle = flashing ? ` style="--flash-delay:-${flashAge}ms"` : '';
      return `<div class="agent ${meta.cls}${current}${selected}${flashing ? ' just-done' : ''}"
                   data-session="${s.id}" draggable="true"${flashStyle}>
        ${cardBody(s, meta)}
      </div>`;
    }

    function esc(str) {
      const d = document.createElement('div');
      d.textContent = str;
      return d.innerHTML;
    }

    function stateMeta(state) {
      switch (state) {
        case 'running':
          return { cls: 'running', icon: '<span class="running-dot"></span>', label: 'running' };
        case 'awaiting_user':
          return {
            cls: 'awaiting-user', label: 'done',
            icon: `<svg class="done-mark" viewBox="0 0 12 12" fill="none" stroke="currentColor"
                        stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                     <circle cx="6" cy="6" r="5.2"/>
                     <path d="M3.3 6.3l1.9 1.9 3.5-4" stroke-width="1.5"/>
                   </svg>`,
          };
        case 'idle':
          return { cls: 'idle', icon: '&#9675;', label: 'idle' };
        default:
          return { cls: 'idle', icon: '&#9675;', label: state || 'no agent' };
      }
    }

    async function clearAllDone() {
      if (!panelWindowId) return;
      try {
        await panelRequest(panelUrl('/api/clear'));
        await loadSessions(true);
      } catch(e) {
        showStatus('group-status', 'Could not clear done marks.');
      }
    }

    async function focusSession(sessionId, owner = panelWindowId) {
      if (!panelWindowId) return;
      try {
        await panelRequest('/api/focus?session=' + encodeURIComponent(sessionId) +
          '&window=' + encodeURIComponent(owner));
      } catch(e) {
        showStatus('group-status', e.status
          ? 'Focus request failed (HTTP ' + e.status + ').'
          : 'No reply from iterm-agents. Check that the monitor is running.');
        return;
      }
      // Patch the card in place — the marker arrives via the event connection and the poll
      // confirms the rest; a forced rewrite churns the node under the cursor.
      acknowledgeCard(sessionId);
    }

    // A WebView may keep running JS with a stale backing layer. Ask WebKit
    // to composite the existing DOM again without replacing cards or focus.
    let lastRepaintAt = -Infinity;
    let repaintPending = false;
    function requestRepaint() {
      if (Date.now() - lastRepaintAt < 30000) return;
      repaintPending = true;
      if (document.hidden || pointerDown || dragging || ctxMenu || labelEditorOpen) return;
      repaintPending = false;
      lastRepaintAt = Date.now();
      document.body.style.willChange = 'opacity';
      document.body.style.opacity = '0.995';
      setTimeout(() => {
        document.body.style.opacity = '';
        document.body.style.willChange = '';
      }, 100);
    }

    function panelHasLayout() {
      // Even an empty list has a placeholder. Ignore collapsed native views.
      if (document.hidden || !window.innerWidth || !window.innerHeight) return true;
      const search = document.getElementById('search');
      return !!(search?.offsetWidth && search.offsetHeight && sessionsPanel.offsetHeight);
    }

    loadSessions();
    let lastTickAt = Date.now();
    // Push carries changes. Keep the original cadence during socket outages.
    function pollSessions() {
      const now = Date.now();
      if (!document.hidden) {
        if (repaintPending || now - lastTickAt > 15000) requestRepaint();
        // A half-open socket may never fire close, even as HTTP polls succeed.
        if (eventsSource && now - eventsSource.lastProbeAt > 60000) eventsSource.onerror();
      }
      lastTickAt = now;
      if (renderDeferred && !document.hidden) renderSessions(filteredSessions());
      const connected = eventsSource?.socket.readyState === 1 && !sessionFailures;
      const interval = connected ? (document.hidden ? 30000 : 10000)
        : (document.hidden ? 5000 : 1000);
      if (Date.now() - lastSuccessfulPollAt >= interval) loadSessions();
    }
    setInterval(pollSessions, 1000);
    let frameRequestedAt = null;
    document.addEventListener('visibilitychange', () => {
      frameRequestedAt = null;
      if (eventsSource?.socket.readyState === 1) reportPanelHealth(eventsSource);
      if (document.hidden) return;
      requestRepaint();
      if (!eventsSource) connectEvents();
      loadSessions(true);
    });

    // SSE streams share WebKit's small HTTP connection pool with fetch.
    // Several sidebars can exhaust it and queue a click for seconds. WebSocket
    // events keep that pool available for session reads and pane activation.
    class PanelEvents {
      constructor(url) {
        this.url = url;
        this.lastProbeAt = Date.now();
        this.listeners = new Map();
        this.closed = false;
        this.socket = new WebSocket(url);
        this.socket.onopen = () => this.dispatch('open', {});
        this.socket.onmessage = (e) => {
          const frame = JSON.parse(e.data);
          this.dispatch(frame.event, {data: JSON.stringify(frame.data)});
        };
        const failed = () => { if (!this.closed && this.onerror) this.onerror(); };
        this.socket.onerror = failed;
        this.socket.onclose = failed;
      }
      addEventListener(name, fn) {
        if (!this.listeners.has(name)) this.listeners.set(name, []);
        this.listeners.get(name).push(fn);
      }
      dispatch(name, event) {
        if (!this.closed) (this.listeners.get(name) || []).forEach(fn => fn(event));
      }
      close() {
        this.closed = true;
        this.socket.close();
      }
    }

    function reportPanelHealth(es) {
      const layoutOk = panelHasLayout();
      if (!layoutOk) requestRepaint();
      es.socket.send(JSON.stringify({
        event: 'panel-health', visible: !document.hidden, layout_ok: layoutOk,
        frame_wait_ms: frameRequestedAt === null ? 0 :
          Math.round(performance.now() - frameRequestedAt),
        busy: !!(pointerDown || labelEditorOpen || ctxMenu || dragging ||
          document.getElementById('search')?.value),
        data_age_ms: lastSuccessfulPollAt ? Date.now() - lastSuccessfulPollAt : null,
      }));
    }

    function connectEvents() {
      clearTimeout(reconnectTimer);
      if (eventsSource) eventsSource.close();
      const scheme = window.location.protocol === 'https:' ? 'wss://' : 'ws://';
      const es = new PanelEvents(scheme + window.location.host + panelUrl('/api/ws'));
      eventsSource = es;
      es.addEventListener('open', () => {
        reconnectDelay = 3000;
        reportPanelHealth(es);
        if (viewEdited) saveView();
        if (hasSessionSnapshot && !loadingSessions && !document.hidden) loadSessions(true);
      });
      es.addEventListener('view-state', e => {
        if (viewEdited || !panelWindowId || eventsSource !== es) return;
        const view = JSON.parse(e.data);
        document.getElementById('search').value = view.search;
        collapsedRepos.clear();
        collapsedGroups.clear();
        view.repos.forEach(key => collapsedRepos.add(key));
        view.groups.forEach(id => collapsedGroups.add(id));
        pendingFocusReveal = '';
        renderSessions(filteredSessions());
      });
      es.addEventListener('resume-finished', e => {
        if (eventsSource !== es) return;
        showQueue('');
        showStatus('layout-status', JSON.parse(e.data));
      });
      es.addEventListener('focus-failed', () => {
        showStatus('group-status', 'Could not activate that session. Try again.');
      });
      // The event carries the focused session ids — toggle the marker in
      // place; a refetch would add a needless round trip to a fast path.
      es.addEventListener('focus-changed', (e) => {
        const data = JSON.parse(e.data);
        if (eventsSource !== es || !panelWindowId || data.window_id !== panelWindowId) return;
        const ids = new Set(data.focused || []);
        latestFocus = ids;
        if (allSessions.every(s => !!s.focused === ids.has(s.id))) return;
        allSessions.forEach(s => { s.focused = ids.has(s.id); });
        renderSessions(filteredSessions());
      });
      es.addEventListener('focus-search', () => {
        if (eventsSource !== es || !panelWindowId) return;
        const search = document.getElementById('search');
        search.focus();
        search.select();
        focusedIndex = -1;
        clearFocus(getAgentElements());
      });
      es.addEventListener('sessions-changed', () => {
        if (eventsSource === es && !document.hidden) loadSessions();
      });
      // WebKit can keep handling messages while frame callbacks are stalled.
      es.addEventListener('health-check', () => {
        if (eventsSource !== es) return;
        es.lastProbeAt = Date.now();
        if (!document.hidden && frameRequestedAt === null) {
          frameRequestedAt = performance.now();
          requestAnimationFrame(() => { frameRequestedAt = null; });
        }
        reportPanelHealth(es);
      });
      es.onerror = () => {
        if (eventsSource !== es) return;
        es.close();
        eventsSource = null;
        reconnectTimer = setTimeout(() => {
          if (!eventsSource) connectEvents();
        }, reconnectDelay);
        reconnectDelay = Math.min(30000, reconnectDelay * 2);
      };
    }
    connectEvents();

    // Focus search on initial load
    document.getElementById('search').focus();
  </script>
</body>
</html>"""
)
