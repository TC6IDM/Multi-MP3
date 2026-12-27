// What the tabs share: the tabs themselves, and the status at the top.
// The scripts share their names and load in this order: helpers, common, links, live, library, history, system, start.
'use strict';

// ── Tabs ────────────────────────────────────────────────────────────────

const TABS = ['links', 'live', 'library', 'history', 'system'];
// The tab named in the address bar when the page loaded. Without one, a
// refresh during a run lands on Live.
const START_TAB = TABS.includes(location.hash.slice(1)) ? location.hash.slice(1) : '';
const loaders = { library: () => loadLibrary(), history: () => loadHistory(), system: () => loadSystem() };

function selectTab(name, focus) {
  if (!TABS.includes(name)) name = 'links';
  for (const t of TABS) {
    const on = t === name;
    const tab = $('tab-' + t);
    setAttr(tab, 'aria-selected', String(on));
    tab.tabIndex = on ? 0 : -1;
    $('panel-' + t).hidden = !on;
    if (on && focus) tab.focus();
  }
  // The open tab survives a refresh — handy mid-run.
  if (location.hash !== '#' + name) history.replaceState(null, '', '#' + name);
  if (loaders[name]) loaders[name]();
}
for (const t of TABS) $('tab-' + t).addEventListener('click', () => selectTab(t));
window.addEventListener('hashchange', () => selectTab(location.hash.slice(1)));
// Its address is #main, which is no tab: it went to Links from everywhere
document.querySelector('.skip').addEventListener('click', e => { e.preventDefault(); document.querySelector('[role=tabpanel]:not([hidden])').focus(); });
document.querySelector('.tabs').addEventListener('keydown', e => {
  const i = TABS.findIndex(t => $('tab-' + t).getAttribute('aria-selected') === 'true');
  const next = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: TABS.length - 1 }[e.key];
  if (next === undefined) return;
  e.preventDefault();
  selectTab(TABS[(next + TABS.length) % TABS.length], true);
});

// ── Run status, queue, setup warnings ───────────────────────────────────

// Every state there is: what a run, a playlist and a track in it are called,
// and the icon. An empty playlist word is one that is counted out where it is
// shown ("12 left"). style.css colours them by the same names; the server's
// words for a finished run are FINISHED in job_manager.py.
const STATES = {
  idle: { run: 'Idle' },
  queued: { run: 'Queued' },
  pending: { icon: 'clock', playlist: 'Queued', track: 'To do' },
  running: { icon: 'loader', run: 'Downloading', playlist: 'Downloading' },
  downloading: { icon: 'loader', track: 'Downloading' },
  retrying: { icon: 'refresh', track: 'Retrying' },
  stopping: { run: 'Stopping…' },
  cancelling: { run: 'Stopping…' },       // the server's word for it, in History
  completed: { icon: 'check', run: 'All done', playlist: 'Done' },
  downloaded: { icon: 'check', track: 'Downloaded' },
  partial: { icon: 'alert', run: 'Finished — tracks to do', playlist: '' },
  cancelled: { icon: 'stop', run: 'Stopped', playlist: '' },
  interrupted: { run: 'Stopped when the server restarted' },
  offline: { run: 'Disconnected' },
  failed: { icon: 'x', run: 'Run failed', playlist: 'Failed', track: 'Failed' },
  unavailable: { icon: 'ban', track: 'Unavailable' },
  ignored: { icon: 'ban', track: 'Ignored' },
  gone: { icon: 'ban', playlist: 'Gone — files kept' },
};
function runWord(state) { return (STATES[state] || {}).run; }
function trackState(t) { return STATES[t.status] || STATES.pending; }
let runState = 'idle';
// The top bar says what is true now. "Run failed" stood there for days, with nothing
// to say which run (#208): a minute, and then it is up to the Live tab.
let resultUntil = 0;
// Stopping counts: the run still owns its files until the server says it ended.
function isBusy() { return runState === 'running' || runState === 'stopping'; }
function setRunStatus(state) {
  runState = state;
  const el = $('run-status');
  setAttr(el, 'data-state', state);
  setText($('run-status-label'), runWord(state) || state);
  $('btn-cancel').disabled = state !== 'running';
  $('btn-cancel').hidden = !isBusy();         // with nothing to stop it only took the place of the result
  $('btn-reset-all').disabled = isBusy();
  drawPicked();
  if (isBusy()) TAB.end = null;
  drawTab();
  renderStartButton();
}

// The browser's tab follows the run (#298), and says how it ended until somebody looks.
// Of all the songs of the run, those there is nothing left to do for. A playlist that isn't
// read yet counts as an average one: without it, the first of forty stood at 100%.
function runPercent(links) {
  const known = links.filter(l => l.songs || l.over);
  if (!known.some(l => l.songs)) return null;
  const songs = known.reduce((s, l) => s + l.songs, 0);
  const settled = known.reduce((s, l) => s + (l.over ? l.songs : Math.min(l.songs, l.settled)), 0);
  return Math.min(99, Math.floor(settled / (songs / known.length * links.length) * 100));
}
const TAB = { title: document.title, icon: document.querySelector('link[rel=icon]').href, end: null };
const TAB_MARKS = {
  completed: ['#2e9e5b', 'M7 12.5l3.5 3.5L17 9'], failed: ['#d6453d', 'M8.5 8.5l7 7M15.5 8.5l-7 7'],
  other: ['#c27c0e', 'M12 7v6M12 16.8v.2'],
};
function tabIcon(pct, end) {
  const [colour, mark] = end ? TAB_MARKS[end] || TAB_MARKS.other : ['#1f9fb8', ''];
  const inside = end ? `<circle cx="12" cy="12" r="11" fill="${colour}"/><path d="${mark}" stroke="#fff"/>`
    : `<circle cx="12" cy="12" r="9" stroke="${colour}" stroke-opacity=".35"/><path d="M12 3a9 9 0 1 1-.01 0" stroke="${colour}" pathLength="100" stroke-dasharray="${pct || 0} 100" stroke-linecap="butt"/>`;
  return 'data:image/svg+xml,' + encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke-width="${end ? 2.6 : 5}" stroke-linecap="round" stroke-linejoin="round">${inside}</svg>`);
}
function drawTab() {
  const over = ['completed', 'partial', 'cancelled', 'failed', 'gone'];
  const links = Object.values(liveState.providers).flatMap(p => Object.values(p.links));
  const pct = isBusy() ? runPercent(links.map(l => ({ songs: wanted(l), over: over.includes(l.status),
    settled: (l.tracks_done || 0) + ((l._counts && l._counts.unavailable) || 0) + ((l._counts && l._counts.failed) || 0) }))) : null;
  const said = runState === 'running' && pct !== null ? pct + '%'
    : isBusy() || runState === 'offline' ? runWord(runState) : TAB.end ? TAB.end.title : '';
  const title = said ? `${said} · ${TAB.title}` : TAB.title;
  if (document.title !== title) document.title = title;
  const link = document.querySelector('link[rel=icon]');
  const icon = isBusy() ? tabIcon(pct) : TAB.end ? tabIcon(0, TAB.end.status) : TAB.icon;
  if (link.href !== icon) link.href = icon;
}
function lookedAt() { return document.visibilityState === 'visible' && document.hasFocus(); }
for (const [on, what] of [[document, 'visibilitychange'], [window, 'focus']]) {
  on.addEventListener(what, () => { if (TAB.end && lookedAt()) { TAB.end = null; drawTab(); } });
}

let lastStatus = null;
let attachedJobId = null;
let firstPoll = true;

// The server stopped, or the login is over. The page went on saying "Downloading",
// with nothing moving on it (#152). One miss is nothing: a phone changing networks.
let missed = 0;
let seenAt = null;
function lostServer(e) {
  missed += 1;
  if (missed < 2 && e.status !== 401) return;
  const signedOut = e.status === 401;
  const from = seenAt ? ` What you see is from ${seenAt.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}.` : '';
  setText($('offline-what'), signedOut ? 'You’re signed out.' : e.status ? 'The server answers with an error.' : 'Can’t reach the server.');
  setText($('offline-more'), (signedOut ? 'Reload the page to sign in again.' : 'Trying again every few seconds.') + from);
  setText($('btn-offline'), signedOut ? 'Reload' : 'Try now');
  $('offline').hidden = false;
  if (runState !== 'offline') setRunStatus('offline');
}
$('btn-offline').addEventListener('click', async () => {
  if ($('btn-offline').textContent === 'Reload') { location.reload(); return; }
  $('btn-offline').disabled = true;
  await keepPolling();
  $('btn-offline').disabled = false;
  if ($('offline').hidden) document.querySelector('.tab[aria-selected="true"]').focus();     // it went away under the keyboard
});

async function pollStatus() {
  let s;
  if (following && !es) await askForNews();
  const asked = attachedJobId;
  try { s = await api('/api/status'); } catch (e) { lostServer(e); return; }
  if (!s.running && following && !es) await askForNews();           // how it ended, before it is told that it has
  const before = attachedJobId !== asked;       // asked before this run began, so it knows nothing of it
  if (s.now) clockAhead = s.now * 1000 - Date.now();
  missed = 0;
  seenAt = new Date();
  $('offline').hidden = true;
  // A stream that got an answer it didn't like (a login that ended) never tries again
  if (es && es.readyState === EventSource.CLOSED && runState === 'offline') attachedJobId = null;
  lastStatus = s;
  renderEnvWarnings(s);
  setText($('songs-folder'), s.songs_folder);
  document.querySelectorAll('.steps strong').forEach(el => setText(el, s.songs_folder));
  renderNoLinks();
  renderOldYtdlp();
  initSound(s);
  renderQueue(s.queue || [], s.queue_paused);
  renderRunEndTime();
  // Opened on System, that tab draws before the first poll has answered.
  if (!$('panel-system').hidden) renderNotifyButton();
  if (s.running) {
    setRunStatus(s.current_status === 'cancelling' ? 'stopping' : 'running');
    if (s.current_job_id !== attachedJobId) {
      // A refreshed page, or the next queued job starting: replay its events.
      attachToJob(s.current_job_id, { switchTab: firstPoll && !START_TAB });
    }
  } else if (before) {
    // "Idle" over a run that had just started, until the next answer (CI, 2026-12-26)
  } else if (isBusy() || runState === 'offline') {
    // Finished while the stream was down; the History tab has the outcome.
    setRunStatus('idle');
  } else if (Date.now() > resultUntil) {
    setRunStatus('idle');
  }
  renderLastRun(s);
  // A page that was refreshed or asleep: show the last run again, while the server has its
  // log (#155). Not on an answer from before Start was pressed, which knows only the old one.
  if (!s.running && s.last_job_id && s.last_job_id !== attachedJobId && !before && !launching) {
    attachToJob(s.last_job_id, { past: true });
  }
  firstPoll = false;
}

// Every 3 s while somebody looks or a run is on. A tab nobody sees, on a phone in
// a pocket too, asked just as often around the clock.
let pollRound = 0;
async function keepPolling() {
  const round = ++pollRound;          // a new start ends the old one, also halfway through an answer
  await pollStatus();
  const wait = document.visibilityState === 'visible' || isBusy() ? 3000 : 30000;
  setTimeout(() => { if (round === pollRound) keepPolling(); }, wait);
}
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'visible') keepPolling();
});

// The server writes the sentence and says what goes with it (maintenance.notice).
function showNotices(root, list) {
  root.textContent = '';
  for (const { message, action } of list || []) {
    const n = mk('p', 'notice');
    const body = mk('span', '', message);
    if (action === 'system') {
      const go = mk('a', '', 'Open System');
      go.href = '#system';
      body.append(' ', go);
    }
    n.append(icon('alert'), body);
    root.appendChild(n);
  }
}
let envKey = '';
function renderEnvWarnings(s) {
  const key = JSON.stringify(s.notices);
  if (key === envKey) return;
  envKey = key;
  showNotices($('env-warnings'), s.notices);
}

let queueKey = '';
function renderQueue(queue, paused) {
  const key = queue.map(q => q.job_id).join(',') + (paused ? ' paused' : '');
  if (key === queueKey) return;
  queueKey = key;
  const root = $('queue');
  root.textContent = '';
  root.hidden = !queue.length;
  if (!queue.length) return;
  root.appendChild(mk('h2', '', 'Up next'));
  if (paused) {
    const row = mk('div', 'queue-paused');
    row.appendChild(mk('span', '', 'Paused, because you stopped the run.'));
    const go = mk('button', 'btn btn-sm', 'Resume');
    go.type = 'button';
    go.addEventListener('click', () => launchOnce(go, async () => {
      try { await api('/api/queue/resume', { method: 'POST' }); } catch (e) { toast(e.message, 'bad'); return; }
      $('live-heading').focus();      // the button goes away with the pause
      await pollStatus();
    }));
    row.appendChild(go);
    root.appendChild(row);
  }
  queue.forEach((q, i) => {
    const row = mk('div', 'queue-item');
    row.appendChild(mk('span', 'num', String(i + 1)));
    const providers = q.providers.map(p => (PROVIDER_BRANDS[p] || {}).label || p).join(', ');
    row.appendChild(mk('span', '', `${plural(q.links, 'playlist')} · ${providers} · ${speedName(q.speed)}`));
    const rm = mk('button', 'icon-btn');
    rm.type = 'button';
    rm.setAttribute('aria-label', `Remove queued run ${i + 1}`);
    rm.appendChild(icon('x'));
    rm.addEventListener('click', async () => {
      try { await api('/api/jobs/' + q.job_id, { method: 'DELETE' }); } catch (e) { toast(e.message, 'bad'); }
      pollStatus();
    });
    row.appendChild(rm);
    root.appendChild(row);
  });
}
