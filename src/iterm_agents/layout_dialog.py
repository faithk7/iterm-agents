"""Present the layout picker in a macOS panel over the owning iTerm2 window."""

from __future__ import annotations

import asyncio
import json
from contextlib import suppress

from iterm2.util import Frame

from iterm_agents.ui import PANEL_CSS

# JavaScript for Automation hosts AppKit and WebKit using macOS's own frameworks.
_NATIVE_PANEL = r"""
ObjC.import('Cocoa');
ObjC.import('WebKit');
ObjC.bindFunction('exit', ['void', ['int']]);
ObjC.bindFunction('getppid', ['int', []]);

let panel, anchor, monitorPid, startupDeadline;
let presented = false;
let panelHeight;

function finish(message, status = 0) {
  const data = $(JSON.stringify(message)).dataUsingEncoding($.NSUTF8StringEncoding);
  $.NSFileHandle.fileHandleWithStandardOutput.writeData(data);
  $.exit(status);
}

function resize(contentHeight) {
  const height = Math.max(120, Math.min(contentHeight, anchor.maxHeight));
  if (height === panelHeight) return;
  panelHeight = height;
  const size = panel.frameRectForContentRect($.NSMakeRect(0, 0, anchor.width, height)).size;
  panel.setFrameDisplay($.NSMakeRect(
    anchor.x - size.width / 2, anchor.y - size.height / 2, size.width, size.height
  ), true);
}

function present() {
  if (presented) return;
  presented = true;
  panel.makeKeyAndOrderFront(null);
  $.NSApplication.sharedApplication.activateIgnoringOtherApps(true);
  panel.alphaValue = 1;
}

ObjC.registerSubclass({
  name: 'AgentsLayoutPanelDelegate',
  methods: {
    'userContentController:didReceiveScriptMessage:': {
      types: ['void', ['id', 'id']],
      implementation: function(controller, message) {
        const body = ObjC.unwrap(message.body);
        const name = ObjC.unwrap(message.name);
        if (name === 'dismissLayout') {
          finish(typeof body === 'string' ? body : '');
        } else if (name === 'presentLayout') {
          present();
        } else if (name === 'busyLayout') {
          panel.standardWindowButton($.NSWindowCloseButton).enabled = !body;
        } else if (Number.isFinite(body)) {
          resize(body);
        }
      },
    },
    'windowWillClose:': {
      types: ['void', ['id']],
      implementation: function() { finish(''); },
    },
    'checkMonitor:': {
      types: ['void', ['id']],
      implementation: function() {
        if ($.getppid() !== monitorPid) finish('');
        if (!presented && Date.now() >= startupDeadline) finish('', 1);
      },
    },
  },
});

function run(args) {
  anchor = JSON.parse(args[1]);
  monitorPid = $.getppid();
  startupDeadline = Date.now() + 12000;
  const app = $.NSApplication.sharedApplication;
  app.setActivationPolicy($.NSApplicationActivationPolicyAccessory);
  const style = $.NSWindowStyleMaskTitled | $.NSWindowStyleMaskClosable;
  panel = $.NSPanel.alloc.initWithContentRectStyleMaskBackingDefer(
    $.NSMakeRect(0, 0, anchor.width, 180), style, $.NSBackingStoreBuffered, false
  );
  panel.title = 'Agents';
  panel.alphaValue = 0;
  panel.releasedWhenClosed = false;
  panel.floatingPanel = false;
  panel.hidesOnDeactivate = false;
  panel.collectionBehavior = $.NSWindowCollectionBehaviorMoveToActiveSpace |
    $.NSWindowCollectionBehaviorFullScreenAuxiliary;
  const delegate = $.AgentsLayoutPanelDelegate.alloc.init;
  panel.delegate = delegate;
  const config = $.WKWebViewConfiguration.alloc.init;
  config.websiteDataStore = $.WKWebsiteDataStore.nonPersistentDataStore;
  config.userContentController.addScriptMessageHandlerName(delegate, 'dismissLayout');
  config.userContentController.addScriptMessageHandlerName(delegate, 'presentLayout');
  config.userContentController.addScriptMessageHandlerName(delegate, 'resizeLayout');
  config.userContentController.addScriptMessageHandlerName(delegate, 'busyLayout');
  const view = $.WKWebView.alloc.initWithFrameConfiguration(
    $.NSMakeRect(0, 0, anchor.width, 180), config
  );
  panel.contentView = view;
  resize(180);
  $.NSTimer.scheduledTimerWithTimeIntervalTargetSelectorUserInfoRepeats(
    1, delegate, 'checkMonitor:', null, true
  );
  view.loadRequest($.NSURLRequest.requestWithURL($.NSURL.URLWithString(args[0])));
  // Let WebKit lay out and paint before the window becomes visible or takes focus.
  panel.orderFront(null);
  app.run;
}
"""


async def show_layout_dialog(url: str, frame: Frame) -> str:
    """Center the popup in screen coordinates and return its completion message."""
    anchor = {
        "x": frame.origin.x + frame.size.width / 2,
        "y": frame.origin.y + frame.size.height / 2,
        "width": min(540, max(280, frame.size.width - 32)),
        "maxHeight": min(520, max(150, frame.size.height - 72)),
    }
    process = await asyncio.create_subprocess_exec(
        "/usr/bin/osascript",
        "-l",
        "JavaScript",
        "-e",
        _NATIVE_PANEL,
        url,
        json.dumps(anchor),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        output, _ = await process.communicate()
    finally:
        if process.returncode is None:
            with suppress(ProcessLookupError):
                process.terminate()
            await process.wait()
    if process.returncode:
        raise RuntimeError("Could not open the layout dialog.")
    message = json.loads(output)
    if not isinstance(message, str):
        raise ValueError("Invalid layout dialog response.")
    return message


LAYOUT_DIALOG_HTML = (
    """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
"""
    + PANEL_CSS
    + """
  body { background: #252526; font-size: 13px; }
  #layout-dialog {
    background: inherit; color: inherit; width: 100%; max-width: 100%;
    max-height: 100%; padding: 0; border: 0;
  }
  #layout-content { padding: 18px; }
  #layout-title { outline: none; margin-bottom: 5px; font-size: 17px; font-weight: 600; }
  #layout-choices:empty { display: none; }
  #layout-choices:has(.layout-choice) { max-height: 300px; overflow: auto; }
  #layout-message { display: grid; margin-bottom: 12px; }
  #layout-message > p { grid-area: 1 / 1; overflow-wrap: anywhere; }
  #layout-dialog-status { color: var(--gold); }
  #layout-dialog-status:not(:empty) + #layout-description { visibility: hidden; }
  .refresh-btn {
    background: #39393d; box-shadow: var(--lift); padding: 8px 16px; min-height: 34px;
    font-weight: 500;
  }
  .refresh-btn:hover:enabled { background: #45454b; }
  #layout-actions {
    display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 8px; padding-top: 8px;
  }
  #layout-actions:has(> button:nth-child(4)) button { padding-inline: 12px; flex-grow: 1; }
  #layout-actions button:last-child:not(:only-child) {
    color: #152c40; background: var(--blue); font-weight: 600;
  }
  #layout-actions button:last-child:not(:only-child):hover:enabled { background: #afd9ff; }
  .layout-choice {
    margin: 6px 0; padding: 9px 12px; background: var(--surface);
    border-radius: var(--radius);
  }
  .layout-choice strong, .layout-choice small { display: block; overflow-wrap: anywhere; }
  .layout-choice input[type="text"] { display: block; margin-top: 6px; background: var(--canvas); }
  #layout-description, small, #layout-actions span { color: var(--muted); }
  #layout-choices select, #layout-name {
    background-color: #343437; min-height: 34px; text-overflow: ellipsis;
  }
  #layout-choices select { appearance: none; padding-right: 32px; cursor: pointer; }
  #layout-choices:has(select) { position: relative; }
  #layout-choices:has(select)::before {
    content: ''; position: absolute; top: 12px; right: 14px; pointer-events: none;
    width: 6px; height: 6px; transform: rotate(45deg);
    border: solid var(--muted); border-width: 0 1.5px 1.5px 0;
  }
  #layout-name { margin-bottom: 8px; }
  .group-list { max-height: 270px; overflow: auto; border-radius: calc(var(--radius) + 5px); }
  @media (max-width: 440px) {
    .group-list { max-height: 190px; }
    #layout-actions span { flex-basis: 100%; }
    .refresh-btn { padding-inline: 12px; }
  }
  .group-list section {
    background: var(--canvas); padding: 5px;
    border-radius: inherit;
  }
  .group-list section + section { margin-top: 6px; }
  .tree-toolbar, .group-head, .group-head button, .pane-row, #layout-choices label {
    display: flex; align-items: center; gap: 7px;
  }
  .tree-toolbar, .pane-row { justify-content: space-between; }
  .tree-toolbar, .resume-option { padding: 9px 4px; }
  #layout-choices:has(.layout-choice) > label { padding: 6px 4px; }
  .tree-toolbar button { color: var(--blue); background: #70b4ef18; padding: 5px 10px; }
  .tree-toolbar button:hover { background: #70b4ef30; }
  #layout-choices input[type="checkbox"] { accent-color: var(--ring); flex: none; }
  #layout-choices label { cursor: pointer; }
  .group-head { padding: 0 10px; background: #333337; border-radius: var(--radius); }
  .group-head:hover, .pane-row:hover { background: #3b3b40; }
  .group-head button { flex: 1; min-width: 0; height: 34px; }
  .group-head button::before { content: '▸'; width: 10px; color: var(--muted); }
  .group-head button[aria-expanded="true"]::before { content: '▾'; }
  .group-head small { margin-left: auto; font-variant-numeric: tabular-nums; white-space: nowrap; }
  .dot { flex: 0 0 9px; height: 9px; border-radius: 50%; }
  .pane-row { padding: 7px 10px 7px 30px; border-radius: var(--radius); }
  .pane-row label:first-child, .pane-row span { min-width: 0; }
  .pane-row > :last-child { flex: none; font-size: 12px; }
  .pane-row label:last-child { color: var(--blue); }
  .pane-row strong, .pane-row small, .group-head strong {
    display: block; overflow: hidden; white-space: nowrap; text-overflow: ellipsis;
  }
  .window-row { padding: 8px 10px; border-radius: var(--radius); }
  .window-row:hover { background: #333337; }
  .window-row strong { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .window-row small { margin-left: auto; white-space: nowrap; }
  .window-tree > .members { padding: 4px 0 0 14px; }
  .window-tree > .group-head { background: #70b4ef20; }
  .pane-row strong { font-weight: 500; }
  .pane-row small { font-size: 12px; }
  #layout-actions span { margin-right: auto; align-self: center; font-size: 12px; }
</style>
</head>
<body>
  <dialog id="layout-dialog" aria-labelledby="layout-title" aria-describedby="layout-description">
    <section id="layout-content">
      <h2 id="layout-title" tabindex="-1" autofocus></h2>
      <div id="layout-message">
        <p id="layout-dialog-status" role="status"></p>
        <p id="layout-description"></p>
      </div>
      <input id="layout-name" aria-label="Layout name" placeholder="Layout name (optional)"
             maxlength="80" hidden>
      <div id="layout-choices"></div>
      <div id="layout-actions"></div>
    </section>
  </dialog>
  <script>
    const layoutDialog = document.getElementById('layout-dialog');
    let layoutBusy = false;
    let completion = '';
    const messages = window.webkit?.messageHandlers;
    const params = new URLSearchParams(location.search);
    const panelWindowId = params.get('window');
    const availableWindows = [];
    const count = (n, label) => n + ' ' + label + (n === 1 ? '' : 's');

    function layoutStatus(message) {
      document.getElementById('layout-dialog-status').textContent = message;
    }

    async function layoutRequest(action, fields = {}) {
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), action === 'load' ? 8000 : 120000);
      try {
        const response = await fetch('/api/layout', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({action, window: panelWindowId, ...fields}),
          signal: controller.signal,
        });
        if (!response.ok) throw new Error(await response.text());
        return await response.json();
      } finally {
        clearTimeout(timer);
      }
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
      if (!layoutDialog.open) layoutDialog.showModal();
    }

    async function runLayoutAction(action, fields, onSuccess) {
      if (layoutBusy) return;
      layoutBusy = action !== 'load';
      const controls = layoutBusy
        ? layoutDialog.querySelectorAll('button:enabled, input:enabled, select:enabled') : [];
      if (layoutBusy) messages?.busyLayout?.postMessage(true);
      controls.forEach(control => { control.disabled = true; });
      layoutStatus({
        inspect: 'Finding conversations…',
        save: 'Saving layout…',
        attach: 'Saving commands…',
        load: 'Loading saved layout…',
        restore: 'Restoring layout…',
        resume: 'Opening conversation…',
      }[action]);
      try {
        const data = await layoutRequest(action, fields);
        if (layoutDialog.open) {
          layoutStatus('');
          await onSuccess(data);
        }
      } catch (error) {
        if (layoutDialog.open) {
          layoutStatus(error.message);
        }
      } finally {
        controls.forEach(control => { control.disabled = false; });
        if (layoutBusy) messages?.busyLayout?.postMessage(false);
        layoutBusy = false;
      }
    }

    function paneLabel(pane) {
      const label = document.createElement('label');
      label.innerHTML = '<input type="checkbox"><span><strong></strong><small></small></span>';
      const agent = pane.conversation?.agent || pane.agent;
      const index = availableWindows.findIndex(w => w.id === pane.window);
      const prefix = index < 0 ? '' : 'Window ' + (index + 1) + ' · ';
      const title = prefix + (agent ? agent + ' · ' : '') + pane.title;
      label.querySelector('strong').textContent = title;
      label.querySelector('small').textContent = pane.path || 'Folder unavailable';
      label.title = title + ' — ' + pane.path;
      return label;
    }

    function layoutChoice(pane) {
      const row = document.createElement('div');
      row.className = 'layout-choice';
      const label = paneLabel(pane);
      const input = document.createElement('input');
      input.type = 'text';
      input.value = pane.hint;
      input.placeholder = 'Paste resume command';
      input.setAttribute('aria-label', 'Resume command for ' + pane.title);
      input.spellcheck = false;
      row.append(label, input);
      document.getElementById('layout-choices').append(row);
      return {id: pane.id, check: label.querySelector('input'), input};
    }

    function finishLayout(message) {
      completion = message;
      layoutDialog.close();
    }

    function chooseExits(panes, name, scope) {
      const description = document.getElementById('layout-description');
      description.textContent = panes.length
        ? 'Exit checked idle agents one at a time. All panes stay open and are saved.'
        : 'No Codex or agy sessions found. You can still save the layout.';
      const choices = document.getElementById('layout-choices');
      const all = document.createElement('label');
      all.innerHTML = '<input type="checkbox" checked>Select all idle agents';
      const selectAll = all.querySelector('input');
      if (panes.some(pane => pane.state === 'idle')) choices.append(all);
      const rows = panes.map(pane => {
        const row = document.createElement('div');
        row.className = 'layout-choice';
        const label = paneLabel(pane);
        const check = label.querySelector('input');
        check.disabled = pane.state !== 'idle';
        check.checked = !check.disabled;
        const status = document.createElement('small');
        status.textContent = check.disabled ? 'Left running · ' + pane.state : 'Idle';
        row.append(label, status);
        choices.append(row);
        return {pane, check, status, row};
      });
      const selected = () => rows.filter(r => r.check.checked);
      layoutActions([['Save layout only', () => {
        const targets = selected();
        runLayoutAction('save', {...scope, name: name.value.trim(), hints: {}, exit: true},
          async ({layout}) => {
            const missing = [];
            const warnings = [];
            for (const [index, item] of targets.entries()) {
              const {pane, status} = item;
              layoutStatus('Exiting ' + pane.agent + ' · ' + (index + 1) + ' of ' + targets.length);
              status.textContent = 'Waiting for resume ID…';
              try {
                const result = await layoutRequest('capture', {
                  layout, pane: pane.id, pid: pane.pid, window: pane.window || panelWindowId,
                });
                status.textContent = result.warning
                  ? 'Saved · ' + result.warning : 'Saved & exited';
                if (result.warning) warnings.push(item);
              } catch (error) {
                status.textContent = error.message;
                missing.push(item);
              }
            }
            const saved = targets.length - missing.length;
            const summary = 'Layout saved · ' + (saved - warnings.length) + ' saved & exited' +
              (warnings.length ? ' · ' + warnings.length + ' saved with warnings' : '') +
              (missing.length ? ' · ' + missing.length + ' missing IDs' : '');
            if (!missing.length && !warnings.length) return finishLayout(summary);
            description.textContent = missing.length
              ? 'Leave a field blank to restore that pane as a shell.' : '';
            layoutStatus(summary + (missing.length ? '. ' + description.textContent : ''));
            name.hidden = true;
            choices.replaceChildren();
            for (const {row, check} of [...warnings, ...missing]) {
              check.remove();
              choices.append(row);
            }
            if (!missing.length) {
              layoutActions([]);
              document.querySelector('#layout-actions button').textContent = 'Done';
              return;
            }
            for (const item of missing) {
              const {row, pane} = item;
              item.input = document.createElement('input');
              item.input.type = 'text';
              item.input.placeholder = 'Paste resume command (optional)';
              item.input.setAttribute('aria-label', 'Optional resume command for ' + pane.title);
              row.append(item.input);
            }
            layoutActions([['Save layout', () => {
              const hints = {};
              for (const {pane, input} of missing) {
                if (input.value.trim()) hints[pane.id] = input.value.trim();
              }
              if (!Object.keys(hints).length) return finishLayout(summary);
              runLayoutAction('attach', {layout, hints},
                () => finishLayout('Layout and supplied commands saved.'));
            }]]);
            document.querySelector('#layout-actions button').textContent = 'Keep layout as saved';
          });
      }]]);
      const submit = document.getElementById('layout-actions').lastElementChild;
      function sync() {
        const count = selected().length;
        const total = rows.filter(row => !row.check.disabled).length;
        selectAll.checked = count === total;
        selectAll.indeterminate = count > 0 && count < total;
        submit.textContent = count ? 'Exit & Save (' + count + ')' : 'Save layout only';
      }
      selectAll.onchange = () => {
        for (const {check} of rows) if (!check.disabled) check.checked = selectAll.checked;
        sync();
      };
      for (const {check} of rows) check.onchange = sync;
      sync();
    }

    function openSaveLayout() {
      if (layoutBusy) return;
      showLayoutDialog('Save Layout', 'Save any coding-agent conversations with this layout?');
      const name = document.getElementById('layout-name');
      name.hidden = false;
      const choices = document.getElementById('layout-choices');
      const inputs = [];
      const selected = () => inputs.filter(input => input.checked).map(input => input.value);
      const scope = () => inputs.length ? {windows: selected()} : {};
      const save = hints => runLayoutAction('save', {
        ...scope(), hints, name: name.value.trim(),
      }, data => {
        const windows = selected().length;
        const tabs = (windows > 1 ? count(windows, 'window') + ', ' : '')
          + count(data.tabs, 'tab');
        const groups = data.groups
          ? ` and ${data.groups} custom ${data.groups === 1 ? 'group' : 'groups'}` : '';
        finishLayout(`Layout saved with ${tabs}${groups}.`);
      });
      layoutActions([
        ['Save layout only', () => save({})],
        ['Choose conversations', () => runLayoutAction('inspect', scope(), data => {
          choices.replaceChildren();
          document.getElementById('layout-description').textContent =
            'Choose conversations to save, or paste a resume command for a pane.';
          const fields = data.panes.map(layoutChoice);
          layoutActions([['Save Layout', () => {
            const checked = fields.filter(field => field.check.checked);
            save(Object.fromEntries(checked.map(field => [field.id, field.input.value])));
          }]]);
        })],
        ['Exit & Save…', () => runLayoutAction('inspect', {...scope(), exit: true}, data => {
          choices.replaceChildren();
          chooseExits(data.panes, name, scope());
        })],
      ]);
      if (availableWindows.length < 2) return;
      choices.innerHTML = `
        <div class="tree-toolbar">
          <label><input type="checkbox">Select all windows</label>
          <small role="status"></small>
        </div>
        <div class="group-list"></div>`;
      const all = choices.querySelector('input');
      const list = choices.querySelector('.group-list');
      for (const [i, w] of availableWindows.entries()) {
        const row = document.createElement('label');
        row.className = 'window-row';
        row.innerHTML = '<input type="checkbox"><strong></strong><small></small>';
        const input = row.querySelector('input');
        input.value = w.id;
        input.checked = w.id === panelWindowId;
        inputs.push(input);
        row.querySelector('strong').textContent = 'Window ' + (i + 1)
          + (input.checked ? ' (current)' : '') + (w.title ? ' · ' + w.title : '');
        row.querySelector('small').textContent = count(w.tabs, 'tab') + ' · '
          + count(w.panes, 'pane');
        list.append(row);
      }
      all.onchange = () => inputs.forEach(input => { input.checked = all.checked; });
      function sync() {
        const n = selected().length;
        all.checked = n === inputs.length;
        all.indeterminate = n > 0 && !all.checked;
        choices.querySelector('small').textContent = count(n, 'window') + ' selected';
        const actions = document.querySelectorAll('#layout-actions button:not(:first-child)');
        for (const button of actions) {
          button.disabled = !n;
        }
      }
      choices.querySelector('.tree-toolbar').onchange = list.onchange = sync;
      sync();
    }

    function openResumeLayout() {
      if (layoutBusy) return;
      showLayoutDialog('Resume Workspace', '');
      return runLayoutAction('load', {}, ({history}) => {
        const description = document.getElementById('layout-description');
        if (!history.length) {
          description.textContent = 'Save a layout to resume it here.';
          return;
        }
        const picker = document.createElement('select');
        picker.setAttribute('aria-label', 'Saved layout');
        for (const item of history) {
          const when = new Date(item.saved_at * 1000).toLocaleString();
          picker.add(new Option(item.name ? item.name + ' · ' + when : when, item.id));
        }
        const choices = document.getElementById('layout-choices');
        const tree = document.createElement('div');
        choices.append(picker, tree);
        function render() {
          const layout = history[picker.selectedIndex];
          const windows = layout.windows || [layout];
          const multi = windows.length > 1;
          const tabs = windows.reduce((n, w) => n + w.tabs, 0);
          const groupCount = windows.reduce((n, w) => n + w.groups.length, 0);
          const paneCount = windows.reduce((n, w) => n + w.panes.length, 0);
          description.textContent = [
            multi ? count(windows.length, 'window') : '', count(tabs, 'tab'),
            count(groupCount, 'group'), count(paneCount, 'pane'),
            multi ? 'New windows' : 'New tabs · Resume one at a time',
          ].filter(Boolean).join(' · ');
          tree.innerHTML = `
            <div class="tree-toolbar">
              <label><input type="checkbox" id="all-panes">Select all panes</label>
              <button type="button" id="expand">Expand all</button>
            </div>
            <div class="group-list"></div>
            <label class="resume-option">
              <input type="checkbox" id="resume-available">Resume all
            </label>`;
          const list = tree.querySelector('.group-list');
          const all = tree.querySelector('#all-panes');
          const expand = tree.querySelector('#expand');
          const resume = tree.querySelector('#resume-available');
          const rows = [];
          const groups = [];
          if (multi) {
            tree.insertAdjacentHTML('beforeend', `
              <label class="resume-option">
                <input type="checkbox" id="positions" checked>Restore window positions
              </label>`);
          }
          function section(parent, name, color) {
            const group = document.createElement('section');
            group.innerHTML = `
              <div class="group-head">
                <input type="checkbox">
                <button type="button" aria-expanded="false">
                  <span class="dot"></span><strong></strong><small></small>
                </button>
              </div>
              <div class="members" hidden></div>`;
            const check = group.querySelector('input');
            check.setAttribute('aria-label', 'Select ' + name);
            const toggle = group.querySelector('button');
            toggle.querySelector('.dot').style.backgroundColor = color;
            toggle.querySelector('strong').textContent = name;
            const tally = toggle.querySelector('small');
            const body = group.querySelector('.members');
            parent.append(group);
            const items = [];
            groups.push({check, items, tally, toggle, body});
            check.onchange = () => items.forEach(item => { item.select.checked = check.checked; });
            toggle.onclick = () => {
              body.hidden = !body.hidden;
              sync();
            };
            return {body, items};
          }
          function addGroup(parent, remaining, name, color, members) {
            const {body, items} = section(parent, name, color);
            for (const id of members) {
              const pane = remaining.get(id);
              remaining.delete(id);
              const row = document.createElement('div');
              row.className = 'pane-row';
              const label = paneLabel(pane);
              row.append(label);
              const select = label.querySelector('input');
              select.checked = true;
              let launch;
              if (pane.conversation) {
                const label = document.createElement('label');
                label.innerHTML = '<input type="checkbox" checked>Resume';
                launch = label.querySelector('input');
                label.title = pane.conversation.reference;
                launch.setAttribute('aria-label', 'Resume ' + pane.title);
                row.append(label);
              } else {
                const shell = document.createElement('small');
                shell.textContent = 'Shell only';
                row.append(shell);
              }
              body.append(row);
              items.push({id, select, launch});
            }
            rows.push(...items);
          }
          for (const [index, w] of windows.entries()) {
            const remaining = new Map(w.panes.map(p => [p.id, p]));
            const start = rows.length;
            const title = 'Window ' + (index + 1) + ' · ' + w.panes[0].title;
            const branch = multi ? section(list, title, 'var(--blue)') : null;
            const parent = branch?.body || list;
            for (const group of w.groups) {
              addGroup(parent, remaining, group.name, group.color, group.members);
            }
            if (remaining.size) {
              addGroup(parent, remaining, 'Ungrouped', '#999', [...remaining.keys()]);
            }
            if (branch) {
              parent.parentElement.classList.add('window-tree');
              parent.hidden = false;
              branch.items.push(...rows.slice(start));
            }
          }
          if (groups.length === 1) groups[0].body.hidden = false;
          if (!rows.some(row => row.launch)) {
            resume.parentElement.textContent = 'No conversations saved. Panes open as shells.';
          }
          all.onchange = () => rows.forEach(row => { row.select.checked = all.checked; });
          expand.onclick = () => {
            const open = groups.some(group => group.body.hidden);
            groups.forEach(group => { group.body.hidden = !open; });
            sync();
          };
          const selected = () => rows.filter(row => row.select.checked);
          resume.onchange = () => {
            for (const row of rows) if (row.launch) row.launch.checked = resume.checked;
          };
          layoutActions([['Resume selected', () => {
            const chosen = selected();
            runLayoutAction('restore', {
              layout: layout.id,
              ...(multi ? {positions: tree.querySelector('#positions').checked} : {}),
              panes: chosen.map(row => row.id),
              selected: chosen.filter(row => row.launch?.checked).map(row => row.id),
            }, data => finishLayout(['Layout restored.', ...data.warnings].join(' ')));
          }]]);
          const footer = document.getElementById('layout-actions');
          const submit = footer.lastElementChild;
          const summary = document.createElement('span');
          summary.setAttribute('role', 'status');
          footer.prepend(summary);
          function mark(input, n, total) {
            input.checked = !!total && n === total;
            input.indeterminate = n > 0 && n < total;
          }
          function sync() {
            const chosen = selected();
            mark(all, chosen.length, rows.length);
            for (const {check, items, tally, toggle, body} of groups) {
              const n = items.filter(row => row.select.checked).length;
              mark(check, n, items.length);
              tally.textContent = n + ' / ' + items.length;
              toggle.setAttribute('aria-expanded', String(!body.hidden));
            }
            expand.textContent = groups.some(g => g.body.hidden) ? 'Expand all' : 'Collapse all';
            for (const row of rows) if (row.launch) row.launch.disabled = !row.select.checked;
            const available = chosen.filter(row => row.launch);
            const launches = available.filter(row => row.launch.checked).length;
            resume.disabled = !available.length;
            mark(resume, launches, available.length);
            summary.textContent = count(chosen.length, 'pane') + ' · '
              + count(launches, 'conversation');
            submit.disabled = !chosen.length;
            submit.textContent = launches
              ? 'Resume ' + count(launches, 'conversation') : 'Restore layout only';
          }
          tree.onchange = sync;
          sync();
        }
        picker.onchange = render;
        render();
      });
    }

    layoutDialog.addEventListener('cancel', event => {
      if (layoutBusy) event.preventDefault();
    });

    layoutDialog.addEventListener('close', () => {
      messages?.dismissLayout?.postMessage(completion);
      completion = '';
    });
    const content = document.getElementById('layout-content');
    function resizeLayout() {
      messages?.resizeLayout?.postMessage(content.offsetHeight);
    }
    new ResizeObserver(() => {
      if (layoutDialog.open) resizeLayout();
    }).observe(content);

    async function startLayout() {
      if (params.get('mode') === 'resume') openResumeLayout();
      else openSaveLayout();

      resizeLayout();
      if (!messages?.presentLayout) return;
      await new Promise(resolve => {
        // An inactive WebView may throttle animation frames.
        const timer = setTimeout(resolve, 100);
        requestAnimationFrame(() => requestAnimationFrame(() => {
          clearTimeout(timer);
          resolve();
        }));
      });
      if (layoutDialog.open) {
        resizeLayout();
        messages.presentLayout.postMessage(null);
      }
    }
    startLayout();
  </script>
</body>
</html>
"""
)
