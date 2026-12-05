"""HTML UI template for the Toolbelt WebView."""

from __future__ import annotations

AGENT_MONITOR_HTML = """<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
    font-size: 12px;
    padding: 8px;
    background: #1e1e1e;
    color: #d4d4d4;
    -webkit-user-select: none;
    user-select: none;
  }
  input { -webkit-user-select: text; user-select: text; }
  .header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    align-items: flex-start;
    gap: 6px;
    margin-bottom: 8px;
  }
  .header-actions { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 4px; }
  .layout-trigger, #layout-dialog button { color: #d4d4d4; min-height: 24px; }
  .layout-trigger { width: 27px; padding-inline: 0; }
  #layout-dialog {
    margin: auto; padding: 10px; width: calc(100% - 16px); max-width: 340px;
    max-height: calc(100% - 16px); overflow: auto; overscroll-behavior: contain;
    background: #252526; color: #d4d4d4; border: 1px solid #555; border-radius: 5px;
  }
  html:has(#layout-dialog:modal) { overflow: hidden; scrollbar-gutter: stable; }
  #layout-dialog::backdrop { background: #0008; }
  #layout-title { font-size: 13px; margin-bottom: 8px; }
  #layout-description { margin-bottom: 8px; }
  #layout-choices { margin-bottom: 8px; }
  #layout-actions { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 5px; }
  #layout-actions button:last-child:not(:only-child) { border-color: #569cd6; }
  #layout-dialog-status, #layout-status { overflow-wrap: anywhere; }
  #layout-dialog-status:empty, #layout-status:empty { display: none; }
  .layout-choice { padding: 6px 0; border-top: 1px solid #444; }
  .layout-choice label { display: flex; align-items: flex-start; gap: 6px; }
  .layout-choice input[type="checkbox"] { margin-top: 2px; accent-color: #569cd6; }
  .layout-choice strong, .layout-choice small { display: block; overflow-wrap: anywhere; }
  .layout-choice small { color: #aaa; }
  .layout-choice input[type="text"] {
    display: block; margin-top: 4px; width: 100%; padding: 4px;
    color: inherit; background: #1e1e1e; border: 1px solid #555; border-radius: 3px;
  }
  .title { font-size: 13px; font-weight: 600; color: #569cd6; }
  .refresh-btn {
    background: none; border: 1px solid #555; color: #888;
    border-radius: 3px; padding: 2px 6px; cursor: pointer; font-size: 11px;
  }
  .refresh-btn:hover { color: #d4d4d4; border-color: #888; }
  .refresh-btn:disabled { opacity: 0.4; cursor: default; }
  .refresh-btn:disabled:hover { color: #888; border-color: #555; }
  .refresh-btn svg { vertical-align: -2px; }
  #toggle-repositories:not([data-expand="true"]) .repo-expand-bar { display: none; }
  .search-box {
    width: 100%;
    padding: 5px 8px;
    margin-bottom: 8px;
    background: #2d2d2d;
    border: 1px solid #444;
    border-radius: 4px;
    color: #d4d4d4;
    font-size: 12px;
    outline: none;
  }
  .search-box:focus { border-color: #569cd6; }
  .search-box::placeholder { color: #666; }
  .focus-hint {
    display: block;
    width: 100%;
    margin-bottom: 8px;
    padding: 5px 8px;
    border: 1px solid #444;
    border-radius: 4px;
    background: transparent;
    color: #569cd6;
    font: inherit;
    font-size: 11px;
    text-align: left;
    cursor: pointer;
  }
  .focus-hint[hidden] { display: none; }
  .connection-status { color: #d7ba7d; margin-bottom: 8px; font-size: 11px; }
  .connection-status[hidden], #group-status:empty { display: none; }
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
  .repo-group { margin-bottom: 10px; cursor: pointer; }
  .repo-header {
    position: sticky;
    top: 0;
    z-index: 1;
    background: #1e1e1e;
    font-size: 11px;
    font-weight: 600;
    color: #dcdcaa;
    padding: 4px 0 6px 0;
    border-bottom: 1px solid #333;
    cursor: pointer;
    display: flex;
    align-items: center;
    gap: 5px;
  }
  .repo-header .chevron {
    color: #808080;
    font-size: 13px;
    line-height: 1;
  }
  .repo-header:hover .chevron { color: #d4d4d4; }
  .custom-group {
    margin: 5px 0 5px 2px;
    padding-left: 2px;
    border-left: 1px solid var(--group-color);
  }
  .custom-group-header {
    position: relative;
    display: flex;
    align-items: center;
    gap: 3px;
    margin-bottom: 3px;
    padding: 0 6px;
    border-radius: 6px;
    background: color-mix(in srgb, var(--group-color) 85%, #1e1e1e);
    color: #1e1e1e;
  }
  .group-toggle {
    border: 0;
    background: transparent;
    color: inherit;
    font: inherit;
    display: flex;
    flex: 1;
    align-items: center;
    gap: 4px;
    min-width: 0;
    padding: 5px 2px;
    text-align: left;
    font-size: 11px;
    font-weight: 600;
    cursor: inherit;
  }
  .group-name {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .group-summary {
    margin-left: auto;
    opacity: 0.7;
    font-size: 10px;
    font-weight: 400;
    white-space: nowrap;
  }
  .custom-group-header { cursor: pointer; -webkit-user-drag: element; }
  .drop-target { outline: 1px solid #569cd6; outline-offset: 1px; }
  .drop-before { box-shadow: 0 -2px #569cd6; }
  .drop-after { box-shadow: 0 2px #569cd6; }
  .agent {
    position: relative;
    min-height: 39px;
    padding: 5px 8px;
    margin: 3px 0;
    border-radius: 4px;
    background: #2d2d2d;
    border-left: 3px solid #808080;
    cursor: pointer;
    -webkit-user-drag: element;
    transition: background 0.15s;
    outline: none;
  }
  .agent:hover, .agent.focused { background: #383838; }
  .agent.focused { outline: 1px solid #569cd6; }
  /* The session shown in a window's current tab gets a bar just left of the
     card, so it stays visible under the state's border color. */
  .agent.current::before {
    content: '';
    position: absolute;
    left: -6px;
    top: 4px;
    bottom: 4px;
    width: 3px;
    border-radius: 50% / 3px;
    background: #8b5cf6;
  }
  .agent.running { border-left-color: #d7ba7d; background: linear-gradient(to bottom, #3a321a, #2d2d2d); }
  .agent.running:hover, .agent.running.focused { background: linear-gradient(to bottom, #473d1f, #383838); }
  /* A highlight sweeps down the running card's left bar. */
  .agent.running::after {
    content: '';
    position: absolute;
    left: -3px;
    top: 0;
    bottom: 0;
    width: 3px;
    border-radius: 4px 0 0 4px;
    background: linear-gradient(to bottom, #b8860b 0%, #ffe680 25%, #b8860b 50%, #ffe680 75%, #b8860b 100%) 0 0 / 100% 200%;
    animation: bar-shine 1.6s linear infinite;
    animation-delay: var(--shine-delay, 0s);
    pointer-events: none;
  }
  /* Two peaks per 200% tile: one highlight is always on the bar, wrapping top to bottom. */
  @keyframes bar-shine { from { background-position: 0 100%; } to { background-position: 0 0; } }
  .agent.awaiting-user { border-left-color: #4ec9b0; background: linear-gradient(to bottom, #1f3a33, #2d2d2d); }
  .agent.awaiting-user:hover, .agent.awaiting-user.focused { background: linear-gradient(to bottom, #25463d, #383838); }
  .agent.idle { border-left-color: #555; }
  .agent.selected, .agent.selected:hover { background: #094771; }
  .agent-top {
    display: flex;
    align-items: center;
    justify-content: space-between;
  }
  .status { font-weight: bold; font-size: 11px; }
  .running .status {
    color: #d7ba7d;
    background: linear-gradient(to right, #c8a24a 0%, #fff0a8 25%, #c8a24a 50%, #fff0a8 75%, #c8a24a 100%) 0 0 / 200% 100%;
    -webkit-background-clip: text;
    background-clip: text;
    -webkit-text-fill-color: transparent;
    animation: text-shine 1.6s linear infinite;
    animation-delay: var(--shine-delay, 0s);
  }
  @keyframes text-shine { from { background-position: 100% 0; } to { background-position: 0 0; } }
  .awaiting-user .status { color: #6fd3bf; }
  .done-mark { width: 12px; height: 12px; vertical-align: middle; }
  /* One-time flash when a session finishes. */
  .agent.just-done { animation: done-glow 0.6s ease-out var(--flash-delay, 0s); }
  .just-done .status { animation: done-text 0.6s ease-out var(--flash-delay, 0s); }
  @keyframes done-glow { from { box-shadow: 0 0 10px 1px #4ec9b0; } to { box-shadow: 0 0 0 0 transparent; } }
  @keyframes done-text { from { color: #d2fff6; } to { color: #6fd3bf; } }
  @media (prefers-reduced-motion: reduce) {
    .agent.running::after, .running .status, .agent.just-done, .just-done .status { animation: none; }
  }
  .idle .status { color: #808080; }
  .agent-type {
    font-size: 10px;
    padding: 1px 5px;
    border-radius: 3px;
    background: #3c3c3c;
    color: #aaa;
  }
  .agent-type.agy { background: linear-gradient(to right, #234f85, #8d3043); color: #fff3f4; }
  .agent-type.claude { background: #452c22; color: #e08a63; }
  .agent-type.codex { background: #1a3a5c; color: #61afef; }
  .agent-type.cursor { background: #2a2a4a; color: #b4b4f0; }
  .agent-type.devin { background: #3a2a4a; color: #d4a4e8; }
  .agent-type.kimi { background: #12233d; color: #5b87c9; }
  .agent-type.qodercn { background: #14351e; color: #4ade80; }
  .label {
    font-size: 10px;
    padding: 1px 5px;
    border-radius: 3px;
    background: #3a3a28;
    color: #dcdcaa;
    max-width: 90px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .label-editor {
    position: absolute;
    top: 3px;
    left: 6px;
    right: 6px;
    z-index: 10;
  }
  .label-editor input {
    width: 100%;
    background: #252526;
    border: 1px solid #569cd6;
    border-radius: 4px;
    color: #d4d4d4;
    font-size: 11px;
    padding: 4px 6px;
    outline: none;
    box-shadow: 0 2px 8px rgba(0,0,0,0.5);
  }
  .ctx-menu {
    position: fixed;
    z-index: 20;
    min-width: 110px;
    padding: 3px 0;
    background: #252526;
    border: 1px solid #454545;
    border-radius: 4px;
    box-shadow: 0 4px 12px rgba(0,0,0,0.5);
    outline: none;
    max-width: calc(100vw - 8px);
    max-height: calc(100vh - 8px);
    overflow: auto;
  }
  .ctx-item {
    display: block;
    width: 100%;
    border: none;
    background: transparent;
    text-align: left;
    padding: 4px 12px;
    font-size: 11px;
    color: #d4d4d4;
    cursor: pointer;
    overflow-wrap: anywhere;
  }
  .ctx-item:hover, .ctx-item:focus-visible { background: #094771; }
  .ctx-item[data-icon]::before, .ctx-menu:has([data-icon]) .ctx-item:not([data-icon])::before {
    content: attr(data-icon);
    display: inline-block;
    width: 16px;
    color: #9da5b4;
  }
  .ctx-item:hover::before, .ctx-item:focus-visible::before { color: #fff; }
  .ctx-message {
    max-width: 215px;
    padding: 6px 12px;
    font-size: 11px;
    overflow-wrap: anywhere;
  }
  .session-name { color: #d4d4d4; font-size: 11px; margin-top: 2px; }
  .branch-row {
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-top: 2px;
  }
  .branch {
    color: #ce9178;
    font-size: 11px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .count {
    font-size: 11px;
    color: #808080;
    margin-top: 8px;
    padding-top: 8px;
    border-top: 1px solid #333;
  }
  .no-results {
    color: #666;
    font-style: italic;
    padding: 16px 0;
    text-align: center;
  }
</style>
</head>
<body>
  <div class="header">
    <span class="title">Agents</span>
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
      <button class="refresh-btn" id="clear-all" title="Mark all done as read"
              onclick="clearAllDone()">&#10003;</button>
      <button class="refresh-btn" id="toggle-repositories" title="Collapse all repositories"
              aria-label="Collapse all repositories" onclick="toggleCollapseAll()" disabled>
        <svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor"
             stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <path d="M2 3.7A1.2 1.2 0 0 1 3.2 2.5h3.1l1.4 2h5.1A1.2 1.2 0 0 1 14 5.7v6.6a1.2 1.2 0 0 1-1.2 1.2H3.2A1.2 1.2 0 0 1 2 12.3Z"/>
          <path d="M6 9h4"/>
          <path class="repo-expand-bar" d="M8 7v4"/>
        </svg>
      </button>
      <button class="refresh-btn" onclick="loadSessions()">&#8635;</button>
      <button class="refresh-btn layout-trigger" title="Save Layout" aria-label="Save Layout"
              onclick="openSaveLayout()">
        <svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor"
             stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <path d="M3.5 2.5h7l2 2v9h-9zM5.5 2.5v3h4v-3M5.5 13.5v-5h5v5"/>
        </svg>
      </button>
      <button class="refresh-btn layout-trigger" title="Resume" aria-label="Resume"
              onclick="openResumeLayout()">
        <svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor"
             stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <circle cx="8" cy="8" r="5.75"/>
          <path d="M7 5.5 10.5 8 7 10.5z"/>
        </svg>
      </button>
    </span>
  </div>
  <input type="text" class="search-box" id="search"
         placeholder="Search sessions and groups…"
         oninput="searchSessions()">
  <button class="focus-hint" id="focus-hint" onclick="bindPanelWindow()"
          aria-live="polite">Click here to enable the blue focus marker</button>
  <div id="owner-probe" aria-hidden="true"><div style="height: 100px"></div></div>
  <div class="connection-status" id="connection-status" role="status" hidden></div>
  <div class="connection-status" id="group-status" role="status"></div>
  <div class="connection-status" id="layout-status" role="status"></div>
  <dialog id="layout-dialog" aria-labelledby="layout-title" aria-describedby="layout-description">
    <h2 id="layout-title" tabindex="-1" autofocus></h2>
    <p id="layout-description"></p>
    <div id="layout-choices"></div>
    <p class="connection-status" id="layout-dialog-status" role="status"></p>
    <div id="layout-actions"></div>
  </dialog>
  <div id="sessions"><div class="no-results">Loading sessions…</div></div>
  <div class="count" id="count"></div>

  <script>
    let allSessions = [];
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
              error.response = response;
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

    const layoutDialog = document.getElementById('layout-dialog');
    let layoutBusy = false;
    let layoutDialogGeneration = 0;

    function layoutStatus(message, inDialog = true) {
      document.getElementById(inDialog ? 'layout-dialog-status' : 'layout-status')
        .textContent = message;
    }

    async function layoutRequest(action, fields = {}) {
      const {data} = await panelRequest('/api/layout', true, {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({action, window: panelWindowId, ...fields}),
      }, 120000);
      return data;
    }

    function layoutActions(actions) {
      const footer = document.getElementById('layout-actions');
      footer.replaceChildren();
      for (const [label, callback] of [['Cancel', () => layoutDialog.close()], ...actions]) {
        const button = document.createElement('button');
        button.className = 'refresh-btn';
        button.textContent = label;
        button.addEventListener('click', callback);
        footer.append(button);
      }
    }

    function showLayoutDialog(title, description) {
      document.getElementById('layout-title').textContent = title;
      document.getElementById('layout-description').textContent = description;
      document.getElementById('layout-choices').replaceChildren();
      layoutActions([]);
      layoutStatus('');
      layoutDialogGeneration++;
      if (!layoutDialog.open) layoutDialog.showModal();
    }

    async function runLayoutAction(action, fields, onSuccess) {
      if (layoutBusy) return;
      const generation = layoutDialogGeneration;
      const controls = [...layoutDialog.querySelectorAll('button, input')];
      layoutBusy = true;
      controls.forEach(control => { control.disabled = true; });
      layoutStatus('Working…');
      try {
        const data = await layoutRequest(action, fields);
        if (layoutDialog.open && generation === layoutDialogGeneration) {
          layoutStatus('');
          onSuccess(data);
        }
      } catch (error) {
        if (layoutDialog.open && generation === layoutDialogGeneration) {
          layoutStatus(error.response ? await error.response.text() : error.message);
        }
      } finally {
        controls.forEach(control => { control.disabled = false; });
        layoutBusy = false;
      }
    }

    function layoutChoice(pane, hintField) {
      const row = document.createElement('div');
      row.className = 'layout-choice';
      const label = document.createElement('label');
      const check = document.createElement('input');
      check.type = 'checkbox';
      const text = document.createElement('span');
      const title = document.createElement('strong');
      title.textContent = pane.conversation
        ? pane.conversation.agent + ' · ' + pane.conversation.reference : pane.title;
      const detail = document.createElement('small');
      detail.textContent = pane.path || 'Folder unavailable';
      text.append(title, detail);
      label.append(check, text);
      row.append(label);
      if (hintField) {
        const input = document.createElement('input');
        input.type = 'text';
        input.value = pane.hint;
        input.placeholder = 'Paste resume command';
        input.setAttribute('aria-label', 'Resume command for ' + pane.title);
        input.spellcheck = false;
        row.append(input);
        hintField.input = input;
      }
      document.getElementById('layout-choices').append(row);
      return check;
    }

    function finishLayout(message) {
      layoutStatus(message, false);
      layoutDialog.close();
    }

    async function openSaveLayout() {
      if (layoutBusy) return;
      if (!(await bindPanelWindow())) {
        layoutStatus('Connect the Agents panel to this window and try again.', false);
        return;
      }
      showLayoutDialog('Save Layout', 'Save any coding-agent conversations with this layout?');
      const save = hints => runLayoutAction('save', {hints}, data => {
        finishLayout(data.groups
          ? 'Layout saved with ' + data.groups + ' custom ' + (data.groups === 1 ? 'group.' : 'groups.')
          : 'Layout saved.');
      });
      layoutActions([
        ['Save layout only', () => save({})],
        ['Choose conversations', () => runLayoutAction('inspect', {}, data => {
          document.getElementById('layout-description').textContent =
            'Choose conversations to save, or paste a resume command for a pane.';
          const fields = data.panes.map(pane => {
            const field = {id: pane.id};
            field.check = layoutChoice(pane, field);
            return field;
          });
          layoutActions([['Save Layout', () => {
            const checked = fields.filter(field => field.check.checked);
            save(Object.fromEntries(checked.map(field => [field.id, field.input.value])));
          }]]);
        })],
      ]);
    }

    function openResumeLayout() {
      if (layoutBusy) return;
      showLayoutDialog('Resume', '');
      runLayoutAction('load', {}, ({layout}) => {
        const description = document.getElementById('layout-description');
        if (!layout) {
          description.textContent = 'Save a layout to resume it here.';
          return;
        }
        const panes = layout.panes + (layout.panes === 1 ? ' saved pane' : ' saved panes');
        const groups = layout.groups + (layout.groups === 1 ? ' custom group' : ' custom groups');
        description.textContent = layout.groups ? panes + ' · ' + groups : panes;
        const choices = layout.conversations.map(pane => (
          {id: pane.id, check: layoutChoice(pane)}
        ));
        const restore = (action, selected) => runLayoutAction(action,
          {layout: layout.id, selected}, data => {
            const message = action === 'resume' ? 'Conversation opened.' : 'Layout restored.';
            finishLayout(data.warnings.length ? message + ' ' + data.warnings.join(' ') : message);
          });
        const selected = () => choices.filter(pane => pane.check.checked).map(pane => pane.id);
        const actions = [['Restore layout only', () => restore('restore', [])]];
        if (choices.length) {
          actions.push(['Resume in new tab', async () => {
            if (selected().length !== 1) {
              layoutStatus('Select one conversation to open in a new tab.');
              return;
            }
            if (await bindPanelWindow()) restore('resume', selected());
            else layoutStatus('Connect the Agents panel to this window and try again.');
          }]);
          actions.push(['Restore with selected conversations', () => {
            const ids = selected();
            if (ids.length) restore('restore', ids);
            else layoutStatus('Select the conversations you want to resume.');
          }]);
        }
        layoutActions(actions);
      });
    }

    layoutDialog.addEventListener('cancel', event => {
      if (layoutBusy) event.preventDefault();
    });

    function connectionStatus(message) {
      const status = document.getElementById('connection-status');
      if (status.textContent !== message) status.textContent = message;
      if (status.hidden !== !message) status.hidden = !message;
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
      if (!stillOwner) hint.textContent = 'Connecting focus marker…';
      const epoch = panelFocusEpoch;
      bindingWindow = (async () => {
        try {
          const {data} = await panelRequest('/api/panel-window', true);
          // WKWebView's hasFocus() can stay false after a real click. A blur
          // during the handshake, rather than that flag, invalidates ownership.
          if (!data.window_id || epoch !== panelFocusEpoch ||
              (stillOwner && !stillOwner())) return false;
          if (data.window_id === panelWindowId) return true;
          panelWindowId = data.window_id;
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
          hint.textContent = 'Focus connection failed. Click here to retry.';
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
    function checkOwnerWindow() {
      if (document.hidden || !ownerProbeSupported || bindingWindow) return;
      // First binding stays fast; afterwards this only repairs ownership.
      // Pane markers arrive over the event connection and never wait on the scrollbar probe.
      const now = Date.now();
      if (now - lastOwnerProbeAt < (panelWindowId ? 1000 : 250)) return;
      lastOwnerProbeAt = now;
      const isKey = ownerProbeSupported && ownerWindowIsKey();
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
      setTimeout(() => { if (pointerSeq === seq) pointerDown = false; }, 1000);
      const card = e.target.closest && e.target.closest('.agent');
      cardPress = card && !ctxMenu && !labelEditorOpen && e.button === 0 &&
        !isSelectClick(e) && !e.target.closest('.label-editor') &&
        (!e.pointerType || e.pointerType === 'mouse')
        ? {session: card.dataset.session, x: e.clientX, y: e.clientY, activated: false}
        : null;
    }, true);
    function matchesCardPress(e, card) {
      return cardPress && card?.dataset.session === cardPress.session &&
        Math.abs(e.clientX - cardPress.x) < 5 && Math.abs(e.clientY - cardPress.y) < 5;
    }
    document.addEventListener('pointerup', (e) => {
      const seq = pointerSeq;
      setTimeout(() => { if (pointerSeq === seq) pointerDown = false; }, 300);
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
    let closingGroup = false;
    let dragging = null;
    let dropTarget = null;
    let dropStyle = '';
    const groupColors = [
      ['Blue', '#79b8f3'], ['Green', '#71c9a2'], ['Purple', '#c1a0ec'],
      ['Orange', '#f1ad79'], ['Pink', '#eaa1c5'], ['Yellow', '#e2c477'],
    ];
    const sessionsPanel = document.getElementById('sessions');
    const repoToggle = document.getElementById('toggle-repositories');

    sessionsPanel.addEventListener('click', (e) => {
      const groupToggle = e.target.closest('.group-toggle');
      if (groupToggle) {
        const id = groupToggle.closest('.custom-group').dataset.group;
        if (!collapsedGroups.delete(id)) collapsedGroups.add(id);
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
      };
      pointerDown = false;
      e.dataTransfer.effectAllowed = 'move';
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
      e.dataTransfer.dropEffect = 'move';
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

    function pickGroup(sessions, x, y) {
      const ids = sessions.map(s => s.id);
      const groups = itemsInRepo(sessions[0].root_repo || '')
        .map(([, rows]) => rows[0].group).filter(Boolean);
      const items = [['New group…', () => openTextEditor(
        sessionCard(ids[0]), '', 'Group name', name => {
          if (name) editGroup({action: 'create', sessions: ids, name,
            color: groupColors[groups.length % groupColors.length][1]});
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
          [name, () => editGroup({action: 'recolor', group: id, color})]), x, y)],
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
      [/^Ungroup/, '⊘'], [/^Mark as read/, '✓'], [/^Move up/, '↑'], [/^Move down/, '↓'],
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
      for (const [label, action] of items) {
        const item = document.createElement('button');
        item.type = 'button';
        item.className = 'ctx-item';
        item.textContent = label;
        const icon = menuIcons.find(([re]) => re.test(label))?.[1];
        if (icon) item.dataset.icon = icon;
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

    async function editGroup(change) {
      const status = document.getElementById('group-status');
      const closing = change.action === 'close';
      if (closing) {
        if (closingGroup) return;
        closingGroup = true;
        status.textContent = 'Waiting for iTerm2 to close sessions…';
      } else if (!closingGroup) {
        status.textContent = '';
      }
      try {
        const result = await panelRequest('/api/groups', closing, {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify(change),
        }, closing ? 120000 : 8000);
        if (closing) {
          const {closed, total} = result.data;
          status.textContent = closed === total ? '' : `Closed ${closed} of ${total} sessions.`;
        }
      } catch (error) {
        if (closing) {
          status.textContent = error.status === 409
            ? `${change.group ? 'Group' : 'Selection'} changed or is closing. Check its sessions and try again.`
            : 'Could not confirm the close result. Check which sessions are still open.';
        } else {
          status.textContent = change.action === 'reorder'
            ? 'Could not reorder items. Try again.' : 'Could not update group. Try again.';
        }
      } finally {
        if (closing) closingGroup = false;
      }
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
        await panelRequest('/api/clear?session=' + encodeURIComponent(sessionId));
      } catch(e) {}
      acknowledgeCard(sessionId);
    }

    // Mirror renderCard's done→idle output exactly — keeps markRendered()
    // truthful without a DOM swap.
    function markCardIdle(card) {
      card.classList.remove('awaiting-user');
      card.classList.add('idle');
      const status = card.querySelector('.status');
      if (status) status.innerHTML = '&#9675; idle';
    }

    function acknowledgeCard(sessionId) {
      const s = allSessions.find(x => x.id === sessionId);
      if (!s || s.agent_state !== 'awaiting_user') return;
      const currentLayout = renderKey(filteredSessions()) === lastRenderedInput;
      s.agent_state = 'idle';
      s.awaiting_user = false;
      const card = document.querySelector(`.agent[data-session="${sessionId}"]`);
      if (card) markCardIdle(card);
      if (s.group) {
        const summary = document.querySelector(
          `.custom-group[data-group="${s.group.id}"] .group-summary`);
        if (summary) summary.textContent = groupSummary(
          filteredSessions().filter(row => row.group?.id === s.group.id));
      }
      if (currentLayout) markRendered();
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
        await panelRequest('/api/label?session=' + encodeURIComponent(sessionId) +
                    '&label=' + encodeURIComponent(label));
      } catch(e) {}
      await loadSessions(true);
    }

    function toggleGroup(key) {
      if (collapsedRepos.has(key)) collapsedRepos.delete(key);
      else collapsedRepos.add(key);
      filterSessions(true);
    }

    function collapseAllGroups() {
      for (const session of allSessions) {
        if (session.group) collapsedGroups.add(session.group.id);
      }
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
      filterSessions(true);
    }

    let loadingSessions = false;
    let reloadSessionsPending = false;
    let hasSessionSnapshot = false;
    let sessionFailures = 0;
    let nextSessionRetryAt = 0;
    let lastSuccessfulPollAt = 0;

    async function loadSessions(force) {
      if (!force && Date.now() < nextSessionRetryAt) return;
      if (loadingSessions) {
        reloadSessionsPending = true;
        return;
      }
      loadingSessions = true;
      const requestedWindowId = panelWindowId;
      try {
        const url = panelUrl('/api/sessions');
        const {response: res, data: sessions} = await panelRequest(
          url + (url.includes('?') ? '&' : '?') + 'cached=1', true);
        if (!Array.isArray(sessions)) throw new Error('Invalid session snapshot');
        // An unbound request may finish after the first-click handshake.
        if (requestedWindowId !== panelWindowId) return;
        // Old rows can predate this window. Only the native window snapshot
        // can invalidate its binding; never guess from a missing cached row.
        if (panelWindowId && res.headers?.get('X-Agents-Window') === 'missing') {
          panelWindowId = '';
          window.name = '';
          const hint = document.getElementById('focus-hint');
          hint.hidden = false;
          hint.textContent = 'Click here to enable the blue focus marker';
          connectEvents();
        }
        for (const s of sessions) {
          if (lastStates.get(s.id) === 'running' && s.agent_state === 'awaiting_user')
            finishedAt.set(s.id, Date.now());
          lastStates.set(s.id, s.agent_state);
        }
        allSessions = sessions;
        for (const id of selectedSessions) {
          if (!sessions.some(row => row.id === id)) selectedSessions.delete(id);
        }
        filterSessions(force);
        hasSessionSnapshot = true;
        sessionFailures = 0;
        nextSessionRetryAt = 0;
        lastSuccessfulPollAt = Date.now();
        connectionStatus(res.headers?.get('X-Agents-Stale') === '1'
          ? 'Updates paused. Showing the last available statuses.' : '');
      } catch(e) {
        sessionFailures++;
        nextSessionRetryAt = Date.now() + Math.min(15000, 1000 * 2 ** (sessionFailures - 1));
        connectionStatus('Updates paused. Reconnecting…');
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

    // The last HTML written. Identical renders skip the innerHTML swap —
    // replacing the node under the cursor leaves WebKit showing a stale
    // arrow until the next mouse event.
    let lastRenderedHtml = '';
    let lastRenderedInput = '';
    let lastFocusedSessionId = '';
    let pendingFocusReveal = '';

    function renderKey(sessions) {
      return JSON.stringify([sessions, [...collapsedRepos].sort(), [...collapsedGroups].sort(),
        [...selectedSessions].sort()]);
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

    // After an optimistic DOM patch the DOM already matches a fresh render;
    // claim it so the next identical render skips the swap (see above).
    function markRendered() {
      const sessions = filteredSessions();
      lastRenderedHtml = buildHtml(sessions);
      lastRenderedInput = renderKey(sessions);
    }

    function renderSessions(sessions, force) {
      const focusedId = allSessions.find(s => s.focused)?.id || '';
      if (focusedId !== lastFocusedSessionId) {
        lastFocusedSessionId = focusedId;
        pendingFocusReveal = focusedId;
      }
      // pointerDown suppresses stray interval writes mid-click; renders a
      // click handler asked for are safe — the click already dispatched.
      // An open context menu or label editor is also left untouched.
      if (force || (!pointerDown && !labelEditorOpen && !ctxMenu && !dragging)) {
        const reveal = sessions.find(s => s.id === pendingFocusReveal);
        if (reveal) {
          collapsedRepos.delete(reveal.root_repo || '');
          if (reveal.group) collapsedGroups.delete(reveal.group.id);
        }
        const key = renderKey(sessions);
        if (key !== lastRenderedInput) {
          const html = sessions.length ? buildHtml(sessions)
            : '<div class="no-results">No sessions found</div>';
          if (html !== lastRenderedHtml) {
            // A swap recreates the cards and restarts their animations; a
            // wall-clock delay keeps the shine in phase instead of jumping.
            sessionsPanel.style.setProperty('--shine-delay', `${-(Date.now() % 1600)}ms`);
            sessionsPanel.innerHTML = html;
            lastRenderedHtml = html;
          }
          lastRenderedInput = key;
          const expand = sessions.length > 0 && sessions.every(s => collapsedRepos.has(s.root_repo || ''));
          repoToggle.dataset.expand = String(expand);
          repoToggle.title = expand ? 'Expand all repositories' : 'Collapse all repositories';
          repoToggle.setAttribute('aria-label', repoToggle.title);
          repoToggle.disabled = sessions.length === 0;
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
      document.getElementById('count').textContent =
        sessions.length ? `${running} running / ${awaiting} done / ` +
        `${withAgent} agents / ${sessions.length} sessions` : '';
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

    function renderCard(s) {
      const meta = stateMeta(s.agent_state);
      const typeBadge = s.agent_type
        ? `<span class="agent-type ${s.agent_type}">${s.agent_type}</span>`
        : '';
      const labelTitle = s.label ? esc(s.label).replace(/"/g, '&quot;') : '';
      const labelChip = s.label
        ? `<span class="label" title="${labelTitle}">${esc(s.label)}</span>`
        : '';
      const displayName = (s.name || '')
        .replace(/\\s+\\|.*$/, '')
        .replace(/\\s+—\\s+[~/].*$/, '')
        .replace(/\\p{L}/u, c => c.toLowerCase());
      const nameLine = s.name && s.name !== s.path
        ? `<div class="session-name">${esc(displayName)}</div>`
        : '';
      const branchLine = s.branch || labelChip
        ? `<div class="branch-row">
             <span class="branch">${s.branch ? esc(s.branch) : ''}</span>
             ${labelChip}
           </div>`
        : '';
      const flashAge = Date.now() - (finishedAt.get(s.id) ?? -Infinity);
      const flashing = flashAge < FLASH_MS;
      return `<div class="agent ${meta.cls}${s.focused ? ' current' : ''}${selectedSessions.has(s.id) ? ' selected' : ''}${flashing ? ' just-done' : ''}"
                   data-session="${s.id}" draggable="true"${flashing ? ` style="--flash-delay:-${flashAge}ms"` : ''}>
        <div class="agent-top">
          <span class="status">${meta.icon} ${meta.label}</span>
          ${typeBadge}
        </div>
        ${nameLine}
        ${branchLine}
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
          return { cls: 'running', icon: '&#9679;', label: 'running' };
        case 'awaiting_user':
          return { cls: 'awaiting-user', icon: '<svg class="done-mark" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round"><circle cx="6" cy="6" r="5.2" stroke-width="1"/><path d="M3.3 6.3l1.9 1.9 3.5-4" stroke-width="1.5"/></svg>', label: 'done' };
        case 'idle':
          return { cls: 'idle', icon: '&#9675;', label: 'idle' };
        default:
          return { cls: 'idle', icon: '&#9675;', label: state || 'no agent' };
      }
    }

    async function clearAllDone() {
      try {
        await panelRequest('/api/clear');
        await loadSessions(true);
      } catch(e) {}
    }

    async function focusSession(sessionId) {
      // Bind the source panel before a card click can activate another window.
      if (!panelWindowId) await bindPanelWindow();
      try {
        await panelRequest('/api/focus?session=' + encodeURIComponent(sessionId));
      } catch(e) {}
      // Patch the card in place — the marker arrives via the event connection and the poll
      // confirms the rest; a forced rewrite churns the node under the cursor.
      acknowledgeCard(sessionId);
    }

    loadSessions();
    // Polls drive the server's scans. A hidden panel (minimized, covered, on
    // another Space) keeps slow polls so turns still get their done marks.
    let lastPollAt = Date.now();
    function pollSessions() {
      if (document.hidden && Date.now() - lastPollAt < 5000) return;
      lastPollAt = Date.now();
      loadSessions();
    }
    setInterval(pollSessions, 1000);
    document.addEventListener('visibilitychange', () => {
      if (!document.hidden) pollSessions();
    });

    // SSE streams share WebKit's small HTTP connection pool with fetch.
    // Several sidebars can exhaust it and queue a click for seconds. WebSocket
    // events keep that pool available for session reads and pane activation.
    class PanelEvents {
      constructor(url) {
        this.url = url;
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

    function connectEvents() {
      if (eventsSource) eventsSource.close();
      const scheme = window.location.protocol === 'https:' ? 'wss://' : 'ws://';
      const es = new PanelEvents(scheme + window.location.host + panelUrl('/api/ws'));
      eventsSource = es;
      // The event carries the focused session ids — toggle the marker in
      // place; a refetch would add a needless round trip to a fast path.
      es.addEventListener('focus-changed', (e) => {
        const data = JSON.parse(e.data);
        if (eventsSource !== es || !panelWindowId || data.window_id !== panelWindowId) return;
        const ids = new Set(data.focused || []);
        if (allSessions.every(s => !!s.focused === ids.has(s.id))) return;
        const currentLayout = renderKey(filteredSessions()) === lastRenderedInput;
        allSessions.forEach(s => { s.focused = ids.has(s.id); });
        document.querySelectorAll('.agent').forEach(el =>
          el.classList.toggle('current', ids.has(el.dataset.session)));
        if (currentLayout) markRendered();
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
        if (eventsSource === es) loadSessions();
      });
      // Application acknowledgements establish JS responsiveness, not GPU
      // health. Hidden/suspended pages are never assumed to be broken.
      es.addEventListener('health-check', () => {
        if (eventsSource !== es) return;
        es.socket.send(JSON.stringify({
          event: 'panel-health', visible: !document.hidden,
          busy: !!(pointerDown || labelEditorOpen || ctxMenu || dragging ||
            document.getElementById('search').value),
          data_age_ms: lastSuccessfulPollAt ? Date.now() - lastSuccessfulPollAt : null,
        }));
      });
      es.onerror = () => {
        if (eventsSource !== es) return;
        es.close();
        eventsSource = null;
        setTimeout(() => { if (!eventsSource) connectEvents(); }, 3000);
      };
    }
    connectEvents();

    // Focus search on initial load
    document.getElementById('search').focus();
  </script>
</body>
</html>"""
