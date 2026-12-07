"""Present the layout picker in a macOS panel over the owning iTerm2 window."""

from __future__ import annotations

import asyncio
import json
from contextlib import suppress

from iterm2.util import Frame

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
        "/usr/bin/osascript", "-l", "JavaScript", "-e", _NATIVE_PANEL, url, json.dumps(anchor),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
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


LAYOUT_DIALOG_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
  * { box-sizing: border-box; margin: 0; }
  body { background: #252526; color: #e5e5e5; font: 13px -apple-system, sans-serif; }
  #layout-dialog {
    background: inherit; color: inherit; width: 100%; max-width: 100%;
    max-height: 100%; padding: 0; border: 0;
  }
  #layout-content { padding: 16px; }
  #layout-title { outline: none; }
  #layout-choices:empty { display: none; }
  #layout-message { display: grid; margin-bottom: 8px; }
  #layout-message > p { grid-area: 1 / 1; overflow-wrap: anywhere; }
  #layout-dialog-status { color: #d7ba7d; }
  #layout-dialog-status:not(:empty) + #layout-description { visibility: hidden; }
  .refresh-btn {
    background: #303031; color: inherit; border: 1px solid #626262; border-radius: 4px;
    padding: 5px 10px; min-height: 32px; cursor: pointer; font: inherit;
  }
  .refresh-btn:hover { border-color: #a0a0a0; }
  .refresh-btn:active:not(:disabled) { background: #49494a; }
  .refresh-btn:disabled { opacity: .55; cursor: default; }
  #layout-title { font-size: 13px; margin-bottom: 8px; }
  #layout-choices { margin-bottom: 8px; }
  #layout-actions {
    display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 5px; padding-top: 4px;
  }
  #layout-actions button:last-child:not(:only-child) { border-color: #569cd6; }
  .layout-choice { padding: 6px 0; border-top: 1px solid #444; }
  .layout-choice label { display: flex; align-items: flex-start; gap: 6px; }
  .layout-choice input[type="checkbox"] { margin-top: 2px; accent-color: #569cd6; }
  .layout-choice strong, .layout-choice small { display: block; overflow-wrap: anywhere; }
  .layout-choice small { color: #aaa; }
  .layout-choice input[type="text"] {
    display: block; margin-top: 4px; width: 100%; padding: 4px;
    color: inherit; background: #1e1e1e; border: 1px solid #555; border-radius: 3px;
  }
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
      const controls = layoutBusy ? layoutDialog.querySelectorAll('button, input') : [];
      if (layoutBusy) messages?.busyLayout?.postMessage(true);
      controls.forEach(control => { control.disabled = true; });
      layoutStatus({
        inspect: 'Finding conversations…',
        save: 'Saving layout…',
        load: 'Loading saved layout…',
        restore: 'Restoring layout…',
        resume: 'Opening conversation…',
      }[action]);
      try {
        const data = await layoutRequest(action, fields);
        if (layoutDialog.open) {
          layoutStatus('');
          onSuccess(data);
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
      completion = message;
      layoutDialog.close();
    }

    function openSaveLayout() {
      if (layoutBusy) return;
      showLayoutDialog('Save Layout', 'Save any coding-agent conversations with this layout?');
      const save = hints => runLayoutAction('save', {hints}, data => {
        const tabs = data.tabs + (data.tabs === 1 ? ' tab' : ' tabs');
        const groups = data.groups
          ? ` and ${data.groups} custom ${data.groups === 1 ? 'group' : 'groups'}` : '';
        finishLayout(`Layout saved with ${tabs}${groups}.`);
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
      return runLayoutAction('load', {}, ({layout}) => {
        const description = document.getElementById('layout-description');
        if (!layout) {
          description.textContent = 'Save a layout to resume it here.';
          return;
        }
        const panes = layout.panes + (layout.panes === 1 ? ' saved pane' : ' saved panes');
        const groups = layout.groups + (layout.groups === 1 ? ' custom group' : ' custom groups');
        description.textContent = `Open in this window · ${panes}`;
        if (layout.groups) description.textContent += ` · ${groups}`;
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
          actions.push(['Resume in new tab', () => {
            const ids = selected();
            if (ids.length === 1) restore('resume', ids);
            else layoutStatus('Select one conversation to open in a new tab.');
          }]);
          actions.push(['Restore with selected conversations', () => {
            const ids = selected();
            if (ids.length) restore('restore', ids);
            else layoutStatus('Select the conversations you want to resume.');
          }]);
          actions.push(['Resume all', () => restore('restore', choices.map(pane => pane.id))]);
        }
        layoutActions(actions);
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
