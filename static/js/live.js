// The Live tab: a run's events into its state, and that state onto the page.
'use strict';

// ── Live: state ─────────────────────────────────────────────────────────

let liveState = { providers: {}, currentJobId: null };
let es = null;

function ensureProvider(p) {
  if (!liveState.providers[p]) liveState.providers[p] = { expanded: true, links: {} };
  return liveState.providers[p];
}
function newLink(link, name, status) {
  return { name: name || shortUrl(link), status, tracks_done: 0, tracks_total: 0, current_title: '', code: null };
}
function prepopulate(linksByProvider) {
  for (const [provider, links] of Object.entries(linksByProvider || {})) {
    if (!links || !links.length) continue;
    const p = ensureProvider(provider);
    for (const link of links) if (!p.links[link]) p.links[link] = newLink(link, '', 'pending');
  }
}

// Attach the Live tab to a job and replay its events from the start, so a
// refreshed page (or a second tab) rebuilds the run exactly. EventSource
// resumes from Last-Event-ID by itself if the connection drops.
// `past`: it is over already, so nothing is announced and the top bar stays as it is.
function attachToJob(jobId, { switchTab = false, links = null, past = false } = {}) {
  if (es) es.close();
  attachedJobId = jobId;
  resetLiveDOM();
  showAdvice([]);
  showYoutubeRefused(null);
  showRunEnd(null);
  liveState = { providers: {}, currentJobId: jobId, past };
  es = null;
  following = true;
  lastSeq = 0;
  if (links) prepopulate(links);
  globalLog = [];
  setText($('log-output'), '');
  if (!past) setRunStatus('running');
  syncAccordion();
  if (switchTab) selectTab('live');
  followRun();
}

// A browser opens at most six connections to one address, all its tabs together, and a stream
// keeps one: the seventh tab never loaded (#306). So a tab nobody sees has a stream only while
// one of two places for that is free, and else asks for what is new with every poll. The places
// are locks, which http has on this computer only: from a phone, hidden tabs always ask.
let following = false;      // until the run's last event is in
let lastSeq = 0;
let leavePlace = null;
let placing = null;
function takePlace() {
  const ask = name => new Promise(got => navigator.locks.request(name, { ifAvailable: true }, lock => {
    got(!!lock);
    return lock && new Promise(leave => { leavePlace = leave; });
  }).catch(() => got(false)));
  if (leavePlace || !navigator.locks) return Promise.resolve(!!leavePlace);
  // One answer for whoever asks meanwhile, or this tab takes both
  placing ||= ask('mm3-live-1').then(ok => ok || ask('mm3-live-2')).finally(() => { placing = null; });
  return placing;
}
async function followRun() {
  const seen = () => document.visibilityState === 'visible';
  const place = seen() || !following ? false : await takePlace();
  if (leavePlace && (seen() || !following)) { leavePlace(); leavePlace = null; }
  if (!following) return;
  if (!seen() && !place) { if (es) { es.close(); es = null; } return; }
  if (es) return;
  es = new EventSource(eventsUrl());
  es.addEventListener('message', e => heard(e.lastEventId, e.data));
}
function eventsUrl() { return '/api/jobs/' + attachedJobId + '/events?after=' + lastSeq; }
function heard(seq, data) {
  lastSeq = Number(seq) || lastSeq;
  let d;
  try { d = JSON.parse(data); } catch (_) { return; }
  handleLiveEvent(d);
}
async function askForNews() {
  const url = eventsUrl();
  let text;
  try { text = await (await fetch(url + '&once=true')).text(); } catch (_) { return; }      // the poll says so
  if (es || url !== eventsUrl()) return;        // looked at again meanwhile: the stream has it too
  for (const message of text.split('\n\n')) {
    const m = /^(?:id: (\d+)\n)?data: (.*)$/.exec(message);
    if (m) heard(m[1], m[2]);
  }
}
document.addEventListener('visibilitychange', followRun);

// Bounded log buffers: textContent += was O(n²) and froze the tab.
const GLOBAL_LOG_MAX = 400;
const PLAYLIST_LOG_MAX = 150;
let globalLog = [];
let logFlushTimer = null;
function pushGlobalLog(line) {
  globalLog.push(line);
  if (globalLog.length > GLOBAL_LOG_MAX) globalLog.splice(0, globalLog.length - GLOBAL_LOG_MAX);
  if (!logFlushTimer) logFlushTimer = setTimeout(flushGlobalLog, 300);
}
function flushGlobalLog() {
  logFlushTimer = null;
  const el = $('log-output');
  const atBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
  el.textContent = globalLog.join('\n');
  if (atBottom) el.scrollTop = el.scrollHeight;
}
function pushPlaylistLog(provider, linkId, line) {
  const info = (liveState.providers[provider] || {}).links?.[linkId];
  if (!info) return;
  if (!info.logs) info.logs = [];
  info.logs.push(line);
  if (info.logs.length > PLAYLIST_LOG_MAX) info.logs.splice(0, info.logs.length - PLAYLIST_LOG_MAX);
  if (info.logsOpen) {
    const card = domCache.providers[provider]?.cards[linkId];
    if (!card) return;
    const pane = card.logPane;
    const atBottom = pane.scrollHeight - pane.scrollTop - pane.clientHeight < 30;
    pane.appendChild(document.createTextNode(line + '\n'));
    while (pane.childNodes.length > PLAYLIST_LOG_MAX) pane.removeChild(pane.firstChild);
    if (atBottom) pane.scrollTop = pane.scrollHeight;
  }
}

// Providers report full output paths ("My Playlist/08 Artist - Song.mp3");
// strip the folder and extension so rows stay readable.
function cleanTrackTitle(s) {
  if (!s) return '';
  let t = String(s).trim().replace(/\\/g, '/');
  const slash = t.lastIndexOf('/');
  if (slash >= 0) t = t.slice(slash + 1);
  return t.replace(/\.(mp3|m4a|webm|opus|ogg|wav|flac|mp4|mkv|part)$/i, '');
}
// A row whose title nobody knows yet ("Track 7"), marked where it is made: here
// in ensureTracks, or by the server. Never guessed from the title: a real song
// called "Track 1" had its name overwritten by the first file name to arrive.
function isPlaceholder(track) { return !track.title || !!track.placeholder; }

// ── O(1) track bookkeeping ──
// Every per-event operation is constant time; Array.find()/filter() per event
// made a full playlist O(tracks²) — 3.5s for a 5.7k-track batch.
function normKey(s) { return String(s == null ? '' : s).toLowerCase().replace(/\s+/g, ' ').trim(); }

// spotdl prints "Artist - Title" where the metadata has {title, artists};
// index several aliases so either form resolves.
function addTrackKeys(info, t, idx) {
  const title = t.title || '';
  if (!title) return;
  const artists = t.artists || [];
  const keys = [title];
  if (artists.length) {
    keys.push(artists[0] + ' - ' + title, artists.join(', ') + ' - ' + title, title + ' - ' + artists[0]);
  }
  for (const k of keys) {
    const nk = normKey(k);
    if (nk && !info._titleIndex.has(nk)) info._titleIndex.set(nk, idx);
  }
}
function lookupTrack(info, query) {
  if (!info._titleIndex) return undefined;
  const nk = normKey(query);
  if (!nk) return undefined;
  let idx = info._titleIndex.get(nk);
  if (idx !== undefined) return idx;
  const dash = nk.indexOf(' - ');
  if (dash > 0) {
    idx = info._titleIndex.get(nk.slice(dash + 3));
    if (idx !== undefined) return idx;
    idx = info._titleIndex.get(nk.slice(0, dash));
  }
  return idx;
}
// Running totals for a playlist, so an event costs the same for 20 songs as for
// 5,000. The header used to recount the whole list each time (#160). Whatever
// changes a counted field goes through changeTrack.
function tallyTrack(n, t, by) {
  n[t.status] = (n[t.status] || 0) + by;
  if (t.archived) n.archived += by;
  if (t.copied) n.copied += by;
  if (t.recovered && t.status === 'downloaded') n.recovered += by;
}
function changeTrack(info, track, fields) {
  if (track.gaveUp && fields.status && fields.status !== 'failed') { track.gaveUp = false; info._gaveUp -= 1; }     // another try after all
  tallyTrack(info._counts, track, -1);
  Object.assign(track, fields);
  tallyTrack(info._counts, track, 1);
  info.tracks_done = info._counts.downloaded;
}
function initTrackIndex(info) {
  info._titleIndex = new Map();
  info._idIndex = new Map();
  info._keyIndex = new Map();
  info._dirty = new Set();
  info._counts = { downloaded: 0, archived: 0, copied: 0, recovered: 0 };
  info._pendingCursor = 0;
  info._gaveUp = 0;
  info.tracks.forEach((t, i) => {
    addTrackKeys(info, t, i);
    if (t.id) info._idIndex.set(t.id, i);
    if (t.key) info._keyIndex.set(t.key, i);
    tallyTrack(info._counts, t, 1);
  });
  info.tracks_done = info._counts.downloaded;
}
// Grow the placeholder list to n rows (a playlist can learn its length in
// pieces — progress events arriving before any track list).
function ensureTracks(info, n) {
  if (!n || n < 0) return;
  if (!info.tracks) info.tracks = [];
  const before = info.tracks.length;
  if (n > before) {
    for (let i = before; i < n; i++) info.tracks.push({ num: i + 1, title: `Track ${i + 1}`, placeholder: true, artists: [], status: 'pending' });
    if (!info._titleIndex) initTrackIndex(info);
    else for (let i = before; i < n; i++) { addTrackKeys(info, info.tracks[i], i); tallyTrack(info._counts, info.tracks[i], 1); }
    info._trackSigSalt = (info._trackSigSalt || 0) + 1;
  }
  if ((info.tracks_total || 0) < info.tracks.length) info.tracks_total = info.tracks.length;
}
// The songs a playlist should have: the ignored ones are listed, and not counted (#40).
function wanted(info) { return Math.max(0, (info.tracks_total || 0) - ((info._counts && info._counts.ignored) || 0)); }
function nextPending(info) {
  const tracks = info.tracks;
  let i = info._pendingCursor || 0;
  while (i < tracks.length && ['downloaded', 'ignored'].includes(tracks[i].status)) i++;
  info._pendingCursor = i;
  return i < tracks.length ? tracks[i] : null;
}
function setTrackStatus(info, track, status) {
  if (!track || track.status === status) return;
  changeTrack(info, track, { status });
  if (info._dirty) info._dirty.add(track.num);
}
function setTrackTitle(info, track, title) {
  if (!track || !title) return;
  track.placeholder = false;
  if (track.title === title) return;
  track.title = title;
  if (info._titleIndex) addTrackKeys(info, track, track.num - 1);
  if (info._dirty) info._dirty.add(track.num);
}
// A run that stopped early leaves unfinished tracks recorded as still to do,
// so those return to pending rather than failed.
function finalizeTrackStates(provider, linkId, info) {
  if (!info || !info.tracks || !info.tracks.length) return;
  const stoppedEarly = info.status === 'cancelled' || info.status === 'partial';
  for (const t of info.tracks) {
    if (t.status === 'downloading' || t.status === 'retrying') {
      if (stoppedEarly) setTrackStatus(info, t, 'pending');
      else setTrackStatus(info, t, 'failed');
    }
  }
  updateTrackStatusDOM(provider, linkId, info);
}
// Playlist outcome codes from the server (src/models.py).
function linkStatusFromCode(code) {
  return code === 0 ? 'completed' : code === 2 ? 'partial' : code === 3 ? 'cancelled' : code === 4 ? 'gone' : 'failed';
}

function handleLiveEvent(d) {
  const t = d.type;
  if (t === 'log') { pushGlobalLog(d.message); return; }

  if (t === 'job.started') { prepopulate(d.links); scheduleRender(); return; }

  if (t === 'youtube.refused') { showYoutubeRefused(d); return; }

  if (t === 'link.started') {
    const p = ensureProvider(d.provider);
    // "queued": resolved, waiting for a worker — learn the name and size
    // without claiming to be downloading yet.
    const status = d.queued ? 'pending' : 'running';
    const info = p.links[d.link] || (p.links[d.link] = newLink(d.link, d.name, status));
    info.status = status;
    if (d.name) info.name = d.name;
    if (d.total_tracks) info.tracks_total = d.total_tracks;
    scheduleRender();
    return;
  }

  if (t === 'link.complete') {
    const info = ensureProvider(d.provider).links[d.link];
    if (info) {
      info.status = linkStatusFromCode(d.code);
      info.code = d.code;
      if (d.name) info.name = d.name;
      info.current_title = '';
      finalizeTrackStates(d.provider, d.link, info);
    }
    scheduleRender();
    return;
  }

  // Full track list with each track's saved status — ticks off what an
  // earlier run already has before anything downloads.
  if (t === 'link.metadata') {
    const info = ensureProvider(d.provider).links[d.link];
    if (info && d.tracks) {
      info.tracks = d.tracks.map((tr, i) => ({ ...tr, num: i + 1, status: tr.status || 'pending' }));
      info.tracks_total = d.tracks.length;
      initTrackIndex(info);
      keepInLine(info);
      info._trackSigSalt = (info._trackSigSalt || 0) + 1;
    }
    syncAccordion();
    return;
  }

  if (t === 'track.progress' || t === 'track.log') {
    const p = ensureProvider(d.provider);
    const info = p.links[d.link] || (p.links[d.link] = newLink(d.link, '', 'running'));
    if (d.event === 'log') { pushPlaylistLog(d.provider, d.link, d.line); return; }
    applyTrackEvent(info, d);
    if (d.event === 'track_failed' || (d.event === 'track_complete' && !d.copied && !d.archived)) songEnded(p, happenedAt(d));
    if (info.tracks && info.tracks.length && !info.tracks_total) info.tracks_total = info.tracks.length;
    if (info._tallyDone !== undefined) info.tracks_done = Math.max(info._counts ? info._counts.downloaded : 0, info._tallyDone);
    updateTrackStatusDOM(d.provider, d.link, info);
    scheduleRender();
    return;
  }

  if (t === 'provider.cooldown' || t === 'provider.rate') {
    const p = ensureProvider(d.provider);
    if (d.rate) p.rate = d.rate;
    if (d.workers) p.workers = d.workers;
    if (t === 'provider.cooldown') {
      coolDown(p, happenedAt(d), (d.seconds || 0) * 1000);      // not from now: a refreshed page replays it
      p.cooldownReason = saidWhy(d.reason);
      startCooldownTicker();
      if (!liveState.past && p.cooldownUntil > Date.now()) announce(`${(PROVIDER_BRANDS[d.provider] || {}).label || d.provider} is rate-limiting. Downloads resume in ${fmtClock(p.cooldownUntil - Date.now())}.`);
    }
    scheduleRender();
    return;
  }

  if (t === 'done' || (t.startsWith('job.') && t !== 'job.started')) finishLive(d);
}

function applyTrackEvent(info, d) {
  if (d.key) applyPickEvent(info, d);
  else if (d.event === 'track') {
    // "Downloading item X of Y" — the authoritative position.
    info.tracks_total = d.total;
    info._currentItem = d.current;
    ensureTracks(info, d.total);
    const tr = info.tracks[d.current - 1];
    info.current_title = tr && !isPlaceholder(tr) ? tr.title : `Track ${d.current} of ${d.total}`;
    setTrackStatus(info, tr, 'downloading');
  } else if (d.event === 'track_active') {
    const title = cleanTrackTitle(d.filename || '');
    if (title) info.current_title = title;
    const tr = info.tracks && info._currentItem ? info.tracks[info._currentItem - 1] : null;
    if (tr) { if (isPlaceholder(tr)) setTrackTitle(info, tr, title); setTrackStatus(info, tr, 'downloading'); }
  } else if (d.event === 'track_complete') {
    const title = cleanTrackTitle(d.filename || d.title || '');
    if (d.index) ensureTracks(info, d.index);
    if (!info.tracks) return;
    let target = null;
    if (d.index) target = info.tracks[d.index - 1] || null;          // exact (engine)
    else if (d.recovered) {
      const idx = lookupTrack(info, title);                           // one named track
      if (idx !== undefined) target = info.tracks[idx];
    } else {
      target = info._currentItem ? info.tracks[info._currentItem - 1] : null;
      if ((!target || target.status === 'downloaded') && title) {
        const idx = lookupTrack(info, title);
        if (idx !== undefined) target = info.tracks[idx];
      }
      if (!target || target.status === 'downloaded') target = nextPending(info);
    }
    if (target) {
      if (isPlaceholder(target)) setTrackTitle(info, target, title);
      if (d.match) target.match = d.match;
      changeTrack(info, target, {
        recovered: target.recovered || !!d.recovered, copied: target.copied || !!d.copied, archived: target.archived || !!d.archived,
      });
      setTrackStatus(info, target, 'downloaded');
      info.current_title = target.title;
    }
  } else if (d.event === 'searching') {
    info.current_title = 'Finding ' + d.query;
    if (info.tracks) {
      const idx = lookupTrack(info, d.query);
      if (idx !== undefined) setTrackStatus(info, info.tracks[idx], 'downloading');
    }
  } else if (d.event === 'track_retry') {
    // Spotify: a second attempt via our own YouTube search (id or title).
    // Engine: a track back in the queue after a rate limit (its index).
    let idx;
    if (d.index) idx = d.index - 1;
    if (idx === undefined && d.track_id && info._idIndex) idx = info._idIndex.get(d.track_id);
    if (idx === undefined && d.title) idx = lookupTrack(info, d.title);
    const tr = idx !== undefined && info.tracks ? info.tracks[idx] : null;
    if (tr) { tr.error = ''; setTrackStatus(info, tr, 'retrying'); }
  } else if (d.event === 'track_failed') {
    let idx;
    if (d.track_id && info._idIndex) idx = info._idIndex.get(d.track_id);
    if (idx === undefined && d.title) idx = lookupTrack(info, d.title);
    if (idx === undefined && d.index) idx = d.index - 1;
    const tr = idx !== undefined && info.tracks ? info.tracks[idx] : null;
    if (tr) {
      tr.error = d.error || '';
      if (info._dirty) info._dirty.add(tr.num);
      setTrackStatus(info, tr, d.unavailable ? 'unavailable' : 'failed');
      if (tr.status === 'failed' && !tr.gaveUp) { tr.gaveUp = true; info._gaveUp += 1; }
      if (info._inLine && info._inLine.has(tr.key)) waitInLine(info, tr);
    }
  } else if (d.event === 'tally') {
    if (d.total) info.tracks_total = d.total;
    info._tallyDone = d.done;
  } else if (d.event === 'error') {
    info.status = 'failed';
  }
}

function finishLive(d) {
  if (es) { es.close(); es = null; }
  following = false;
  followRun();            // leaves its place to another tab
  const status = d.status || (d.type === 'job.completed' ? 'completed' : 'failed');
  const cut = status === 'interrupted' ? 'cancelled' : status;     // a playlist has no word of its own for it
  for (const [prov, pdata] of Object.entries(liveState.providers)) {
    pdata.cooldownUntil = 0;
    for (const [lk, info] of Object.entries(pdata.links)) {
      if (info.status === 'running' || info.status === 'pending') {
        info.status = ['completed', 'partial', 'cancelled'].includes(cut) ? cut : 'failed';
      }
      leaveForNextRun(info);
      finalizeTrackStates(prov, lk, info);
    }
  }
  syncAccordion();
  if (d.advice) showAdvice(d.advice);
  showRunEnd({ ...d, status });
  if (liveState.past) return;
  if (runEnd && !lookedAt()) TAB.end = { status, title: runEndWords(runEnd)[0] };
  setRunStatus(runWord(status) ? status : 'idle');
  resultUntil = Date.now() + 60000;
  if (!$('run-end').hidden) announce($('run-end-title').textContent + '. ' + $('run-end-text').textContent);
  if (d.title) {
    if ('Notification' in window && Notification.permission === 'granted' && document.visibilityState !== 'visible') {
      try { new Notification(d.title, { body: d.summary || '' }); } catch (_) { /* unsupported */ }
    }
  }
  libraryStale = true;
  pollStatus();
  // The Links list shows each playlist's sync state; refresh it, unless a
  // label is mid-edit.
  if (!rawDirty && !$('link-list').contains(document.activeElement)) loadLinks();
}

// How the run ended, on top of Live until the next one starts (#195). The counts went
// to a notification and to screen readers; the page itself had a word in the top bar.
let runEnd = null;
function showRunEnd(d) {
  // Without counts it is only the end of a stream whose run the server has let go of
  runEnd = d && runWord(d.status) && (d.counts || d.status === 'interrupted') ? d : null;
  $('run-end').hidden = !runEnd;
  if (!runEnd) return;
  const [title, text] = runEndWords(runEnd);
  setAttr($('run-end'), 'data-state', runEnd.status);
  setIcon($('run-end-icon'), STATES[runEnd.status].icon || 'stop');
  setText($('run-end-title'), title);
  setText($('run-end-text'), text);
  const failed = !!(runEnd.counts || {}).failed;
  for (const id of ['btn-show-failed', 'btn-retry-run']) $(id).hidden = !failed;
  $('to-iphone').hidden = !['completed', 'partial'].includes(runEnd.status);
  $('run-end-actions').hidden = !failed && $('to-iphone').hidden;
  renderRunEndTime();
}
function runEndWords({ status, counts }) {
  const c = counts || {};
  const n = (count, word) => `${count.toLocaleString()} ${word}${count === 1 ? '' : 's'}`;
  const are = count => `${count.toLocaleString()} ${count === 1 ? 'is' : 'are'}`;
  if (status === 'interrupted') return [runWord(status), 'What it had downloaded is kept. Start it again for the rest.'];
  // A playlist that couldn't be read has no songs in the counts
  const lists = Object.values(liveState.providers).flatMap(p => Object.values(p.links)).filter(l => l.code === 1).length;
  if (!c.total) {
    return status === 'failed'
      ? [lists ? `Finished, with ${n(lists, 'playlist')} failed` : 'The run failed', 'The run log at the bottom says why.']
      : [runWord(status), 'No songs were counted.'];
  }
  let title = runWord(status);
  let said = '';
  if (status === 'failed') { said = 'lists'; title = lists ? `Finished, with ${n(lists, 'playlist')} failed` : 'The run failed'; }
  else if (status === 'partial' && c.failed) { said = 'failed'; title = `Finished, with ${n(c.failed, 'song')} failed`; }
  else if (status === 'partial' && c.pending) { said = 'pending'; title = `Finished, with ${n(c.pending, 'song')} still to do`; }
  else if (status === 'partial') title = 'Finished';
  const parts = [c.done === c.total ? `All ${c.total.toLocaleString()} are downloaded`
    : `${c.done.toLocaleString()} of ${c.total.toLocaleString()} are downloaded`];
  if (c.failed && said !== 'failed') parts.push(`${c.failed.toLocaleString()} failed`);
  if (c.pending && said !== 'pending') parts.push(`${are(c.pending)} still to do`);
  if (c.unavailable) parts.push(`${are(c.unavailable)} gone at the source`);
  const more = lists && said !== 'lists' ? ` ${n(lists, 'playlist')} failed.` : '';
  const next = status === 'cancelled' && c.pending ? ' The next run carries on from there.' : '';
  return [title, `${c.new ? n(c.new, 'new song') : 'No new songs'}. ${parts.join(', ')}.${more}${next}`];
}
// When there is nothing of it left to show: one line, from the history
function renderLastRun(s) {
  const job = !s.running && !attachedJobId && !s.last_job_id ? s.last_run : null;
  $('last-run').hidden = !job;
  if (!job) return;
  const [title] = runEndWords({ status: job.status, counts: job });
  setText($('last-run'), `Last run, ${fmtWhen(job.finished_at || job.started_at)}: ${title[0].toLowerCase() + title.slice(1)}.`);
}
function inWords(sec) {
  if (sec < 60) return plural(Math.max(1, Math.round(sec)), 'second');
  const min = Math.round(sec / 60), h = Math.floor(min / 60);
  if (!h) return plural(min, 'minute');
  return h < 24 ? plural(h, 'hour') + (min % 60 ? ' ' + plural(min % 60, 'minute') : '') : plural(Math.floor(h / 24), 'day');
}
function renderRunEndTime() {
  if (!runEnd) return;
  const { status, started_at: from, finished_at: to } = runEnd;
  const past = to ? Date.now() / 1000 - to : 0;
  const how = status === 'cancelled' ? 'stopped' : 'finished';
  setText($('run-end-when'), !to ? '' : `${liveState.past ? 'Last run, ' + how : how[0].toUpperCase() + how.slice(1)} `
    + (past < 60 ? 'just now' : `${inWords(past)} ago`) + (from ? `, took ${inWords(to - from)}` : ''));
}
$('btn-show-failed').addEventListener('click', async () => {
  try { renderReport(await api('/api/report/failed')); } catch (e) { toast(e.message, 'bad'); return; }
  selectTab('library');
  showReport(true);
  $('btn-report').focus();        // the button that was pressed is on a hidden tab now
});
// This run's playlists only. The Library has a button for each of the others.
$('btn-retry-run').addEventListener('click', () => launchOnce($('btn-retry-run'), async () => {
  let report;
  try { report = await api('/api/report/failed'); } catch (e) { toast(e.message, 'bad'); return; }
  const ran = liveState.providers;
  const again = report.filter(g => ((ran[g.provider] || {}).links || {})[g.url] && g.tracks.some(t => t.status === 'failed'));
  if (again.length) await retryAndRun(again);
  else toast('None of these playlists has failed songs any more.');
}));

// Suggestions a run ends with (e.g. "update yt-dlp"), shown under the Live
// heading with a way to act on them.
function showAdvice(list) { showNotices($('run-advice'), list); }

// YouTube refuses a guest (#367). It stays after the run, until an account is linked
function showYoutubeRefused(d) {
  $('yt-refused').hidden = !d;
  setText($('yt-refused-text'), !d ? '' : d.linked ? 'YouTube no longer accepts the account you linked, so songs download as a guest again.'
    : 'YouTube refuses this connection for now. A linked account often helps.');
  setText($('btn-yt-refused'), d && d.linked ? 'Link again' : 'Link YouTube');
}
$('btn-yt-refused').addEventListener('click', () => {
  selectTab('system');
  $('yt-heading').scrollIntoView({ block: 'center' });
  $('yt-heading').focus({ preventScroll: true });
});

$('btn-cancel').addEventListener('click', async () => {
  if (!lastStatus || !lastStatus.current_job_id) return;
  setRunStatus('stopping');         // #run-status reads itself out
  $('live-heading').focus();        // the Stop button is off now
  try { await api('/api/jobs/' + lastStatus.current_job_id, { method: 'DELETE' }); }
  catch (e) {
    toast(e.message, 'bad');
    setRunStatus('running');        // it didn't stop: let Stop be pressed again
    pollStatus();                   // unless it had just ended by itself
  }
});

// ── Live: DOM ───────────────────────────────────────────────────────────
// Nodes are built once and patched in place: rebuilding restarted every CSS
// transition and was the old "flashing". Track rows are only built when a
// playlist is expanded — 5k rows up front made big runs heavy.

let renderTimer = null;
function scheduleRender() {
  if (renderTimer) return;
  renderTimer = setTimeout(() => { renderTimer = null; syncAccordion(); }, 120);
}

const domCache = { providers: {} };
const trackListCache = {};
let uid = 0;

function resetLiveDOM() {
  for (const k of Object.keys(domCache.providers)) delete domCache.providers[k];
  for (const k of Object.keys(trackListCache)) delete trackListCache[k];
  $('provider-accordion').textContent = '';
}

// Records from before #209 say "Download failed", which only repeats the status.
function reason(t) {
  if (t.error && t.error !== 'Download failed') return t.error;
  return t.status === 'failed' ? 'It failed without giving a reason' : 'Not available at the source';
}
function trackNote(t) {
  if (t.status === 'pending' && t.waiting) return t.waiting;
  if (t.status === 'downloading' && t.picked) return t.picked;
  if (t.status === 'failed' || t.status === 'unavailable') return reason(t);
  if (t.match && t.match.by_hand) return `You chose “${t.match.title}”`;
  if (t.recovered && t.match) {
    const heard = t.match.heard && t.match.heard.as;       // src/acoustid.py
    return `From YouTube: “${t.match.title}” · ` + (heard ? `may be the wrong song, it sounds like “${heard}”`
      : `${Math.round(t.match.score * 100)}% match`);
  }
  if (t.recovered) return 'Recovered by searching YouTube after spotdl’s match failed';
  if (t.copied) return 'Copied from another playlist that already had it';
  return '';
}

function buildTrackList(at, id) {
  const info = at.info, tracks = info.tracks || [];
  const el = mk('div', 'track-list');
  el.id = id;
  el.tabIndex = 0;                // it scrolls, so the keyboard has to be able to get to it
  el.setAttribute('role', 'region');
  el.setAttribute('aria-label', `Tracks of ${info.name || 'the playlist'}`);
  const header = mk('div', 'track-head');
  el.appendChild(header);
  const rows = {};
  const frag = document.createDocumentFragment();
  for (const t of tracks) {
    const row = mk('div', 'trk');
    row.dataset.s = t.status || 'pending';
    const ic = icon(trackState(t).icon);
    const sr = mk('span', 'sr-only', trackState(t).track);
    const num = mk('span', 'trk-num num', String(t.num));
    const title = mk('span', 'trk-title', t.title || '');
    const artist = mk('span', 'trk-artist', (t.artists || []).join(', '));
    const note = mk('span', 'trk-note', trackNote(t));
    note.hidden = !note.textContent;
    row.append(ic, sr, num, title, artist, note);
    frag.appendChild(row);
    rows[t.num] = { row, ic, sr, title, note, arrow: null };
    fitArrow(at, rows[t.num], t);
  }
  el.appendChild(frag);
  el.classList.toggle('has-panel', panelsOf(info).size > 0);
  return { at, el, header, rows };
}

function getTrackList(provider, linkId, info, id) {
  const key = provider + '|' + linkId;
  const sig = (info.tracks || []).length + ':' + (info._trackSigSalt || 0);
  let entry = trackListCache[key];
  if (!entry || entry.sig !== sig) {
    const had = document.activeElement;
    const fresh = buildTrackList({ provider, link: linkId, info }, id);
    fresh.sig = sig;
    if (entry && entry.el.parentNode) entry.el.parentNode.replaceChild(fresh.el, entry.el);
    trackListCache[key] = entry = fresh;
    if (had !== document.activeElement && fresh.el.contains(had)) had.focus();      // in a panel that went along
    renderTrackHeader(entry, info);
    missingFirst(entry, info);
  }
  return entry.el;
}

function renderTrackHeader(entry, info) {
  const n = info._counts;
  const parts = [`${n.downloaded} of ${info.tracks.length - (n.ignored || 0)} downloaded`];
  if (n.archived) parts.push(`${n.archived} from earlier runs`);
  if (n.copied) parts.push(`${n.copied} copied from other playlists`);
  if (n.recovered) parts.push(`${n.recovered} found on YouTube`);
  if (n.failed) parts.push(`${n.failed} failed`);
  if (n.unavailable) parts.push(`${n.unavailable} unavailable`);
  if (n.ignored) parts.push(`${n.ignored} ignored`);
  setText(entry.header, parts.join(' · '));
}

function updateTrackStatusDOM(provider, linkId, info) {
  const entry = trackListCache[provider + '|' + linkId];
  if (!entry || !info.tracks) return;
  const dirty = info._dirty;
  if (dirty && dirty.size) {
    for (const num of dirty) {
      const ref = entry.rows[num];
      const t = info.tracks[num - 1];
      if (!ref || !t) continue;
      const s = t.status || 'pending';
      if (ref.row.dataset.s !== s) ref.row.dataset.s = s;
      setIcon(ref.ic, trackState(t).icon);
      setText(ref.sr, trackState(t).track);
      if (t.title) setText(ref.title, t.title);
      const note = trackNote(t);
      setText(ref.note, note);
      ref.note.hidden = !note;
      fitArrow(entry.at, ref, t);
    }
    dirty.clear();
  }
  renderTrackHeader(entry, info);
  missingFirst(entry, info);
}

function ensureProviderSection(p) {
  let entry = domCache.providers[p];
  if (entry) return entry;
  const root = $('provider-accordion');
  const empty = root.querySelector('.empty');
  if (empty) empty.remove();

  const section = mk('section', 'lane');
  section.dataset.provider = p;
  const head = mk('h2', 'lane-head');
  const toggle = mk('button', 'lane-toggle');
  toggle.type = 'button';
  const bodyId = 'lane-' + p;
  toggle.setAttribute('aria-controls', bodyId);
  toggle.setAttribute('aria-expanded', 'true');
  toggle.append(icon('chevron'), brandMark(p, 18), mk('span', '', (PROVIDER_BRANDS[p] || {}).label || p));
  toggle.addEventListener('click', () => toggleProvider(p));
  const stats = mk('span', 'lane-stats num');
  const rate = mk('span', 'lane-rate');
  const state = mk('span', 'lane-state');
  head.append(toggle, stats, rate, state);
  const body = mk('div', 'lane-body');
  body.id = bodyId;
  section.append(head, body);

  // Stable provider order regardless of which reports first.
  const idx = PROVIDER_ORDER.indexOf(p);
  const after = Array.from(root.children).find(s => PROVIDER_ORDER.indexOf(s.dataset.provider) > idx);
  root.insertBefore(section, after || null);

  entry = { section, body, toggle, stats, rate, state, cards: {} };
  domCache.providers[p] = entry;
  return entry;
}

function ensureCard(provider, linkId) {
  const pEntry = ensureProviderSection(provider);
  let card = pEntry.cards[linkId];
  if (card) return card;
  const n = ++uid;

  const root = mk('article', 'pl-row');
  const line = mk('div', 'pl-line');
  const toggle = mk('button', 'icon-btn pl-toggle');
  toggle.type = 'button';
  toggle.setAttribute('aria-expanded', 'false');
  toggle.setAttribute('aria-controls', 'tracks-' + n);
  toggle.appendChild(icon('chevron'));
  toggle.addEventListener('click', () => toggleTracks(provider, linkId));

  const main = mk('div', 'pl-main');
  const name = /^https?:\/\//i.test(linkId) ? extLink(linkId, '', 'pl-name') : mk('a', 'pl-name');
  name.id = 'pl-' + n;
  root.setAttribute('aria-labelledby', name.id);
  const sub = mk('div', 'pl-sub');
  const state = mk('span', 'pl-state');
  const stateIcon = icon('clock');
  const stateText = mk('span');
  state.append(stateIcon, stateText);
  const now = mk('span', 'pl-now');
  sub.append(state, now);
  main.append(name, sub);

  const progress = mk('div', 'progress');
  const bar = mk('div', 'bar');
  bar.setAttribute('role', 'progressbar');
  bar.setAttribute('aria-labelledby', name.id);
  const fill = mk('div', 'fill');
  bar.appendChild(fill);
  const count = mk('span', 'num');
  progress.append(bar, count);

  const logBtn = mk('button', 'icon-btn');
  logBtn.type = 'button';
  logBtn.setAttribute('aria-expanded', 'false');
  logBtn.setAttribute('aria-controls', 'log-' + n);
  logBtn.appendChild(icon('terminal'));
  logBtn.addEventListener('click', () => togglePlaylistLog(provider, linkId));

  line.append(toggle, main, progress, logBtn);
  const logPane = mk('pre', 'pl-log-pane');
  logPane.id = 'log-' + n;
  logPane.hidden = true;
  logPane.tabIndex = 0;
  root.append(line, logPane);
  pEntry.body.appendChild(root);

  card = { root, toggle, name, stateIcon, stateText, now, bar, fill, count, logBtn, logPane, tracksId: 'tracks-' + n };
  pEntry.cards[linkId] = card;
  return card;
}

// ── About how long is left (#297) ───────────────────────────────────────

// How far the server's clock is ahead of this one's, in ms. A phone's can be minutes off.
let clockAhead = 0;
function happenedAt(d) { return d.ts ? d.ts * 1000 - clockAhead : Date.now(); }
// A service's own clock, which stands still during a cooldown: a pause isn't its pace
function paceTime(p, at) { return at - (p.paused || 0) + Math.max(0, (p.cooldownUntil || 0) - at); }
function songEnded(p, at) {
  p.ends = p.ends || [];
  p.ends.push(paceTime(p, at));
  if (p.ends.length > 20) p.ends.shift();
}
function coolDown(p, at, ms) {
  const until = Math.max(p.cooldownUntil || 0, at + ms);
  p.paused = (p.paused || 0) + until - Math.max(at, p.cooldownUntil || 0);
  p.cooldownUntil = until;
}
// In ms, or null while there is too little to go on
function timeLeft(p, at, left) {
  const ends = p.ends || [], n = ends.length, now = paceTime(p, at);
  if (!left || n < 5 || now - ends[0] < 30000) return null;
  // The second one when nothing has ended for a while: then it is slower than it was
  const each = Math.max((ends[n - 1] - ends[0]) / (n - 1), (now - ends[0]) / n);
  return each * left + Math.max(0, (p.cooldownUntil || 0) - at);
}
function timeWords(ms, more) {
  const min = ms / 60000, by = min < 9.5 ? 1 : min < 57.5 ? 5 : 30;
  const n = Math.max(1, Math.round(min / by) * by), h = Math.floor(n / 60);
  const time = n === 1 ? 'a minute' : n < 60 ? `${n} min` : `${h} h` + (n % 60 ? ` ${n % 60} min` : '');
  return `${more ? 'over' : 'about'} ${time} left`;
}
// What a run still has to do of a playlist. One that failed in this run had its turn.
function stillToDo(info) {
  if (info.status !== 'running' && info.status !== 'pending') return 0;
  const n = info._counts || {};
  return Math.max(0, wanted(info) - (n.downloaded || 0) - (n.unavailable || 0) - (info._gaveUp || 0));
}

function syncAccordion() {
  drawTab();
  const provs = liveState.providers;
  const root = $('provider-accordion');
  if (!Object.keys(provs).length) {
    if (!root.firstChild) root.appendChild(mk('p', 'empty', 'Nothing running. Start a download from Links.'));
    return;
  }
  for (const p of PROVIDER_ORDER) {
    const data = provs[p];
    if (!data || !Object.keys(data.links).length) continue;
    const pEntry = ensureProviderSection(p);
    const links = Object.values(data.links);
    const count = s => links.filter(l => l.status === s).length;
    const running = count('running'), pending = count('pending'), done = count('completed');
    const failed = count('failed'), incomplete = count('partial') + count('cancelled'), gone = count('gone');
    const totalTracks = links.reduce((s, l) => s + wanted(l), 0);
    const doneTracks = links.reduce((s, l) => s + (l.status === 'completed' ? (wanted(l) || l.tracks_done || 0) : (l.tracks_done || 0)), 0);

    const expanded = data.expanded !== false;
    setAttr(pEntry.toggle, 'aria-expanded', String(expanded));
    pEntry.body.hidden = !expanded;
    setText(pEntry.stats, `${doneTracks}/${totalTracks || '?'} tracks`);

    const coolLeft = (data.cooldownUntil || 0) - Date.now();
    const ms = runState === 'running' ? timeLeft(data, Date.now(), links.reduce((s, l) => s + stillToDo(l), 0)) : null;
    const left = ms === null ? '' : timeWords(ms, links.some(l => l.status === 'pending' && !l.tracks_total));
    if (coolLeft > 0) {
      pEntry.rate.className = 'lane-rate cooling';
      setText(pEntry.rate, `Rate-limited${data.cooldownReason || ''} — resuming in ${fmtClock(coolLeft)}` + (data.rate ? ` at ${Math.round(data.rate)}/min` : '') + (left && ` · ${left}`));
    } else {
      pEntry.rate.className = 'lane-rate';
      setText(pEntry.rate, [data.rate && `${Math.round(data.rate)} tracks/min`, data.rate && data.workers && `${data.workers} at a time`, left].filter(Boolean).join(' · '));
    }

    const [state, label] = running ? ['running', `${running} downloading`]
      : pending ? ['pending', `${pending} queued`]
      : failed && !done ? ['failed', `${failed} failed`]
      : incomplete ? ['partial', `${incomplete} not finished`]
      : gone ? ['completed', (done ? `${done}/${links.length - gone} done · ` : '') + `${gone} gone`]
      : ['completed', `${done}/${links.length} done`];
    pEntry.state.className = 'lane-state ' + state;
    setText(pEntry.state, label);

    for (const [linkId, info] of Object.entries(data.links)) {
      const card = ensureCard(p, linkId);
      const tracks = info.tracks || [];
      const hasTracks = tracks.length > 0;
      setAttr(card.root, 'data-state', info.status);
      setText(card.name, info.name || linkId);

      const left = hasTracks ? tracks.length - info._counts.downloaded - (info._counts.unavailable || 0) - (info._counts.ignored || 0) : 0;
      const shown = STATES[info.status] || STATES.pending;
      setIcon(card.stateIcon, shown.icon);
      setText(card.stateText, info.status === 'partial' ? `${left ? `${left} to do` : 'Not finished'} — run again to finish`
        : info.status === 'cancelled' ? `Stopped — ${left} to do` : shown.playlist);
      setText(card.now, info.status === 'running' && info.current_title ? info.current_title : '');

      const total = wanted(info);
      const pct = total > 0
        ? Math.min(100, Math.round((info.tracks_done || 0) / total * 100))
        : (info.status === 'completed' ? 100 : 0);
      setWidth(card.fill, pct);
      setAttr(card.bar, 'aria-valuenow', String(pct));
      setAttr(card.bar, 'aria-valuetext', `${info.tracks_done || 0} of ${total || 'an unknown number of'} tracks`);
      setText(card.count, `${info.tracks_done || 0}/${total || '?'}`);

      card.toggle.disabled = !hasTracks;
      const label2 = info.name || 'playlist';
      setAttr(card.toggle, 'aria-label', (info.expanded ? 'Hide' : 'Show') + ` tracks of ${label2}`);
      setAttr(card.logBtn, 'aria-label', `Log for ${label2}`);
      if (hasTracks && info.expanded) {
        const listEl = getTrackList(p, linkId, info, card.tracksId);
        if (listEl.parentNode !== card.root) card.root.appendChild(listEl);
        listEl.hidden = false;
      }
    }
  }
}

function toggleProvider(p) {
  const data = liveState.providers[p];
  if (!data) return;
  data.expanded = data.expanded === false;
  syncAccordion();
}
function toggleTracks(provider, linkId) {
  const info = liveState.providers[provider]?.links[linkId];
  if (!info || !(info.tracks || []).length) return;
  info.expanded = !info.expanded;
  const card = domCache.providers[provider]?.cards[linkId];
  if (!card) return;
  setAttr(card.toggle, 'aria-expanded', String(info.expanded));
  if (info.expanded) {
    const listEl = getTrackList(provider, linkId, info, card.tracksId);
    if (listEl.parentNode !== card.root) card.root.appendChild(listEl);
    listEl.hidden = false;
    if (info._dirty) { info._dirty.clear(); }
  } else {
    const entry = trackListCache[provider + '|' + linkId];
    if (entry) entry.el.hidden = true;
  }
  syncAccordion();
}
function togglePlaylistLog(provider, linkId) {
  const info = liveState.providers[provider]?.links[linkId];
  const card = domCache.providers[provider]?.cards[linkId];
  if (!info || !card) return;
  info.logsOpen = !info.logsOpen;
  setAttr(card.logBtn, 'aria-expanded', String(info.logsOpen));
  card.logPane.hidden = !info.logsOpen;
  if (info.logsOpen) {
    card.logPane.textContent = (info.logs || []).join('\n') || 'No output yet.';
    card.logPane.scrollTop = card.logPane.scrollHeight;
  }
}

// One shared ticker drives every cooldown countdown, stopping itself after.
let cooldownTicker = null;
function startCooldownTicker() {
  if (cooldownTicker) return;
  cooldownTicker = setInterval(() => {
    const any = Object.values(liveState.providers).some(p => (p.cooldownUntil || 0) > Date.now());
    syncAccordion();
    if (!any) { clearInterval(cooldownTicker); cooldownTicker = null; }
  }, 1000);
}
