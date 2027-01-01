"""Run the panel in native WebKit to catch browser connection-pool stalls."""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import iterm2.api_pb2
import iterm2.rpc
import pytest
from aiohttp import web

from iterm_agents.server import AgentMonitorServer
from iterm_agents.ui import AGENT_MONITOR_HTML


@pytest.fixture(scope="module")
def webkit_probe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    if sys.platform != "darwin" or shutil.which("clang") is None:
        pytest.skip("Native WebKit transport test requires macOS and clang")
    directory = tmp_path_factory.mktemp("webkit-transport")
    source = directory / "probe.m"
    source.write_text(r'''
#import <Cocoa/Cocoa.h>
#import <WebKit/WebKit.h>
@interface Probe : NSObject <WKScriptMessageHandler>
@property(strong) WKWebView *view;
@property BOOL layoutMeasured;
@end
@implementation Probe
- (void)userContentController:(WKUserContentController *)controller didReceiveScriptMessage:(WKScriptMessage *)message {
    if ([message.name isEqualToString:@"resizeLayout"]) {
        if (!self.layoutMeasured) {
            self.layoutMeasured = YES;
            puts("layout measured"); fflush(stdout);
        }
        return;
    }
    if ([message.name isEqualToString:@"presentLayout"]) {
        puts("layout presented"); fflush(stdout);
        [self.view evaluateJavaScript:@"window.layoutPresented = true" completionHandler:nil];
        return;
    }
    printf("%s\n", [[message.body description] UTF8String]); fflush(stdout);
    if ([[message.body description] hasPrefix:@"DONE"]) exit(0);
}
@end
int main(int argc, char **argv) {
    @autoreleasepool {
        [NSApplication sharedApplication];
        [NSApp setActivationPolicy:NSApplicationActivationPolicyProhibited];
        Probe *probe = [Probe new];
        WKWebViewConfiguration *config = [WKWebViewConfiguration new];
        [config.userContentController addScriptMessageHandler:probe name:@"result"];
        [config.userContentController addScriptMessageHandler:probe name:@"resizeLayout"];
        [config.userContentController addScriptMessageHandler:probe name:@"presentLayout"];
    double width = argc > 2 ? [[NSString stringWithUTF8String:argv[2]] doubleValue] : 400;
    probe.view = [[WKWebView alloc] initWithFrame:NSMakeRect(0, 0, width, 300) configuration:config];
        [probe.view loadRequest:[NSURLRequest requestWithURL:[NSURL URLWithString:[NSString stringWithUTF8String:argv[1]]]]];
        dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 10 * NSEC_PER_SEC), dispatch_get_main_queue(), ^{ puts("TIMEOUT"); exit(2); });
        [NSApp run];
    }
    return 0;
}
''')
    binary = directory / "probe"
    subprocess.run(
        ["clang", "-fobjc-arc", "-framework", "Cocoa", "-framework", "WebKit",
         str(source), "-o", str(binary)],
        check=True, capture_output=True, timeout=30,
    )
    return binary


@pytest.mark.parametrize(
    ("mode", "selection"),
    [("save", "partial"), ("save", "blank"), ("resume", "one"), ("resume", "all"),
     ("resume", "group"), ("resume", "shells"), ("save", "windows"), ("resume", "windows")],
)
async def test_layout_picker_in_separate_webview(
    webkit_probe: Path, mode: str, selection: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The dialog submits pasted resume hints or the requested saved conversations."""
    server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
    requests = []
    panes = [
        {"id": "one", "title": "First", "path": "/tmp/one", "hint": "devin -r principled-raft"},
        {"id": "two", "title": "Second", "path": "/tmp/two", "hint": ""},
    ]

    async def edit(action, data):
        requests.append(data)
        if action == "inspect" and data.get("exit"):
            return {"panes": [
                {**panes[0], "agent": "codex", "pid": 11, "state": "idle"},
                {**panes[1], "agent": "agy", "pid": 22, "state": "running"},
                {**panes[0], "id": "saved", "agent": "codex", "pid": 33, "state": "idle"},
                {**panes[1], "id": "empty", "agent": "codex", "pid": 44, "state": "idle"},
            ]}
        if action == "inspect":
            return {"panes": panes}
        if action == "save" and data.get("exit"):
            return {"layout": "fresh"}
        if action == "capture" and data["pane"] == "saved":
            return {"warning": "Left open."}
        if action == "capture":
            raise web.HTTPBadRequest(text="Check the pane.")
        if action == "save":
            return {"tabs": 9, "groups": 5} if data["hints"] else {"tabs": 1, "groups": 0}
        if action == "load":
            history = [
                {
                    "id": key, "name": key, "saved_at": 100, "tabs": 1,
                    "groups": [{"name": "Review", "color": "#569cd6", "members": ["one", "two"]}],
                    "panes": [
                        {**panes[0], "conversation": {"agent": "devin", "reference": "raft"}},
                        {**panes[1], "conversation": {"agent": "claude", "reference": "session"}},
                        {"id": "shell", "title": "<b>Shell</b>", "path": "/tmp", "agent": "agy"},
                    ],
                }
                for key in ("saved", "older")
            ]
            if selection == "windows":
                item = history[0]
                item["windows"] = [
                    {"tabs": 1, "groups": item["groups"], "panes": item["panes"][:2]},
                    {"tabs": 1, "groups": [], "panes": item["panes"][2:]},
                ]
            if selection == "group":
                for pane in history[0]["panes"]:
                    pane.pop("conversation", None)
            return {"history": history}
        return {"warnings": []}

    server._edit_layout = edit
    terminal_windows = []
    for wid in (["w2", "w1"] if selection == "windows" else ["w1"]):
        current = SimpleNamespace(name="</script><b>unsafe</b>")
        tab = SimpleNamespace(current_session=current, sessions=[current])
        terminal_windows.append(SimpleNamespace(window_id=wid, current_tab=tab, tabs=[tab]))
    monkeypatch.setattr(iterm2.app, "async_get_app", AsyncMock(
        return_value=SimpleNamespace(terminal_windows=terminal_windows),
    ))
    page_request = SimpleNamespace(query={"mode": mode, "window": "w1"})
    html = (await server._handle_layout_page(page_request)).text
    html = html.replace("    startLayout();", """
    let releaseLoad;
    const loadGate = new Promise(resolve => { releaseLoad = resolve; });
    const sendLayoutRequest = layoutRequest;
    layoutRequest = async (action, fields) => {
      if (action === 'load') await loadGate;
      return sendLayoutRequest(action, fields);
    };
    startLayout();
""").replace("</body>", r'''
<script>
const check = (condition, message) => { if (!condition) throw new Error(message); };
const dialog = document.getElementById('layout-dialog');
const statusText = () => document.getElementById('layout-dialog-status').textContent;
const button = label => [...dialog.querySelectorAll('button')]
  .find(button => button.textContent.trim() === label);
function press(label, status) {
  const target = button(label);
  const top = target.getBoundingClientRect().top;
  const content = document.getElementById('layout-content');
  const height = content.offsetHeight;
  const actions = document.getElementById('layout-actions');
  check(content.getBoundingClientRect().bottom - actions.getBoundingClientRect().bottom ===
    parseFloat(getComputedStyle(content).paddingBottom), 'no empty status row below the buttons');
  target.click();
  check(target.disabled && statusText() === status, 'click immediately acknowledges ' + label);
  check(target.getBoundingClientRect().top === top && content.offsetHeight === height,
    'progress keeps the button and window in place');
}
async function waitFor(condition, message) {
  for (let i = 0; i < 100; i++) {
    if (condition()) return;
    await new Promise(resolve => setTimeout(resolve, 15));
  }
  throw new Error(message);
}
(async () => {
  await waitFor(() => window.layoutPresented, 'initial layout presentation');
  if (params.get('mode') === 'save') {
    let notice;
    const finish = finishLayout;
    finishLayout = message => { notice = message; finish(message); };
    check(document.activeElement.id === 'layout-title', 'dialog heading gets keyboard focus');
    const actions = [...dialog.querySelectorAll('#layout-actions button')];
    check(actions.length === 4 && actions.every(b => b.offsetTop === actions[0].offsetTop)
      && dialog.scrollWidth === dialog.clientWidth, 'all four save actions fit on one row');
    const windows = dialog.querySelectorAll('.window-row input');
    if (params.get('selection') === 'windows') {
      check(windows.length === 2 && windows[0].checked && !windows[1].checked &&
        !dialog.querySelector('b'), 'only current window selected, safe titles');
      windows[0].click();
      check(button('Save layout only').disabled, 'empty window selection');
      dialog.querySelector('.tree-toolbar input').click();
      check(windows[0].checked && windows[1].checked, 'select all windows');
      press('Choose conversations', 'Finding conversations…');
      await waitFor(() => button('Save Layout'), 'workspace choices');
      check(!dialog.querySelector('.window-row'), 'window picker is replaced');
      press('Save Layout', 'Saving layout…');
      await waitFor(() => !dialog.open, 'workspace saved');
      check(notice.includes('2 windows'), 'window count');
      window.webkit.messageHandlers.result.postMessage('DONE layouts worked');
      return;
    }
    check(!windows.length && !dialog.querySelector('.tree-toolbar'), 'one window hides picker');
    press('Save layout only', 'Saving layout…');
    await waitFor(() => !dialog.open, 'layout-only save');
    check(notice === 'Layout saved with 1 tab.', 'single-tab notice');

    openSaveLayout();
    await waitFor(() => dialog.open, 'second save dialog');
    press('Choose conversations', 'Finding conversations…');
    await waitFor(() => dialog.querySelectorAll('input[type=checkbox]').length === 2, 'picker');
    check(!dialog.querySelector('input:checked'), 'save choices are unchecked');
    dialog.querySelector('#layout-name').value = 'Review';
    dialog.querySelectorAll('input[type=text]')[1].value = "claude --resume 'Named session'";
    dialog.querySelectorAll('input[type=checkbox]')[1].click();
    press('Save Layout', 'Saving layout…');
    await waitFor(() => !dialog.open, 'selected save');
    check(notice === 'Layout saved with 9 tabs and 5 custom groups.', 'tab and group counts');
    openSaveLayout();
    press('Exit & Save…', 'Finding conversations…');
    await waitFor(() => button('Exit & Save (3)'), 'exit choices');
    const exits = dialog.querySelectorAll('.layout-choice input[type=checkbox]');
    check(exits[0].checked && exits[1].disabled && !exits[1].checked, 'idle only');
    press('Exit & Save (3)', 'Saving layout…');
    await waitFor(() => button('Save layout'), 'missing ID');
    check(statusText().includes('1 saved with warnings'), 'saved warning count');
    const fields = dialog.querySelectorAll('input[type=text]');
    check(dialog.textContent.includes('Saved · Left open.') &&
      fields.length === 2, 'saved IDs need no paste');
    check(fields[0].placeholder.includes('optional') && statusText().includes('shell'),
      'explain optional commands');
    if (params.get('selection') === 'partial') fields[0].value = 'codex resume demo';
    fields[1].value = '   ';
    button('Save layout').click();
    await waitFor(() => !dialog.open, 'manual recovery');
  } else {
    check(statusText() === 'Loading saved layout…', 'Resume is visible while loading');
    check(!button('Cancel').disabled, 'Resume can be dismissed while loading');
    releaseLoad();
    await waitFor(() => dialog.querySelector('.group-head'), 'restore choices');
    const picker = dialog.querySelector('select');
    check(picker.options.length === 2 && picker.value === 'saved', 'newest first');
    check(dialog.clientWidth >= 500 && dialog.scrollWidth === dialog.clientWidth, 'wide picker');
    check(dialog.textContent.includes('Shell only') && !dialog.querySelector('b'), 'shell title');
    if (params.get('selection') === 'windows') {
      const windows = dialog.querySelectorAll('.window-tree > .group-head input');
      check(windows.length === 2 && dialog.querySelector('#positions').checked, 'window picker');
      windows[0].click();
      check(dialog.querySelector('#all-panes').indeterminate &&
        dialog.querySelector('#resume-available').disabled, 'whole window selection');
      dialog.querySelector('#positions').click();
      press('Restore layout only', 'Restoring layout…');
    } else if (params.get('selection') === 'all') {
      check(!dialog.querySelector('.window-tree, #positions'), 'no single window controls');
      press('Resume 2 conversations', 'Restoring layout…');
    } else if (params.get('selection') === 'shells') {
      dialog.querySelector('#resume-available').click();
      check(!dialog.querySelector('.pane-row label:last-child input:checked'), 'all shells');
      press('Restore layout only', 'Restoring layout…');
    } else if (params.get('selection') === 'group') {
      check(dialog.textContent.includes('No conversations saved'), 'layout-only preview');
      dialog.querySelector('#all-panes').click();
      dialog.querySelector('.group-head input').click();
      press('Restore layout only', 'Restoring layout…');
    } else {
      picker.selectedIndex = 1;
      picker.dispatchEvent(new Event('change'));
      const all = dialog.querySelector('#all-panes');
      all.click();
      check(button('Restore layout only').disabled, 'cannot restore an empty selection');
      const group = dialog.querySelector('.group-head input');
      group.click();
      check(all.indeterminate && group.checked, 'select a whole group');
      button('Expand all').click();
      const rows = dialog.querySelectorAll('.pane-row');
      rows[0].querySelector('input').click();
      check(group.indeterminate && rows[0].querySelectorAll('input')[1].disabled,
        'partial group');
      dialog.querySelector('#resume-available').click();
      check(button('Restore layout only') && !rows[1].querySelectorAll('input')[1].checked,
        'restore without launching');
      rows[1].querySelectorAll('input')[1].click();
      press('Resume 1 conversation', 'Restoring layout…');
    }
    await waitFor(() => !dialog.open, 'restore');
  }
  window.webkit.messageHandlers.result.postMessage('DONE layouts worked');
})().catch(error => window.webkit.messageHandlers.result.postMessage('DONE ' + error.message));
</script></body>''')
    app = web.Application()

    async def page(_request: web.Request) -> web.Response:
        return web.Response(text=html, content_type="text/html")

    app.router.add_get("/", page)
    app.router.add_post("/api/layout", server._handle_layout)
    runner = web.AppRunner(app, shutdown_timeout=0.1)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    server.port = runner.addresses[0][1]
    process = await asyncio.create_subprocess_exec(
        str(webkit_probe), server.url + f"?mode={mode}&window=w1&selection={selection}",
        "540",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        output, errors = await asyncio.wait_for(process.communicate(), timeout=15)
        assert output.splitlines() == [
            b"layout measured", b"layout presented", b"DONE layouts worked",
        ], output.decode() + errors.decode()
        if selection == "windows":
            assert requests == ([
                {"action": "inspect", "window": "w1", "windows": ["w1", "w2"]},
                {"action": "save", "window": "w1", "windows": ["w1", "w2"], "name": "", "hints": {}},
            ] if mode == "save" else [
                {"action": "load", "window": "w1"},
                {"action": "restore", "window": "w1", "layout": "saved", "panes": ["shell"],
                 "selected": [], "positions": False},
            ])
            return
        assert requests == ([
            {"action": "save", "window": "w1", "name": "", "hints": {}},
            {"action": "inspect", "window": "w1"},
            {"action": "save", "window": "w1", "name": "Review",
             "hints": {"two": "claude --resume 'Named session'"}},
            {"action": "inspect", "window": "w1", "exit": True},
            {"action": "save", "window": "w1", "name": "Review", "exit": True, "hints": {}},
            {"action": "capture", "window": "w1", "layout": "fresh", "pane": "one", "pid": 11},
            {"action": "capture", "window": "w1", "layout": "fresh", "pane": "saved", "pid": 33},
            {"action": "capture", "window": "w1", "layout": "fresh", "pane": "empty", "pid": 44},
        ] + ([
            {"action": "attach", "window": "w1", "layout": "fresh",
             "hints": {"one": "codex resume demo"}},
        ] if selection == "partial" else []) if mode == "save" else [
            {"action": "load", "window": "w1"},
            {
                "action": "restore", "window": "w1",
                "layout": "older" if selection == "one" else "saved",
                "panes": {"one": ["two"], "group": ["one", "two"],
                          "shells": ["one", "two", "shell"], "all": ["one", "two", "shell"]}[selection],
                "selected": {"one": ["two"], "group": [], "shells": [], "all": ["one", "two"]}[selection],
            },
        ])
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
        await runner.cleanup()


async def test_repo_groups_in_narrow_webkit_panel(
    webkit_probe: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
    rows = [
        {
            "id": f"s-{number}",
            "name": f"agent {number}",
            "window_id": "w1",
            "repo": repo,
            "root_repo": f"~/projects/{repo}",
            "branch": branch,
            "agent_state": "running",
            "agent_type": "codex",
        }
        for number, repo, branch in (
            (1, "repo", "main"), (2, "repo", "worktree"), (3, "repo", "fix"), (4, "other", "main")
        )
    ]
    server._scan_cache = (time.monotonic(), rows.copy())
    server._scan_sessions = AsyncMock(side_effect=rows.copy)
    server._activate_session = AsyncMock()

    def close(_connection, *, sessions, force):
        assert sessions == ["s-2", "s-3"]
        assert force is False
        rows[:] = [row for row in rows if row["id"] != "s-2"]
        response = iterm2.api_pb2.CloseResponse()
        response.statuses.extend([response.OK, response.USER_DECLINED])
        return SimpleNamespace(close_response=response)

    native_close = AsyncMock(side_effect=close)
    monkeypatch.setattr(iterm2.rpc, "async_close", native_close)
    html = AGENT_MONITOR_HTML.replace(
        "<script>", """<script>window.name = 'iterm-agents:window:w1';
window.addEventListener('error', e => window.webkit.messageHandlers.result
  .postMessage('DONE ' + e.message));
""", 1
    ).replace("</body>", r'''
<script>
const check = (pass, message) => { if (!pass) throw new Error(message); };
const card = id => document.querySelector(`.agent[data-session="s-${id}"]`);
const groupOf = id => card(id)?.closest('.custom-group');
const nameOf = group => group?.querySelector('.group-name').textContent;
const choose = label => [...document.querySelectorAll('.ctx-item')]
  .find(item => item.textContent === label).click();
const rightClick = target => target.dispatchEvent(new MouseEvent('contextmenu',
  {bubbles: true, cancelable: true, button: 2}));
const groupMenu = group => rightClick(group.querySelector('.custom-group-header'));
const key = (target, key, shiftKey = false) => target.dispatchEvent(new KeyboardEvent('keydown',
  {bubbles: true, cancelable: true, key, shiftKey}));
function enterName(name) {
  const input = document.querySelector('.label-editor input');
  input.value = name;
  check(getComputedStyle(input).color === getComputedStyle(document.body).color,
    'group editor uses the panel text color on its dark background');
  input.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true}));
}
function createGroup(id, name) {
  rightClick(card(id));
  choose('Add to group…');
  choose('New group…');
  enterName(name);
}
function waitFor(condition, message) {
  if (condition()) return;
  // Detached WebKit views throttle polling timers even while the DOM is updating.
  return new Promise((resolve, reject) => {
    const observer = new MutationObserver(() => {
      if (!condition()) return;
      observer.disconnect();
      clearTimeout(timer);
      resolve();
    });
    const timer = setTimeout(() => {
      observer.disconnect();
      reject(new Error(message + ' ' + document.getElementById('group-status').textContent));
    }, 2000);
    observer.observe(document.body, {childList: true, subtree: true, attributes: true});
  });
}
(async () => {
  await waitFor(() => card(4), 'initial cards');
  const firstRect = card(1).getBoundingClientRect();
  const statusEl = card(1).querySelector('.status');
  const branchEl = card(1).querySelector('.branch');
  const badgeEl = card(1).querySelector('.agent-type');
  const nameEl = card(1).querySelector('.session-name');
  const statusRect = statusEl.getBoundingClientRect();
  const branchRect = branchEl.getBoundingClientRect();
  const badgeRect = badgeEl.getBoundingClientRect();
  const cardStyle = getComputedStyle(card(1));
  check(cardStyle.paddingTop === '5px' && cardStyle.paddingBottom === '5px' &&
    cardStyle.paddingLeft === '10px' && cardStyle.paddingRight === '10px',
    `compact card padding: ${cardStyle.paddingTop} ${cardStyle.paddingRight} ` +
    `${cardStyle.paddingBottom} ${cardStyle.paddingLeft}`);
  check(firstRect.height >= 43 && firstRect.height <= 48,
    'compact two-row card height: ' + firstRect.height);
  check(Math.abs(statusRect.top - branchRect.top) <= 3 &&
    Math.abs(statusRect.top - badgeRect.top) <= 3,
    'status, branch, and agent badge share the compact top row');
  const cardFontSize = getComputedStyle(nameEl).fontSize;
  check(cardFontSize === '12px' && getComputedStyle(statusEl).fontSize === cardFontSize &&
    getComputedStyle(branchEl).fontSize === cardFontSize,
    'status, branch, and session description use aligned 12px font size');
  const prevTitle = nameEl.textContent;
  nameEl.textContent = 'we are working on a very long session title that must stay on one line';
  check(Math.abs(card(1).getBoundingClientRect().height - firstRect.height) < 1 &&
    document.documentElement.scrollWidth === 240,
    'long session title clamps to one line without expanding card or overflowing sidebar');
  nameEl.textContent = prevTitle;
  const toolbar = [...document.querySelectorAll('.header-actions button')];
  check(toolbar.length === 6 && toolbar.every(button =>
    button.offsetTop === toolbar[0].offsetTop && button.offsetWidth >= 24),
    'all toolbar actions fit on one row in the narrow sidebar');
  key(document.getElementById('search'), 'ArrowDown');
  key(document.activeElement, 'F10', true);
  check(document.querySelector('.ctx-item')?.textContent === 'Add to group…',
    'Shift+F10 opens the selected session menu');
  key(document.activeElement, 'Escape');
  let dataTransfer;
  function startDrag(target) {
    target.dispatchEvent(new PointerEvent('pointerdown',
      {bubbles: true, button: 0, pointerType: 'mouse'}));
    const source = target.closest('[draggable="true"]');
    check(source, 'drag starts from a draggable element');
    dataTransfer = new DataTransfer();
    source.dispatchEvent(new DragEvent('dragstart', {bubbles: true, dataTransfer}));
  }
  function drag(target, type, clientY = 0) {
    return !target.dispatchEvent(new DragEvent(type,
      {bubbles: true, cancelable: true, dataTransfer, clientY}));
  }
  startDrag(card(3).querySelector('.session-name'));
  check(!drag(card(4), 'dragover'), 'cannot reorder across repos');
  const firstTop = card(1).getBoundingClientRect().top + 1;
  check(drag(card(1), 'dragover', firstTop) && card(1).classList.contains('drop-before'),
    'show an insertion marker for a loose session');
  check(drag(card(1), 'drop', firstTop), 'drop from the session title');
  await waitFor(() => card(3).nextElementSibling === card(1), 'reorder loose session cards');
  startDrag(card(3));
  check(drag(card(2), 'drop', card(2).getBoundingClientRect().bottom - 1),
    'restore loose order by dragging the bar');
  await waitFor(() => card(2).nextElementSibling === card(3), 'restore loose order');

  createGroup(2, 'Placement');
  await waitFor(() => groupOf(2), 'create group in middle');
  check(!document.querySelector('.drag-handle, .menu-trigger'), 'no grip or menu buttons');
  check(card(1).nextElementSibling === groupOf(2) && groupOf(2).nextElementSibling === card(3),
    'a new group takes its card’s position');
  startDrag(card(3));
  const placementHeader = groupOf(2).querySelector('.custom-group-header');
  check(drag(placementHeader, 'drop', placementHeader.getBoundingClientRect().top + 1),
    'drop a loose session before a group');
  await waitFor(() => card(3).nextElementSibling === groupOf(2), 'reorder beside a group');
  rightClick(card(3));
  choose('Move down');
  await waitFor(() => groupOf(2).nextElementSibling === card(3), 'restore position below the group');
  key(groupOf(2).querySelector('.group-toggle'), 'F10', true);
  choose('Move down');
  await waitFor(() => card(3).nextElementSibling === groupOf(2), 'move down past a loose card');
  groupMenu(groupOf(2));
  choose('Move up');
  await waitFor(() => groupOf(2).nextElementSibling === card(3), 'move up past a loose card');
  startDrag(groupOf(2).querySelector('.custom-group-header'));
  const looseTop = card(1).getBoundingClientRect().top + 1;
  check(drag(card(1), 'dragover', looseTop) && drag(card(1), 'drop', looseTop),
    'drop group before a loose card');
  await waitFor(() => groupOf(2).nextElementSibling === card(1), 'drag reorders against loose card');
  groupMenu(groupOf(2));
  choose('Ungroup sessions…');
  choose('Ungroup sessions');
  await waitFor(() => card(2) && !groupOf(2), 'ungroup placement test session');

  createGroup(1, 'Release <review>');
  await waitFor(() => groupOf(1), 'create group');
  check(nameOf(groupOf(1)) === 'Release <review>', 'escape group name');
  check(groupOf(1).closest('.repo-group').dataset.key === '~/projects/repo', 'repo nesting');
  check(document.documentElement.scrollWidth === 240, 'narrow panel does not overflow');
  const first = groupOf(1).dataset.group;
  const rejected = await fetch('/api/groups', {method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({action: 'move', session: 's-4', group: first})});
  check(rejected.status === 409, 'reject moves across repos');
  rightClick(card(2));
  choose('Add to group…');
  choose('Release <review>');
  await waitFor(() => groupOf(2)?.dataset.group === first, 'join via worktree');
  startDrag(card(2).querySelector('.session-name'));
  check(drag(card(1), 'drop', card(1).getBoundingClientRect().top + 1),
    'drop session before a sibling in its group');
  await waitFor(() => card(2).nextElementSibling === card(1), 'reorder sessions within a group');
  rightClick(card(2));
  choose('Move down');
  await waitFor(() => card(1).nextElementSibling === card(2), 'reorder sessions using the menu');

  groupOf(1).querySelector('.group-toggle').click();
  check(!card(1) && document.querySelector('.group-summary').textContent === '2 running',
    'collapsed group status');
  const search = document.getElementById('search');
  search.value = 'release <review>';
  search.dispatchEvent(new Event('input'));
  check(card(1) && card(2) && !card(3), 'search expands matching group');
  search.value = '';
  search.dispatchEvent(new Event('input'));

  groupMenu(groupOf(1));
  choose('Rename group…');
  enterName('Review');
  await waitFor(() => nameOf(groupOf(1)) === 'Review', 'rename group');
  groupMenu(groupOf(1));
  choose('Change color…');
  choose('Purple');
  await waitFor(() => groupOf(1)?.style.getPropertyValue('--group-color') === '#c1a0ec',
    'recolor group');
  createGroup(3, 'Fixes');
  await waitFor(() => groupOf(3), 'second group');

  const order = () => [...groupOf(1).closest('.repo-group').querySelectorAll('.group-name')]
    .map(name => name.textContent).join(', ');
  check(order() === 'Review, Fixes', 'new groups are appended');
  const fixesId = groupOf(3).dataset.group;
  const fixes = () => document.querySelector(`.custom-group[data-group="${fixesId}"]`);
  fixes().querySelector('.group-toggle').click();
  check(!card(3), 'collapse group before moving');

  startDrag(fixes().querySelector('.group-name'));
  const review = groupOf(1);
  const header = review.querySelector('.custom-group-header');
  const rect = header.getBoundingClientRect();
  check(drag(header, 'dragover', rect.bottom - 1) && review.classList.contains('drop-after'),
    'show insertion marker after target');
  check(drag(header, 'dragover', rect.top + 1) && review.classList.contains('drop-before'),
    'show insertion marker before target');
  check(drag(header, 'drop', rect.top + 1), 'drop group before existing group');
  await waitFor(() => order() === 'Fixes, Review', 'drag reorders group');
  check(!card(3), 'moving a group preserves collapse');
  fixes().querySelector('.group-toggle').click();

  groupMenu(fixes());
  choose('Move down');
  await waitFor(() => order() === 'Review, Fixes', 'move group down from menu');
  groupMenu(fixes());
  choose('Move up');
  await waitFor(() => order() === 'Fixes, Review', 'move group up from menu');
  groupMenu(fixes());
  choose('Move down');
  await waitFor(() => order() === 'Review, Fixes', 'restore group order');

  createGroup(4, 'Other repo group');
  await waitFor(() => groupOf(4), 'group in another repo');
  const crossRepo = await fetch('/api/groups', {method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({action: 'reorder', group: fixesId,
      target: 'group:' + groupOf(4).dataset.group, before: true})});
  check(crossRepo.status === 409, 'reject group reordering across repos');

  startDrag(card(1));
  check(!drag(card(4).closest('.repo-group').querySelector('.repo-header'), 'dragover'),
    'foreign repo is not a drop target');
  check(drag(groupOf(3), 'dragover') && drag(groupOf(3), 'drop'), 'drop in same repo');
  await waitFor(() => nameOf(groupOf(1)) === 'Fixes', 'drag membership');
  check(nameOf(groupOf(2)) === 'Review', 'part of old group remains');
  check(order() === 'Review, Fixes', 'changing membership preserves group order');
  check((await (await fetch('/api/sessions?cached=1')).json())[0].group.name === 'Fixes',
    'group membership is shared by fresh panels');

  rightClick(card(1));
  choose('Remove from group…');
  choose('Remove from group');
  await waitFor(() => card(1) && !groupOf(1), 'remove member');
  groupMenu(groupOf(3));
  choose('Ungroup sessions…');
  choose('Ungroup sessions');
  await waitFor(() => card(3) && !groupOf(3), 'ungroup all members');

  groupMenu(groupOf(2));
  choose('Close group…');
  check(document.activeElement.textContent === 'Cancel', 'close confirmation focuses Cancel');
  choose('Cancel');
  check(card(2), 'cancel keeps the session');

  groupMenu(groupOf(2));
  choose('Close group…');
  await fetch('/api/groups', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({action: 'move', session: 's-3', group: first})});
  choose('Close 1 session');
  const groupStatus = document.getElementById('group-status');
  await waitFor(() => groupStatus.textContent.includes('Group changed'), 'reject stale confirmation');
  await waitFor(() => groupOf(3)?.dataset.group === first, 'show updated membership');
  groupMenu(groupOf(2));
  choose('Close group…');
  choose('Close 2 sessions');
  await waitFor(() => groupStatus.textContent === 'Closed 1 of 2 sessions.', 'show partial close');
  await waitFor(() => !card(2), 'closed session disappears');
  check(groupOf(3) && card(4), 'declined and unrelated sessions stay open');

  const cmdClick = id => card(id).dispatchEvent(new MouseEvent('click',
    {bubbles: true, cancelable: true, metaKey: true}));
  cmdClick(1);
  cmdClick(3);
  check(card(1).classList.contains('selected') && card(3).classList.contains('selected'),
    'cmd-click selects cards');
  rightClick(card(3));
  choose('Add 2 sessions to group…');
  choose('New group…');
  enterName('Bulk');
  await waitFor(() => groupOf(1) && groupOf(1) === groupOf(3) && nameOf(groupOf(1)) === 'Bulk',
    'bulk add to a new group');
  check(card(1).classList.contains('selected'), 'selection survives regrouping');
  rightClick(card(1));
  check(document.querySelector('.ctx-item').textContent.startsWith('Add 2 sessions'),
    'selected card opens the bulk menu');
  choose('Clear selection');
  check(!document.querySelector('.agent.selected'), 'clear selection');

  card(1).click();
  await new Promise(resolve => setTimeout(resolve, 50));
  window.webkit.messageHandlers.result.postMessage('DONE groups worked');
})().catch(error => window.webkit.messageHandlers.result
  .postMessage('DONE ' + error.message + '\n' + error.stack));
</script></body>''')
    app = web.Application()

    async def page(_request: web.Request) -> web.Response:
        return web.Response(text=html, content_type="text/html")

    app.router.add_get("/", page)
    app.router.add_get("/api/ws", server._handle_ws)
    app.router.add_get("/api/sessions", server._handle_sessions)
    app.router.add_get("/api/focus", server._handle_focus)
    app.router.add_post("/api/groups", server._handle_group)
    runner = web.AppRunner(app, shutdown_timeout=0.1)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = runner.addresses[0][1]
    server.port = port
    process = await asyncio.create_subprocess_exec(
        str(webkit_probe), f"http://127.0.0.1:{port}/", "240",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        output, errors = await asyncio.wait_for(process.communicate(), timeout=15)
        assert process.returncode == 0 and output.strip() == b"DONE groups worked", (
            output.decode() + errors.decode()
        )
        server._activate_session.assert_awaited_once_with("s-1", "w1")
        native_close.assert_awaited_once_with(None, sessions=["s-2", "s-3"], force=False)
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
        await runner.cleanup()
        await asyncio.gather(*server._detached_tasks, return_exceptions=True)


async def test_panel_repaint_preserves_webkit_cards_and_selection(
    webkit_probe: Path, tmp_path: Path,
) -> None:
    html = AGENT_MONITOR_HTML.replace("<script>", """<script>
window.fetch = () => new Promise(() => {});
window.WebSocket = class { close() {} };
// The native probe runs detached from an NSWindow.
Object.defineProperty(document, 'hidden', {value: false});
""", 1).replace("</body>", r"""
<script>
allSessions = Array.from({length: 20}, (_, i) => ({
  id: 's' + i, name: 'sample ' + i, agent_type: 'codex', agent_state: 'idle',
}));
const search = document.getElementById('search');
search.value = 'sample';
filterSessions(true);
const first = document.querySelector('.agent');
const healthy = panelHasLayout();
sessionsPanel.style.display = 'none';
const missing = !panelHasLayout();
sessionsPanel.style.display = '';
// Collapsing the entire list above resets WebKit's scroll range. Establish
// the user's position with the full list laid out before the repaint.
search.setSelectionRange(1, 3);
window.scrollTo(0, 70);
const topBefore = window.scrollY;
connectionStatus('Paused');
connectionStatus('');
const painting = getComputedStyle(document.body).willChange === 'opacity';
setTimeout(() => {
  const ok = healthy && missing && painting && panelHasLayout() &&
    !document.body.style.willChange && !document.body.style.opacity &&
    first && first === document.querySelector('.agent') &&
    search.selectionStart === 1 && search.selectionEnd === 3 &&
    topBefore > 0 && window.scrollY === topBefore;
  window.webkit.messageHandlers.result.postMessage('DONE ' + JSON.stringify({
    ok, healthy, missing, painting, topBefore, topAfter: window.scrollY,
  }));
}, 200);
</script></body>""")
    page = tmp_path / "repaint.html"
    page.write_text(html)
    result = await asyncio.to_thread(
        subprocess.run, [str(webkit_probe), page.as_uri(), "220"],
        capture_output=True, text=True, timeout=15, check=True,
    )
    assert json.loads(result.stdout.removeprefix("DONE "))["ok"], result.stdout


async def test_large_panel_updates(webkit_probe: Path, tmp_path: Path) -> None:
    """Time real layout work, but gate on DOM churn rather than machine speed."""
    html = AGENT_MONITOR_HTML.replace("<script>", """<script>
window.name = 'iterm-agents:window:w1';
window.fetch = () => new Promise(() => {});
window.WebSocket = class { close() {} };
""", 1).replace("</body>", r"""
<script>
allSessions = Array.from({length: 120}, (_, i) => ({
  id: 's' + i, name: 'coding session ' + i, root_repo: 'app-' + i % 8,
  branch: 'main', agent_type: 'codex', agent_state: 'idle',
}));
filterSessions(true);
const stats = {};
for (const kind of ['status', 'title', 'focus', 'search', 'unchanged']) {
  const times = [];
  let replacements = 0;
  for (let i = 0; i < 60; i++) {
    const other = document.querySelector('[data-session="s119"]');
    const start = performance.now();
    if (kind === 'status') {
      allSessions[0] = {...allSessions[0], agent_state: i % 2 ? 'idle' : 'running'};
      filterSessions();
    } else if (kind === 'title') {
      allSessions[0] = {...allSessions[0], name: 'edit ' + i};
      filterSessions();
    } else if (kind === 'focus') {
      eventsSource.dispatch('focus-changed', {data: JSON.stringify({
        window_id: 'w1', focused: ['s' + i % 2],
      })});
    } else if (kind === 'search') {
      document.getElementById('search').value = i % 2 ? '' : 'session 1';
      searchSessions();
    } else filterSessions();
    void document.body.offsetHeight;
    times.push(performance.now() - start);
    if (!other.isConnected) replacements++;
    const target = document.querySelector('[data-session="s0"]');
    if (kind === 'status' && !target.classList.contains(allSessions[0].agent_state))
      throw new Error('Stale status');
    if (kind === 'title' && target.querySelector('.session-name').textContent !== 'edit ' + i)
      throw new Error('Stale title');
    if (kind === 'focus' && document.querySelector('.current').dataset.session !== 's' + i % 2)
      throw new Error('Stale focus');
    if (kind === 'search' && Boolean(target) !== Boolean(i % 2))
      throw new Error('Stale search');
  }
  stats[kind] = {p95_ms: times.sort((a,b) => a-b)[56], replacements};
}
window.webkit.messageHandlers.result.postMessage('DONE ' + JSON.stringify(stats));
</script></body>""")
    page = tmp_path / "benchmark.html"
    page.write_text(html)
    result = await asyncio.to_thread(
        subprocess.run, [str(webkit_probe), page.as_uri(), "240"],
        capture_output=True, text=True, timeout=15, check=True,
    )
    stats = json.loads(result.stdout.removeprefix("DONE "))
    print("WebKit, 120 sessions", stats)
    for kind in ("status", "title", "focus", "unchanged"):
        assert stats[kind]["replacements"] == 0


async def test_six_panel_streams_do_not_queue_a_card_click(webkit_probe: Path) -> None:
    server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
    rows = [{"id": "s-1", "name": "agent", "window_id": "w1", "agent_state": "idle"}]
    server._scan_cache = (time.monotonic(), rows)
    server._window_ids = {"w1"}
    server._focused_by_window = {"w1": "s-1"}
    server._scan_sessions = AsyncMock(return_value=rows)
    server._activate_session = AsyncMock()
    html = AGENT_MONITOR_HTML.replace(
        "<script>", "<script>window.name = 'iterm-agents:window:w1';", 1
    ).replace("</body>", r'''
<script>
const streams = [eventsSource];
let opened = 0, completed = false;
function report(s) { window.webkit.messageHandlers.result.postMessage(s); }
function ready() {
  if (++opened !== 6) return;
  const start = performance.now();
  focusSession('s-1').then(() => {
    completed = true;
    report('DONE request_ms=' + Math.round(performance.now() - start));
    streams.forEach(stream => stream.close());
  });
  setTimeout(() => {
    if (!completed) {
      report('click queued behind panel streams');
      streams[0].close();
    }
  }, 1000);
}
streams[0].addEventListener('open', ready);
for (let i = 1; i < 6; i++) {
  const stream = new streams[0].constructor(streams[0].url);
  stream.addEventListener('open', ready);
  streams.push(stream);
}
</script></body>''')
    app = web.Application()

    async def page(_request: web.Request) -> web.Response:
        return web.Response(text=html, content_type="text/html")

    app.router.add_get("/", page)
    app.router.add_get("/api/events", server._handle_sse)
    if hasattr(server, "_handle_ws"):
        app.router.add_get("/api/ws", server._handle_ws)
    app.router.add_get("/api/sessions", server._handle_sessions)
    app.router.add_get("/api/focus", server._handle_focus)
    runner = web.AppRunner(app, shutdown_timeout=0.1)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = runner.addresses[0][1]
    process = await asyncio.create_subprocess_exec(
        str(webkit_probe), f"http://127.0.0.1:{port}/",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        output, errors = await asyncio.wait_for(process.communicate(), timeout=15)
        assert process.returncode == 0, output.decode() + errors.decode()
        elapsed = re.search(rb"DONE request_ms=(\d+)", output)
        assert elapsed is not None, output.decode()
        assert int(elapsed[1]) < 1000, output.decode()
        print(f"Native WebKit, six panel connections: card request {int(elapsed[1])} ms")
        server._activate_session.assert_awaited_once_with("s-1", "w1")
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
        await runner.cleanup()
        await asyncio.gather(*server._detached_tasks, return_exceptions=True)


@pytest.mark.parametrize("stall", ["fetch", "body"])
async def test_webkit_deadline_preserves_cards_and_recovers(webkit_probe: Path, stall: str) -> None:
    """Exercise real browser timers, including a response body that never arrives."""
    server = AgentMonitorServer(connection=None)  # type: ignore[arg-type]
    rows = [{"id": "s-1", "name": "agent", "window_id": "w1", "agent_state": "idle"}]
    server._scan_cache = (time.monotonic(), rows)
    html = AGENT_MONITOR_HTML.replace(
        "<script>", "<script>window.name = 'iterm-agents:window:w1';", 1
    ).replace(
        "}, deadline);", "}, window.testRequestDeadline || deadline);"
    ).replace(
        "</body>", r'''
<script>
window.addEventListener('error', e => window.webkit.messageHandlers.result.postMessage('ERROR ' + e.message));
window.addEventListener('unhandledrejection', e => window.webkit.messageHandlers.result.postMessage('ERROR ' + e.reason));
const ready = setInterval(async () => {
  if (!document.querySelector('.agent')) return;
  clearInterval(ready);
  const originalFetch = window.fetch;
  const card = document.querySelector('.agent');
  window.testRequestDeadline = 50;
  window.fetch = () => STALL === 'fetch'
    ? new Promise(() => {})
    : Promise.resolve({ok: true, json: () => new Promise(() => {})});
  await loadSessions(true);
  if (loadingSessions || document.querySelector('.agent') !== card ||
      document.getElementById('connection-status').hidden) {
    window.webkit.messageHandlers.result.postMessage('DONE failed deadline');
    return;
  }
  window.fetch = originalFetch;
  window.testRequestDeadline = 8000;
  await loadSessions(true);
  const recovered = !document.getElementById('connection-status').hidden
    ? 'failed recovery' : 'recovered';
  window.webkit.messageHandlers.result.postMessage('DONE ' + recovered);
}, 10);
</script></body>'''.replace("STALL", json.dumps(stall)),
    )
    app = web.Application()

    async def page(_request: web.Request) -> web.Response:
        return web.Response(text=html, content_type="text/html")

    app.router.add_get("/", page)
    app.router.add_get("/api/sessions", server._handle_sessions)
    app.router.add_get("/api/ws", server._handle_ws)
    runner = web.AppRunner(app, shutdown_timeout=0.1)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    process = await asyncio.create_subprocess_exec(
        str(webkit_probe), f"http://127.0.0.1:{runner.addresses[0][1]}/",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        output, errors = await asyncio.wait_for(process.communicate(), 15)
        assert process.returncode == 0, output.decode() + errors.decode()
        assert b"DONE recovered" in output, output.decode() + errors.decode()
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
        await runner.cleanup()
        await asyncio.gather(*server._detached_tasks, return_exceptions=True)
