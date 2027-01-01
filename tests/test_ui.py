"""Exercise the embedded panel script without adding a browser dependency."""

import json
import shutil
import subprocess

import pytest

from iterm_agents.ui import AGENT_MONITOR_HTML


def test_panels_only_load_and_act_on_their_own_window() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is needed to exercise the panel JavaScript")
    script = AGENT_MONITOR_HTML.split("<script>", 1)[1].split("</script>", 1)[0]
    result = subprocess.run(
        [node, "-e", r"""
const assert = require('node:assert/strict');
const vm = require('node:vm');
const script = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
let keyWindow = 'w1';
const focus = {w1: 'one', w2: 'two'};
const activations = [];
function makePanel(savedName = '', probeRule = true) {
  const elements = new Map();
  const documentEvents = {};
  const requests = [];
  const sources = [];
  const frames = [];
  const timeouts = [];
  let resolveBinding;
  let ownerKey = false;
  let clock = 1000;
  let probeReads = 0;
  // iTerm2's WebView may report false even during an actual panel click.
  const hasFocus = false;
  const windowEvents = {};
  const rows = [
    {id: 'one', name: 'one', agent_state: 'idle', window_id: 'w1'},
    {id: 'two', name: 'two', agent_state: 'idle', window_id: 'w2'},
  ];
  const flash = {dataset: {session: 'flash'}, classList: {
    toggle(name, value) { if (name === 'just-done') flash.done = value; },
  }, style: {setProperty() {}}, querySelector() {return {};}};
  const document = {
    body: {style: {}},
    styleSheets: [{cssRules: [{selectorText: '#owner-probe::-webkit-scrollbar'},
      ...(probeRule ? [{selectorText: '#owner-probe::-webkit-scrollbar:window-inactive'}] : [])]}],
    hasFocus: () => hasFocus,
    addEventListener(name, fn) {(documentEvents[name] ||= []).push(fn);},
    querySelectorAll: selector => selector === '.agent' ? [flash] : [],
    querySelector: () => null,
    createElement: () => ({set textContent(s) {this.innerHTML = s;}}),
    getElementById(id) {
      if (!elements.has(id)) elements.set(id, {
        value: '', innerHTML: '', focus() {}, select() {}, addEventListener() {},
        style: {setProperty() {}}, offsetWidth: 50, offsetHeight: 30, dataset: {}, setAttribute() {},
        get clientWidth() { probeReads++; return ownerKey ? 49 : 48; },
      });
      return elements.get(id);
    },
  };
  const context = vm.createContext({
    CSS: {escape: String}, TextEncoder,
    Date: class extends Date { static now() { return clock; } },
    performance: {now: () => clock},
    requestAnimationFrame(fn) { frames.push(fn); },
    document, window: {
      name: savedName,
      location: {protocol: 'http:', host: 'panel'},
      addEventListener(name, fn) {(windowEvents[name] ||= []).push(fn);},
      innerHeight: 900, innerWidth: 220,
    },
    AbortController, clearTimeout() {},
    setInterval() {}, setTimeout(fn, ms) {timeouts.push({fn, ms});},
    WebSocket: class {
      constructor(url) { this.url = url; sources.push(this); }
      close() {this.closed = true;}
      send(data) {this.health = JSON.parse(data);}
      emit(event, data = {}) {this.onmessage({data: JSON.stringify({event, data})});}
    },
    fetch(url) {
      requests.push(url);
      if (url === '/api/panel-window') {
        const sourceWindow = keyWindow;
        return new Promise(resolve => { resolveBinding = () => resolve({
          ok: true, json: async () => ({window_id: sourceWindow}),
        }); });
      }
      if (url.startsWith('/api/focus')) {
        const session = new URL('http://panel' + url).searchParams.get('session');
        activations.push(session);
        keyWindow = rows.find(row => row.id === session).window_id;
        return Promise.resolve({ok: true});
      }
      const windowId = new URL('http://panel' + url).searchParams.get('window');
      return Promise.resolve({headers: {
        get: () => rows.some(row => row.window_id === windowId) ? 'present' : 'missing',
      }, json: async () => rows.filter(row => row.window_id === windowId).map(row => ({
        ...row, focused: row.id === focus[windowId],
      }))});
    },
  });
  vm.runInContext(script, context);
  return {context, requests, sources, timeouts, documentEvents, frames, flash,
    bind: () => resolveBinding(),
    setOwnerKey: key => { ownerKey = key; },
    probe: () => { clock += 1000; vm.runInContext('checkOwnerWindow()', context); },
    tick: () => { clock += 250; vm.runInContext('checkOwnerWindow()', context); },
    probeReads: () => probeReads,
    advance: ms => { clock += ms; },
    loseFocus: () => windowEvents.blur.forEach(fn => fn())};
}
async function settle() {for (let i = 0; i < 40; i++) await Promise.resolve();}
(async () => {
  const panel = makePanel('iterm-agents:window:w1');
  const socket = panel.sources.at(-1);
  socket.emit('health-check');
  panel.advance(75000);
  socket.emit('health-check');
  assert.equal(socket.health.frame_wait_ms, 75000);
  assert.equal(panel.frames.length, 1, 'a stalled view only queues one frame');
  panel.frames.shift()();
  socket.emit('health-check');
  assert.equal(socket.health.frame_wait_ms, 0);
  panel.context.document.hidden = true;
  panel.documentEvents.visibilitychange.forEach(fn => fn());
  panel.advance(75000);
  panel.context.document.hidden = false;
  panel.documentEvents.visibilitychange.forEach(fn => fn());
  socket.emit('health-check');
  assert.equal(socket.health.frame_wait_ms, 0, 'hidden time cannot trigger a rebuild');
  assert.equal(socket.health.layout_ok, true);
  const style = panel.context.document.body.style;
  assert.equal(style.willChange, 'opacity', 'request a new layer on return');
  panel.timeouts.find(t => t.ms === 100).fn();
  assert.equal(style.willChange, '');
  panel.context.document.getElementById('sessions').offsetHeight = 0;
  socket.emit('health-check');
  assert.equal(socket.health.layout_ok, false, 'JS can be alive with no card layout');
  assert.equal(style.willChange, '', 'coalesce nearby repaint requests');
  panel.advance(31000);
  vm.runInContext('pointerDown = true', panel.context);
  socket.emit('health-check');
  assert.equal(style.willChange, '', 'leave a press alone');
  vm.runInContext('pointerDown = false; pollSessions()', panel.context);
  assert.equal(style.willChange, 'opacity', 'deferred repaint runs without another event');

  const silent = makePanel('iterm-agents:window:w1');
  await settle();
  const halfOpen = silent.sources.at(-1);
  halfOpen.readyState = 1;
  silent.advance(61000);
  vm.runInContext('pollSessions(); pollSessions()', silent.context);
  assert.ok(halfOpen.closed, 'missing probes retire a socket that still claims to be open');
  assert.equal(silent.timeouts.filter(t => t.ms === 3000).length, 1);
  silent.timeouts.find(t => t.ms === 3000).fn();
  assert.equal(silent.sources.length, 2);

  const a = makePanel();
  assert.ok(!a.requests.includes('/api/panel-window'), 'loading cannot guess the owner');
  assert.equal(vm.runInContext("document.getElementById('focus-hint').hidden", a.context),
    false, 'an unbound panel must show its first-click instruction');
  a.documentEvents.pointerdown.forEach(fn => fn({target: {closest: () => null}, button: 0}));
  assert.equal(vm.runInContext("document.getElementById('focus-hint').textContent", a.context),
    'Connecting to this window…');
  await vm.runInContext('loadSessions(); clearAllDone()', a.context);
  assert.deepEqual(a.requests, ['/api/panel-window'], 'never read or clear across windows');
  a.bind();
  await settle();
  await vm.runInContext("focusSession('one')", a.context);
  assert.deepEqual(activations, ['one']);
  a.loseFocus();
  keyWindow = 'w2';
  assert.equal(vm.runInContext('panelWindowId', a.context), 'w1');
  assert.equal(vm.runInContext("document.getElementById('focus-hint').hidden", a.context), true,
    'successful binding removes the instruction');
  const b = makePanel();
  const binding = vm.runInContext('bindPanelWindow()', b.context);
  b.bind();
  await binding;
  assert.equal(vm.runInContext('panelWindowId', b.context), 'w2');
  for (const [panel, owner] of [[a, 'w1'], [b, 'w2']]) {
    assert.equal(panel.sources.at(-1).url, 'ws://panel/api/ws?window=' + owner);
    assert.ok(panel.sources[0].closed, 'binding replaces the unscoped event stream');
    await settle();
    assert.deepEqual(Array.from(vm.runInContext('allSessions.map(s => s.id)', panel.context)),
      [focus[owner]], 'binding immediately requests this window’s sessions');
    assert.match(panel.context.document.getElementById('count').textContent, /1 sessions$/);
    await vm.runInContext('clearAllDone()', panel.context);
    assert.ok(panel.requests.includes('/api/clear?window=' + owner));
    assert.ok(vm.runInContext("document.getElementById('sessions').innerHTML", panel.context)
      .includes('idle current'), 'the bound panel must render the blue current-pane indicator');
    const requestsBefore = panel.requests.length;
    panel.sources.at(-1).emit('sessions-changed');
    await settle();
    assert.equal(panel.requests.length, requestsBefore + 1,
      'a completed scan updates the panel immediately without its polling timer');
    assert.ok(panel.requests.at(-1).includes('cached=1'));
  }
  keyWindow = 'w2';
  await vm.runInContext('bindPanelWindow()', a.context);
  assert.equal(vm.runInContext('panelWindowId', a.context), 'w1',
    'ownership cannot follow the key window');
  assert.equal(a.requests.filter(url => url === '/api/panel-window').length, 1);
  for (const [panel, owner] of [[a, 'w1'], [b, 'w2']]) {
    const savedName = vm.runInContext('window.name', panel.context);
    const reloaded = makePanel(savedName);
    await settle();
    assert.equal(vm.runInContext('panelWindowId', reloaded.context), owner,
      'a reload restores its own owner even when another window is key');
    assert.equal(reloaded.sources[0].url, 'ws://panel/api/ws?window=' + owner);
    assert.ok(!reloaded.requests.includes('/api/panel-window'),
      'restoring a known owner requires no simulated click or focus handshake');
    assert.ok(vm.runInContext("document.getElementById('sessions').innerHTML", reloaded.context)
      .includes('idle current'), 'restored binding renders the marker without interaction');
  }
  const stale = makePanel('iterm-agents:window:closed-window');
  await settle();
  assert.equal(vm.runInContext('panelWindowId', stale.context), '',
    'a closed owner is discarded instead of binding to the current window');
  assert.equal(vm.runInContext('window.name', stale.context), '');
  assert.equal(vm.runInContext("document.getElementById('focus-hint').hidden", stale.context),
    false);
  const newWindow = makePanel('iterm-agents:window:w2');
  await settle();
  newWindow.context.fetch = () => Promise.resolve({
    headers: {get: () => 'present'},
    json: async () => [],
  });
  await vm.runInContext('loadSessions()', newWindow.context);
  assert.equal(vm.runInContext('panelWindowId', newWindow.context), 'w2',
    'an older cached list must not invalidate a newly confirmed window binding');
  assert.equal(vm.runInContext('allSessions.length', newWindow.context), 0);
  const c = makePanel();
  const abortedBinding = vm.runInContext('bindPanelWindow()', c.context);
  c.loseFocus(); c.bind();
  assert.equal(await abortedBinding, false,
    'a window switch during binding must not assign the wrong owner');
  assert.equal(vm.runInContext('panelWindowId', c.context), '');
  assert.equal(vm.runInContext("document.getElementById('focus-hint').textContent", c.context),
    'Could not connect to this window. Click to retry.');
  c.documentEvents.keydown.forEach(fn => fn({key: 'x'}));
  c.bind();
  await settle();
  assert.equal(vm.runInContext('panelWindowId', c.context), keyWindow,
    'actual keyboard interaction can also bind the panel');
  keyWindow = 'w1';
  const d = makePanel(), e = makePanel();
  d.setOwnerKey(true);
  d.probe(); e.probe();
  assert.ok(!e.requests.includes('/api/panel-window'),
    'a panel whose own window is not key never asks for the current window');
  d.bind();
  await settle();
  assert.equal(vm.runInContext('panelWindowId', d.context), 'w1');
  keyWindow = 'w2';
  d.setOwnerKey(false); e.setOwnerKey(true);
  d.probe(); e.probe();
  e.bind();
  await settle();
  assert.equal(vm.runInContext('panelWindowId', d.context), 'w1',
    'another window becoming key leaves a bound panel alone');
  assert.equal(vm.runInContext('panelWindowId', e.context), 'w2',
    'each panel binds without a click once its own window is key');
  const f = makePanel();
  f.setOwnerKey(true);
  f.probe();
  f.setOwnerKey(false);
  f.bind();
  await settle();
  assert.equal(vm.runInContext('panelWindowId', f.context), '',
    'losing key status during the handshake must not assign an owner');
  assert.ok(!['Connecting to this window…', 'Could not connect to this window. Click to retry.']
    .includes(vm.runInContext("document.getElementById('focus-hint').textContent", f.context)),
    'background attempts leave the hint alone');
  keyWindow = 'w1';
  d.setOwnerKey(true);
  d.probe(); d.probe();
  assert.equal(d.requests.filter(url => url === '/api/panel-window').length, 2,
    'a bound panel rechecks once per activation, not on every tick');
  d.bind();
  await settle();
  assert.equal(vm.runInContext('panelWindowId', d.context), 'w1');
  vm.runInContext("panelWindowId = 'w2'", d.context);
  d.setOwnerKey(false); d.probe();
  d.setOwnerKey(true); d.probe();
  d.bind();
  await settle();
  assert.equal(vm.runInContext('panelWindowId', d.context), 'w1',
    'a wrong binding corrects itself the next time its window is key');
  assert.equal(vm.runInContext('window.name', d.context), 'iterm-agents:window:w1');
  const beforeIdleReads = d.probeReads();
  const beforeIdleRequests = d.requests.length;
  for (let i = 0; i < 100; i++) d.tick();
  assert.ok(d.probeReads() - beforeIdleReads <= 25,
    'bound panels rebuild the scrollbar at most once a second');
  assert.equal(d.requests.length, beforeIdleRequests,
    'staying in a bound window requires no further handshakes');
  const noRule = makePanel('', false);
  noRule.setOwnerKey(true);
  noRule.probe();
  assert.ok(!noRule.requests.includes('/api/panel-window'),
    'without the :window-inactive rule every panel reads as key, so never auto-bind');
  const restored = makePanel('iterm-agents:window:w1');
  await settle();
  const oldSocket = restored.sources.at(-1);
  oldSocket.onerror(); oldSocket.onclose();
  assert.equal(restored.timeouts.filter(timer => timer.ms === 3000).length, 1,
    'a failed socket schedules only one reconnect');
  restored.timeouts.find(timer => timer.ms === 3000).fn();
  oldSocket.emit('focus-changed', {window_id: 'w1', focused: []});
  assert.deepEqual(Array.from(vm.runInContext('allSessions.map(s => s.focused)', restored.context)),
    [true], 'a closed socket cannot overwrite the restored marker');
  restored.sources.at(-1).emit('focus-changed', {window_id: 'w1', focused: []});
  assert.deepEqual(Array.from(vm.runInContext('allSessions.map(s => s.focused)', restored.context)),
    [false], 'the reconnected socket delivers focus updates');
  const hidden = makePanel('iterm-agents:window:w1');
  await settle();
  const polls = () => hidden.requests.filter(url => url.startsWith('/api/sessions')).length;
  const before = polls();
  vm.runInContext('document.hidden = true', hidden.context);
  hidden.advance(1000);
  vm.runInContext('pollSessions()', hidden.context);
  await settle();
  assert.equal(polls(), before, 'a hidden panel skips one-second polls');
  hidden.advance(4000);
  vm.runInContext('pollSessions()', hidden.context);
  await settle();
  assert.equal(polls(), before + 1, 'a hidden panel still polls every five seconds');
  vm.runInContext('document.hidden = false', hidden.context);
  hidden.advance(1000);
  vm.runInContext('pollSessions()', hidden.context);
  await settle();
  assert.equal(polls(), before + 2, 'a visible panel polls every second');

  const connected = makePanel('iterm-agents:window:w1');
  await settle();
  const push = connected.sources.at(-1);
  push.readyState = 1;
  const baseline = connected.requests.length;
  for (let i = 0; i < 9; i++) {
    connected.advance(1000);
    vm.runInContext('pollSessions()', connected.context);
    await settle();
  }
  assert.equal(connected.requests.length, baseline, 'a healthy socket replaces fast polls');
  connected.advance(1000);
  vm.runInContext('pollSessions()', connected.context);
  await settle();
  assert.equal(connected.requests.length, baseline + 1, 'periodic reconciliation still runs');
  push.emit('view-state', {search: 'two', repos: ['project'], groups: ['review']});
  assert.equal(vm.runInContext('filteredSessions().length', connected.context), 0,
    'search cannot find another window’s session');
  const searchValue = () => connected.context.document.getElementById('search').value;
  assert.equal(searchValue(), 'two');
  assert.ok(vm.runInContext("collapsedGroups.has('review')", connected.context));
  connected.context.document.getElementById('search').value = 'one';
  vm.runInContext('searchSessions()', connected.context);
  connected.timeouts.find(timer => timer.ms === 150).fn();
  assert.equal(push.health.search, 'one', 'save view on this panel connection');
  push.emit('view-state', {search: 'old', repos: [], groups: []});
  assert.equal(searchValue(), 'one');
  connected.context.document.hidden = true;
  push.emit('sessions-changed');
  assert.equal(connected.requests.length, baseline + 1, 'hidden panels defer event reads');
  connected.context.document.hidden = false;
  connected.documentEvents.visibilitychange.forEach(fn => fn());
  await settle();
  assert.equal(connected.requests.length, baseline + 2, 'resuming reads immediately');
  push.onerror();
  connected.timeouts.find(timer => timer.ms === 3000).fn();
  connected.sources.at(-1).onclose();
  assert.equal(connected.timeouts.filter(timer => timer.ms === 6000).length, 1);

  const racing = makePanel('iterm-agents:window:w1');
  await settle();
  let release;
  racing.context.fetch = () => new Promise(resolve => { release = resolve; });
  const read = vm.runInContext('loadSessions()', racing.context);
  racing.sources.at(-1).emit('focus-changed', {window_id: 'w1', focused: ['two']});
  release({json: async () => [{id: 'one', focused: true}, {id: 'two', focused: false}]});
  await read;
  assert.equal(vm.runInContext('allSessions.find(s => s.focused).id', racing.context), 'two',
    'a slow HTTP read cannot undo a newer focus event');

  const stalled = makePanel('iterm-agents:window:w1');
  await settle();
  const previousHtml = vm.runInContext("document.getElementById('sessions').innerHTML", stalled.context);
  stalled.context.fetch = (_url, options) => new Promise((resolve, reject) => {
    options.signal.addEventListener('abort', () => reject(new Error('request timed out')));
  });
  const pending = vm.runInContext('loadSessions()', stalled.context);
  await settle();
  stalled.timeouts.at(-1).fn();
  await pending;
  assert.equal(vm.runInContext('loadingSessions', stalled.context), false,
    'a timed-out fetch must release the refresh guard');
  assert.equal(vm.runInContext("document.getElementById('sessions').innerHTML", stalled.context),
    previousHtml, 'a transient failure must keep the last good cards');
  assert.equal(vm.runInContext("document.getElementById('connection-status').hidden", stalled.context), false);
  stalled.context.fetch = async () => ({json: async () => [
    {id: 'recovered', name: 'recovered', agent_state: 'idle', window_id: 'w1'},
  ]});
  await vm.runInContext('loadSessions(true)', stalled.context);
  assert.equal(vm.runInContext('allSessions[0].id', stalled.context), 'recovered');
  assert.equal(vm.runInContext("document.getElementById('connection-status').hidden", stalled.context), true);
  // A running→done flip flashes once; a session first seen as done does not.
  const flashHtml = async state => {
    stalled.context.fetch = async () => ({json: async () => [
      {id: 'flash', name: 'flash', agent_state: state, awaiting_user: state === 'awaiting_user', window_id: 'w1'},
    ]});
    await vm.runInContext('loadSessions(true)', stalled.context);
    return vm.runInContext("document.getElementById('sessions').innerHTML", stalled.context);
  };
  assert.ok(!(await flashHtml('awaiting_user')).includes('just-done'));
  await flashHtml('running');
  await flashHtml('awaiting_user');
  assert.equal(stalled.flash.done, true, 'running to done patches the existing card');
  assert.equal(vm.runInContext('lastStates.size', stalled.context), 1);
})().catch(error => {console.error(error); process.exitCode = 1;});
"""],
        input=json.dumps(script), text=True, capture_output=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr


def test_panel_skips_unchanged_html_and_preserves_focus_updates() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is needed to exercise the panel JavaScript")
    script = AGENT_MONITOR_HTML.split("<script>", 1)[1].split("</script>", 1)[0]
    subprocess.run(
        [
            node,
            "-e",
            r"""
const assert = require('node:assert/strict');
const vm = require('node:vm');
const script = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
let writes = 0;
let escapeElements = 0;
let cards = [];
const scrolls = [];
const focusRequests = [];
const cardPositions = {one: 1650, two: 2650};
const viewport = {
  location: {protocol: 'http:', host: 'panel'},
  innerHeight: 900, scrollY: 600, addEventListener() {},
  scrollTo(options) {
    const session = cards.find(card => card.classList.contains('current')).dataset.session;
    scrolls.push({session, options});
    this.scrollY = options.top;
  },
};
const timeouts = [];
const listeners = {};
const documentListeners = {};
const elementListeners = {};
const elements = new Map();
let hitTestCard = null;
function addListener(registry, key, name, fn) {
  if (!registry[key]) registry[key] = {};
  if (!registry[key][name]) registry[key][name] = [];
  registry[key][name].push(fn);
}
function element(id) {
  if (!elements.has(id)) elements.set(id, {
    value: '', textContent: '', disabled: false, style: {setProperty() {}},
    focus() {}, dataset: {}, setAttribute(name, value) { this[name] = value; },
    addEventListener(name, fn) { addListener(elementListeners, id, name, fn); },
    set innerHTML(html) {
      if (id === 'sessions') {
        writes++;
        cards = [...html.matchAll(/class="agent ([^"]*)"\s+data-session="([^"]*)"/g)]
          .map(([, cls, session]) => {
            const classes = new Set(cls.trim().split(/\s+/));
            return {
              dataset: {session},
              classList: {
                contains: c => classes.has(c),
                toggle(c, enabled) { if (enabled) classes.add(c); else classes.delete(c); },
                add: c => classes.add(c), remove: c => classes.delete(c),
              },
              getBoundingClientRect: () => ({
                top: cardPositions[session] - viewport.scrollY,
                bottom: cardPositions[session] - viewport.scrollY + 60,
                height: 60,
              }),
            };
          });
      }
      this.html = html;
    },
    get innerHTML() { return this.html || ''; },
  });
  return elements.get(id);
}
const context = vm.createContext({
  AbortController, clearTimeout() {}, CSS: {escape: String},
  document: {
    styleSheets: [],
    hasFocus: () => false,
    getElementById: element,
    addEventListener(name, fn) { addListener(documentListeners, 'document', name, fn); },
    elementFromPoint: () => hitTestCard,
    querySelectorAll: selector => selector === '.repo-group'
      ? [...element('sessions').innerHTML.matchAll(/class="repo-group" data-key="([^"]*)"/g)]
        .map(([, key]) => ({dataset: {key}}))
      : cards,
    querySelector: selector => selector === '.agent.current'
      ? cards.find(card => card.classList.contains('current')) : cards[0],
    createElement: () => {
      escapeElements++;
      return { set textContent(s) { this.innerHTML = s; } };
    },
  },
  window: viewport,
  fetch: url => {
    if (url.startsWith('/api/focus')) {
      focusRequests.push(url);
      return Promise.resolve({ ok: true });
    }
    return new Promise(() => {});
  },
  setInterval() {},
  setTimeout: (fn, ms) => { if (ms !== 8000) timeouts.push(fn); },
  WebSocket: class {
    constructor() {
      listeners['focus-changed'] = e => this.onmessage({data: JSON.stringify({
        event: 'focus-changed', data: {window_id: 'w1', ...JSON.parse(e.data)},
      })});
    }
    close() {}
  },
});
vm.runInContext(script, context);
for (const [name, displayed] of [
  ['✳ Bd-knowledge — ~/Project', '✳ bd-knowledge'],
  ['Full System Update — ~', 'full System Update'],
  ['Recent Git Commits — /Users/qukai/My Project', 'recent Git Commits'],
  ['Review — pending', 'review — pending'],
  ['Merge latest main | iTerm', 'merge latest main'],
  ['Remove file path from content | iterm-agents', 'remove file path from content'],
  ['Summary | repo — ~/Project', 'summary'],
  ['Summary — ~/Project | repo', 'summary'],
  ['already lowercase', 'already lowercase'],
  ['Équipe API', 'équipe API'],
]) {
  context.sessionName = name;
  const html = vm.runInContext(
    "renderGroup('', '', [{id: 'case', name: sessionName, agent_state: 'idle'}])", context);
  assert.ok(html.includes(`<div class="session-name" title="${displayed}">${displayed}</div>`));
}
const compactHtml = vm.runInContext(
  `renderGroup('repo', '/repo', [
    {id: 'full', name: 'Long "quoted" title — ~/repo', branch: 'feat/"compact"',
     label: 'p1 "fix"', agent_state: 'running', agent_type: 'codex'},
    {id: 'label-only', name: '/repo', path: '/repo', label: 'note', agent_state: 'idle'},
    {id: 'bare', name: '/repo', path: '/repo', branch: 'main', agent_state: 'idle'},
  ])`, context);
assert.ok(!compactHtml.includes('branch-row'), 'branch moves inline into the top row');
assert.ok(compactHtml.includes(
  '<span class="branch" title="feat/&quot;compact&quot;">feat/"compact"</span>'),
  'branch renders with an escaped tooltip');
assert.ok(compactHtml.includes(
  '<div class="card-main"><div class="session-name" title="long &quot;quoted&quot; title">' +
  'long "quoted" title</div><span class="label" title="p1 &quot;fix&quot;">p1 "fix"</span></div>'),
  'title and label share the compact second row');
assert.ok(compactHtml.includes('<div class="card-main"><span class="label" title="note">note</span></div>'),
  'label-only session still renders its label');
const bareCard = compactHtml.split('data-session="bare"')[1];
assert.ok(!bareCard.includes('card-main'), 'title-less and label-less card omits empty second row');
vm.runInContext(`allSessions = [
  {id: 'one', name: 'visible', agent_state: 'awaiting_user', awaiting_user: true, window_id: 'w1'},
  {id: 'two', name: 'hidden', agent_state: 'idle', window_id: 'w1'}
];`, context);
vm.runInContext("panelWindowId = 'w1'", context);
element('search').value = 'visible';
vm.runInContext('filterSessions()', context);
const classes = new Set(['awaiting-user']);
const status = {};
cards = [{
  dataset: { session: 'one' },
  classList: {
    contains: c => classes.has(c),
    toggle(c, enabled) { if (enabled) classes.add(c); else classes.delete(c); },
    add: c => classes.add(c), remove: c => classes.delete(c),
  },
  querySelector: selector => selector === '.status' ? status : null,
  getBoundingClientRect: () => ({
    top: cardPositions.one - viewport.scrollY,
    bottom: cardPositions.one - viewport.scrollY + 60,
  }),
}];
const originalCard = cards[0];
const initialWrites = writes;
escapeElements = 0;
vm.runInContext('allSessions = JSON.parse(JSON.stringify(allSessions)); filterSessions()', context);
assert.equal(escapeElements, 0, 'unchanged polls must skip HTML generation');
assert.equal(writes, initialWrites);
for (const focused of [['one'], ['two'], ['one']]) {
  listeners['focus-changed']({ data: JSON.stringify({ focused }) });
  while (timeouts.length) timeouts.shift()();
  vm.runInContext('filterSessions()', context);
  assert.equal(writes, initialWrites, 'focus must not replace the hovered card');
  assert.equal(classes.has('current'), focused.includes('one'));
}
assert.equal(scrolls.length, 1, 'refocusing an already visible card must not scroll');
assert.equal(scrolls[0].options.top, 1470);
assert.equal(cardPositions.one - viewport.scrollY, 180, 'card top must land one-fifth down');
const beforeForeignFocus = scrolls.length;
listeners['focus-changed']({data: JSON.stringify({window_id: 'w2', focused: ['two']})});
assert.ok(classes.has('current'), 'another window cannot move this panel marker');
assert.equal(scrolls.length, beforeForeignFocus, 'another window cannot scroll this panel');
escapeElements = 0;
for (let i = 0; i < 100; i++) {
  listeners['focus-changed']({data: JSON.stringify({focused: ['one']})});
}
assert.equal(escapeElements, 0, 'duplicate focus events must skip HTML generation');
assert.equal(scrolls.length, beforeForeignFocus, 'duplicate events must not measure or scroll');
vm.runInContext("acknowledgeCard('one'); filterSessions()", context);
assert.equal(writes, initialWrites, 'clearing done must preserve the card');
assert.equal(cards[0], originalCard);
assert.ok(classes.has('idle'));
assert.ok(!classes.has('awaiting-user'));
assert.equal(status.innerHTML, '&#9675; idle');
assert.ok(!element('sessions').innerHTML.includes('data-session="two"'));
assert.ok(element('count').textContent.includes('0 done'));
(async () => {
  const pressedCard = { dataset: {session: 'two'} };
  const currentClickCard = {
    dataset: {session: 'one'},
    closest: selector => selector === '.agent' ? currentClickCard : null,
  };
  hitTestCard = currentClickCard;
  const beforePress = focusRequests.length;
  const press = {
    target: { closest: selector => selector === '.agent' ? pressedCard : null },
    button: 0,
    pointerType: 'mouse',
    clientX: 42,
    clientY: 84,
  };
  documentListeners.document.pointerdown[0](press);
  assert.equal(focusRequests.length, beforePress, 'a potential drag must not switch panes');
  documentListeners.document.pointerup[0](press);
  assert.equal(
    focusRequests.length, beforePress + 1,
    'a stationary release activates even when WebKit never dispatches click',
  );
  assert.equal(new URL('http://panel' + focusRequests.at(-1)).searchParams.get('session'), 'two');
  elementListeners.sessions.click[0]({
    detail: 1,
    clientX: 42,
    clientY: 300,
    target: {
      closest: selector => selector === '.agent' ? currentClickCard : null,
    },
  });
  while (timeouts.length) timeouts.shift()();
  await Promise.resolve();
  const captured = new URL('http://panel' + focusRequests.at(-1));
  assert.equal(
    captured.searchParams.get('session'),
    'one',
    'a stale press from another window must not replace the current hit target',
  );

  const beforeCompleteClick = focusRequests.length;
  const clickPress = {
    target: { closest: selector => selector === '.agent' ? currentClickCard : null },
    button: 0, pointerType: 'mouse', clientX: 42, clientY: 300,
  };
  documentListeners.document.pointerdown[0](clickPress);
  documentListeners.document.pointerup[0](clickPress);
  elementListeners.sessions.click[0]({
    detail: 1, clientX: 42, clientY: 300,
    target: { closest: selector => selector === '.agent' ? currentClickCard : null },
  });
  assert.equal(focusRequests.length, beforeCompleteClick + 1,
    'one press/click sends one activation');

  const beforeRightClick = focusRequests.length;
  documentListeners.document.pointerdown[0]({
    target: { closest: selector => selector === '.agent' ? currentClickCard : null },
    button: 2, pointerType: 'mouse', clientX: 42, clientY: 300,
  });
  assert.equal(focusRequests.length, beforeRightClick,
    'right-click must only open the action menu');
  elementListeners.sessions.click[0]({
    detail: 0, clientX: 0, clientY: 0,
    target: { closest: selector => selector === '.agent' ? pressedCard : null },
  });
  assert.equal(new URL('http://panel' + focusRequests.at(-1)).searchParams.get('session'), 'two',
    'keyboard activation uses its selected card rather than screen coordinates');
  documentListeners.document.pointerup[0]({...clickPress, button: 2});
  while (timeouts.length) timeouts.shift()();
  await Promise.resolve();

  for (let i = 0; i < 3; i++) {
    await vm.runInContext("focusSession('one')", context);
    assert.equal(writes, initialWrites);
    assert.equal(cards[0], originalCard);
  }
  vm.runInContext("toggleGroup('')", context);
  assert.ok(!element('sessions').innerHTML.includes('class="agent '));
  escapeElements = 0;
  vm.runInContext("allSessions[0].label = 'new label'; filterSessions()", context);
  assert.equal(escapeElements, 0, 'a hidden label update does not rebuild the header');
  vm.runInContext("toggleGroup('')", context);
  assert.ok(element('sessions').innerHTML.includes('new label'));

  for (const guard of ['pointerDown', 'labelEditorOpen', 'ctxMenu']) {
    const before = writes;
    escapeElements = 0;
    vm.runInContext(`${guard} = true; allSessions[0].name += 'x'; filterSessions()`, context);
    assert.equal(writes, before, 'interaction guards must defer replacement');
    assert.equal(escapeElements, 0);
    vm.runInContext(`${guard} = false; filterSessions()`, context);
    assert.equal(writes, before, 'deferred changes keep the rest of the list intact');
    assert.ok(cards[0].innerHTML.includes(vm.runInContext('allSessions[0].name', context)),
      'the edited card must render after the guard clears');
  }

  vm.runInContext('loadingSessions = false; hasSessionSnapshot = true', context);
  const snapshot = vm.runInContext('JSON.parse(JSON.stringify(allSessions))', context);
  context.fetch = () => Promise.reject(new Error('offline'));
  await vm.runInContext('loadSessions(true)', context);
  assert.ok(element('connection-status').textContent.includes('Updates paused'));
  await vm.runInContext('loadSessions(true);', context);
  await vm.runInContext('loadSessions(true);', context);
  assert.ok(element('connection-status').textContent.includes('iterm-agents'));
  let attempts = 0;
  context.fetch = async () => { attempts++; throw new Error('offline'); };
  await vm.runInContext("focusSession('one')", context);
  assert.equal(attempts, 1);
  assert.ok(element('group-status').textContent.includes('No reply'));
  context.fetch = async () => ({ok: false, status: 503});
  await vm.runInContext("focusSession('one')", context);
  assert.ok(element('group-status').textContent.includes('HTTP 503'));
  assert.ok(element('sessions').innerHTML.includes('new label'));
  context.fetch = () => Promise.resolve({json: async () => snapshot});
  await vm.runInContext('loadSessions(true)', context);
  assert.ok(!element('sessions').innerHTML.includes('Failed to load sessions'));
  assert.ok(element('sessions').innerHTML.includes('new label'));

  element('search').value = 'no match';
  vm.runInContext('filterSessions()', context);
  const emptyWrites = writes;
  vm.runInContext('filterSessions()', context);
  assert.equal(writes, emptyWrites, 'unchanged empty results must preserve the DOM');
  assert.equal(element('count').textContent, '');
  assert.ok(element('clear-all').disabled);

  element('search').value = '';
  vm.runInContext(`
    allSessions[0].focused = false; allSessions[1].focused = true; filterSessions();
  `, context);
  assert.equal(scrolls.at(-1).session, 'two', 'polls must reveal focus without an SSE event');
  let scrollCount = scrolls.length;
  vm.runInContext('filterSessions(); filterSessions()', context);
  assert.equal(scrolls.length, scrollCount, 'unchanged polls must allow manual scrolling');

  vm.runInContext("toggleGroup('')", context);
  assert.ok(!element('sessions').innerHTML.includes('class="agent '));
  listeners['focus-changed']({data: JSON.stringify({focused: ['one']})});
  assert.equal(scrolls.at(-1).session, 'one');
  assert.ok(element('sessions').innerHTML.includes('class="agent '), 'focus opens its group');

  element('search').value = 'hidden';
  vm.runInContext('filterSessions()', context);
  listeners['focus-changed']({data: JSON.stringify({focused: ['two']})});
  scrollCount = scrolls.length;
  listeners['focus-changed']({data: JSON.stringify({focused: ['one']})});
  assert.equal(element('search').value, 'hidden', 'focus must preserve the search filter');
  assert.equal(scrolls.length, scrollCount, 'excluded cards cannot be scrolled into view');
  element('search').value = '';
  vm.runInContext('filterSessions()', context);
  assert.equal(scrolls.at(-1).session, 'one', 'clearing search must reveal pending focus');

  for (const guard of ['pointerDown', 'labelEditorOpen', 'ctxMenu']) {
    listeners['focus-changed']({data: JSON.stringify({focused: ['one']})});
    vm.runInContext(`${guard} = true`, context);
    scrollCount = scrolls.length;
    listeners['focus-changed']({data: JSON.stringify({focused: ['two']})});
    assert.equal(scrolls.length, scrollCount, 'focus must not jump during an interaction');
    vm.runInContext(`${guard} = false; filterSessions()`, context);
    assert.equal(scrolls.length, scrollCount + 1);
    assert.equal(scrolls.at(-1).session, 'two');
  }
  const visibilityCases = [[0, false], [180, false], [840, false], [-1, true], [841, true]];
  for (const [top, mustScroll] of visibilityCases) {
    listeners['focus-changed']({data: JSON.stringify({focused: []})});
    viewport.scrollY = 600;
    cardPositions.one = viewport.scrollY + top;
    scrollCount = scrolls.length;
    listeners['focus-changed']({data: JSON.stringify({focused: ['one']})});
    assert.equal(scrolls.length, scrollCount + Number(mustScroll), 'scroll only clipped cards');
    if (mustScroll) assert.equal(cardPositions.one - viewport.scrollY, 180);
    else assert.equal(viewport.scrollY, 600, 'keep the existing view for visible cards');
  }
  listeners['focus-changed']({data: JSON.stringify({focused: []})});
  cardPositions.one = 100;
  viewport.scrollY = 400;
  listeners['focus-changed']({data: JSON.stringify({focused: ['one']})});
  assert.equal(scrolls.at(-1).options.top, 0, 'scrolling must clamp at the start of the list');

  vm.runInContext(`
    allSessions = [
      {id: 'one', root_repo: '/first', group: {id: 'g1', name: 'First'}},
      {id: 'two', root_repo: '/second', group: {id: 'g2', name: 'Second'}},
      {id: 'loose', root_repo: '/first'},
    ];
    filterSessions(true);
  `, context);
  assert.deepEqual(cards.map(card => card.dataset.session).sort(), ['loose', 'one', 'two']);
  vm.runInContext('collapseAllGroups(); collapseAllGroups()', context);
  assert.deepEqual(cards.map(card => card.dataset.session), ['loose']);
  assert.equal(element('sessions').innerHTML.match(/aria-expanded="false"/g).length, 2);

  const repoToggle = element('toggle-repositories');
  assert.equal(repoToggle.title, 'Collapse all repositories');
  vm.runInContext('toggleCollapseAll()', context);
  assert.equal(repoToggle.dataset.expand, 'true');
  assert.equal(repoToggle['aria-label'], 'Expand all repositories');
  assert.equal(cards.length, 0);
  vm.runInContext('toggleCollapseAll()', context);
  assert.equal(repoToggle.dataset.expand, 'false');
  assert.equal(repoToggle['aria-label'], 'Collapse all repositories');
  assert.deepEqual(cards.map(card => card.dataset.session).sort(), ['loose', 'one', 'two']);

  context.paneMoves = [];
  context.menuItems = [];
  const editGroup = vm.runInContext('editGroup', context);
  vm.runInContext(`
    editGroup = change => paneMoves.push(change);
    openMenu = items => { menuItems = items; };
  `, context);
  const drag = elementListeners.sessions;
  const transfer = {setData() {}};
  function dragEvent(id, repo, group) {
    const card = cards.find(card => card.dataset.session === id);
    card.classList.add('agent');
    card.closest = selector => ({
      '.agent': card, '.custom-group-header, .agent': card,
      '.custom-group': group ? {dataset: {group}} : null,
      '.repo-group': {dataset: {key: repo}},
    })[selector];
    return {target: card, altKey: true, dataTransfer: transfer,
      preventDefault() { this.accepted = true; }};
  }
  drag.dragstart[0](dragEvent('loose', '/first'));
  assert.equal(transfer.effectAllowed, 'copyMove');
  const foreign = dragEvent('two', '/second', 'g2');
  drag.dragover[0](foreign);
  assert.equal(foreign.accepted, undefined);
  const target = dragEvent('one', '/first', 'g1');
  const targetTop = target.target.getBoundingClientRect().top;
  const upperHalf = {...target, clientY: targetTop + 1};
  const lowerHalf = {...target, clientY: targetTop + 59};
  transfer.effectAllowed = 'copy';
  drag.dragover[0](upperHalf);
  assert.ok(target.target.classList.contains('drop-before'));
  assert.equal(transfer.dropEffect, 'copy');
  drag.drop[0](upperHalf);
  drag.dragstart[0](dragEvent('loose', '/first'));
  drag.dragover[0](lowerHalf);
  assert.ok(target.target.classList.contains('drop-after'));
  drag.drop[0](lowerHalf);
  drag.dragstart[0](dragEvent('loose', '/first'));
  const header = {closest: selector => selector === '.agent' ? null :
    target.target.closest(selector)};
  drag.drop[0]({...target, target: header});
  vm.runInContext(`
    openCtxMenu('loose', 0, 0);
    menuItems.find(([label]) => label === 'Move to grouped tab…')[1]();
  `, context);
  assert.deepEqual(Array.from(context.menuItems, ([label]) => label), ['First · Terminal']);
  context.menuItems[0][1]();
  const move = {action: 'move-pane', session: 'loose', destination: 'one', group: 'g1', before: false};
  assert.deepEqual(JSON.parse(JSON.stringify(context.paneMoves)), [
    {...move, before: true}, move, {...move, destination: ''}, move,
  ]);

  const beforeQueue = writes;
  const queue = {id: 'queue', index: 2, total: 3, agent: 'agy', session: 'two'};
  const updateQueue = vm.runInContext('showQueue', context);
  updateQueue(JSON.stringify(queue));
  assert.equal(element('resume-queue').hidden, false);
  assert.equal(element('resume-meter').value, 1);
  assert.equal(element('resume-show').dataset.session, 'two');
  assert.equal(element('resume-toggle').textContent, 'Pause');
  updateQueue(JSON.stringify({...queue, paused: true}));
  assert.equal(element('resume-toggle').textContent, 'Continue');
  updateQueue(JSON.stringify({...queue, paused: true, issue: 'Startup unconfirmed.'}));
  assert.equal(element('resume-toggle').textContent, 'Skip');
  updateQueue('');
  assert.equal(element('resume-queue').hidden, true);
  assert.equal(writes, beforeQueue, 'progress should not replace any cards');

  const notices = new Map();
  let timerId = 0;
  context.setTimeout = (fn, delay) => {
    const id = ++timerId;
    if (delay === 5000) notices.set(id, fn);
    return id;
  };
  context.clearTimeout = id => notices.delete(id);
  const responses = {
    '/api/groups': {moved: true},
    '/api/layout': {message: 'Layout saved with 9 tabs and 5 custom groups.'},
  };
  context.fetch = async url => ({ok: true, json: async () => responses[url] || []});
  await editGroup(move);
  await vm.runInContext("openLayoutPopup('save')", context);
  const paused = "connectionStatus('Updates paused.')";
  vm.runInContext(paused, context);
  const messages = {
    'group-status': 'Pane moved.',
    'layout-status': 'Layout saved with 9 tabs and 5 custom groups.',
    'connection-status': 'Updates paused.',
  };
  for (const [id, message] of Object.entries(messages)) {
    assert.equal(element(id).textContent, message);
    assert.equal(element(id).hidden, false);
  }
  assert.equal(notices.size, 2);
  const deadlines = [...notices.keys()];
  vm.runInContext(paused, context);
  assert.deepEqual([...notices.keys()], deadlines, 'polls must not delay dismissal');
  for (const expire of notices.values()) expire();
  for (const id of ['group-status', 'layout-status']) {
    assert.equal(element(id).textContent, '');
    assert.equal(element(id).hidden, true);
  }
  assert.equal(element('connection-status').hidden, false, 'outages outlast action notices');
  vm.runInContext("connectionStatus('')", context);
  assert.equal(element('connection-status').hidden, true);
})().catch(error => { console.error(error); process.exitCode = 1; });
""",
        ],
        input=json.dumps(script),
        text=True,
        capture_output=True,
        check=True,
        timeout=10,
    )


def test_group_colors_avoid_duplicates_and_adjacent_matches() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is needed to exercise the panel JavaScript")
    script = AGENT_MONITOR_HTML.split("<script>", 1)[1].split("</script>", 1)[0]
    subprocess.run(
        [
            node,
            "-e",
            r"""
const assert = require('node:assert/strict');
const vm = require('node:vm');
const script = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
const elements = new Map();
const element = id => {
  if (!elements.has(id)) elements.set(id, {
    value: '', innerHTML: '', hidden: false, textContent: '', dataset: {},
    style: {setProperty() {}}, addEventListener() {}, setAttribute() {},
    focus() {}, select() {},
  });
  return elements.get(id);
};
const context = vm.createContext({
  document: {
    styleSheets: [], hasFocus: () => true, addEventListener() {},
    querySelectorAll: () => [], querySelector: () => null,
    createElement: () => ({style: {setProperty() {}}, dataset: {}, addEventListener() {}}),
    getElementById: element,
  },
  window: {name: 'iterm-agents:window:w1', location: {protocol: 'http:', host: 'panel'},
    addEventListener() {}, innerWidth: 260, innerHeight: 900},
  AbortController, clearTimeout() {}, setInterval() {}, setTimeout() {},
  WebSocket: class { close() {} },
  fetch: () => new Promise(() => {}),
});
vm.runInContext(script, context);

const palette = vm.runInContext('groupColors', context);
assert.ok(palette.length >= 12, 'expanded palette provides plenty of distinct group colors');
const hexes = palette.map(([, c]) => c);
assert.equal(new Set(hexes).size, hexes.length, 'palette colors must all be unique');
for (const hex of hexes) assert.match(hex, /^#[0-9a-f]{6}$/);

// Simulate a repo where groups were deleted/recolored, leaving gaps in palette usage.
vm.runInContext(`
  allSessions = [
    {id: 's1', root_repo: '/repo-a', sidebar_position: 0,
     group: {id: 'g1', name: 'A', color: groupColors[3][1]}},
    {id: 's2', root_repo: '/repo-a', sidebar_position: 1,
     group: {id: 'g2', name: 'B', color: groupColors[2][1]}},
    {id: 's3', root_repo: '/repo-a', sidebar_position: 2,
     group: {id: 'g3', name: 'C', color: groupColors[5][1]}},
    {id: 's4', root_repo: '/repo-a', sidebar_position: 3},
    {id: 's5', root_repo: '/repo-b', sidebar_position: 0},
  ];
`, context);
const usedInA = new Set([hexes[3], hexes[2], hexes[5]]);
const pickedA = vm.runInContext("nextGroupColor('/repo-a', 's4')", context);
assert.ok(!usedInA.has(pickedA), 'new group in repo must pick an unused color');
assert.equal(pickedA, hexes[0]);

// A new group in another repo prefers a color not yet used globally either.
vm.runInContext(`
  allSessions[3].group = {id: 'g4', name: 'D', color: '${pickedA}'};
`, context);
const pickedB = vm.runInContext("nextGroupColor('/repo-b', 's5')", context);
assert.notEqual(pickedB, pickedA, 'other repo avoids repeating a color already used elsewhere');
assert.equal(pickedB, hexes[1]);

// When all palette colors are already used in a repo, avoid immediate neighbor colors.
vm.runInContext(`
  allSessions = groupColors.map(([, color], index) => ({
    id: 'g-' + index,
    root_repo: '/full',
    sidebar_position: index < 1 ? index : index + 1,
    group: {id: 'grp-' + index, name: 'G' + index, color},
  }));
  allSessions.push({id: 'between', root_repo: '/full', sidebar_position: 1});
`, context);
const pickedBetween = vm.runInContext("nextGroupColor('/full', 'between')", context);
assert.notEqual(pickedBetween, hexes[0], 'must not match neighbor above');
assert.notEqual(pickedBetween, hexes[1], 'must not match neighbor below');
""",
        ],
        input=json.dumps(script),
        text=True,
        capture_output=True,
        check=True,
        timeout=10,
    )
