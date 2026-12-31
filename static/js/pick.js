// The Live tab: a song that is missing opens to the matches found for it, and one of them
// can be downloaded instead (#356). While the run is going, the server keeps it in line.
'use strict';

// Everything a person still misses: it failed, it is gone at its source, or it waits for the match they picked.
function isMissing(t) { return !!t.key && (t.status === 'failed' || t.status === 'unavailable' || (t.status === 'pending' && !!t.waiting)); }
function isOver(info) { return info.status !== 'running' && info.status !== 'pending'; }
// "The link you pasted" has no title of its own
function theOne(title) { return title ? `“${title}”` : 'the link you pasted'; }

// ── What the run says of a picked song ──────────────────────────────────

// These name the song by its key: Spotify's events know its id or title only, and a playlist can have two of those.
function applyPickEvent(info, d) {
  const i = info._keyIndex ? info._keyIndex.get(d.key) : undefined;
  const t = i === undefined ? null : info.tracks[i];
  const inLine = info._inLine || (info._inLine = new Map());
  if (d.event === 'track_waiting') inLine.set(d.key, d.title); else inLine.delete(d.key);
  if (!t) return;
  t.waiting = '';
  t.picked = '';
  if (d.event === 'track_waiting') waitInLine(info, t);
  else if (d.event === 'track_picked') {
    t.picked = `Downloading ${theOne(d.title)}`;
    changeTrack(info, t, { status: 'downloading' });
  } else if (d.event === 'track_complete') {
    t.match = d.match;
    t.error = '';
    changeTrack(info, t, { status: 'downloaded', recovered: false, copied: false, archived: false });
  } else if (d.event === 'track_failed') {
    t.error = d.error || '';
    changeTrack(info, t, { status: d.unavailable ? 'unavailable' : 'failed' });
  }
  info._dirty.add(t.num);
  // Only what was picked on this page: a refreshed one replays the whole run
  if (info._asked && info._asked.has(d.key) && (d.event === 'track_complete' || d.event === 'track_failed')) {
    info._asked.delete(d.key);
    announce(d.event === 'track_complete' ? `“${t.title}” is downloaded.` : `“${t.title}”: ${t.error}`);
  }
}
function waitInLine(info, t) {
  const title = info._inLine.get(t.key);
  t.waiting = isOver(info) ? `Next in line: ${theOne(title)}`
    : `Next in line: ${theOne(title)} downloads when the other songs of this playlist are done`;
  changeTrack(info, t, { status: 'pending' });
  info._dirty.add(t.num);
}
// A new track list for the playlist, or its own service's word on a song: what was picked still waits.
function keepInLine(info) {
  if (info._inLine) for (const t of info.tracks) if (info._inLine.has(t.key)) waitInLine(info, t);
}
// Stop was pressed before its turn: the server keeps it on the song.
function leaveForNextRun(info) {
  if (!info._inLine || !info.tracks) return;
  for (const t of info.tracks) {
    if (!info._inLine.has(t.key) || !t.waiting) continue;
    t.waiting = `The next run downloads ${theOne(info._inLine.get(t.key))}`;
    info._dirty.add(t.num);
  }
}

// ── The arrow, and what it opens ────────────────────────────────────────

// Panels by the song's key. They outlive the rows, which are built again when the playlist's list is.
function panelsOf(info) { return info._panels || (info._panels = new Map()); }

function fitArrow(at, ref, t) {
  const p = panelsOf(at.info).get(t.key);
  const wants = isMissing(t) || !!(p && p.busy);
  const inIt = () => p && p.el.contains(document.activeElement);
  if (wants && !ref.arrow) {
    const b = mk('button', 'icon-btn trk-open');
    b.type = 'button';
    b.setAttribute('aria-expanded', String(!!p));
    b.setAttribute('aria-label', `Matches for ${t.title}`);
    b.appendChild(icon('chevron'));
    b.addEventListener('click', () => (panelsOf(at.info).has(t.key) ? closePanel(at, t) : openPanel(at, t)));
    ref.row.classList.add('has-open');
    ref.row.appendChild(b);
    ref.arrow = b;
    if (p) { b.setAttribute('aria-controls', p.el.id); ref.row.after(p.el); }
  } else if (!wants && (ref.arrow || p)) {
    const near = inIt() || (ref.arrow && ref.arrow === document.activeElement);
    closePanel(at, t);
    if (!ref.arrow) return;
    ref.arrow.remove();
    ref.arrow = null;
    ref.row.classList.remove('has-open');
    if (near) focusNextMissing(at, ref.row);
  }
}
function focusNextMissing(at, row) {
  const list = trackListCache[at.provider + '|' + at.link].el;
  const arrows = [...list.querySelectorAll('.trk-open')];
  (arrows.find(a => row.compareDocumentPosition(a) & Node.DOCUMENT_POSITION_FOLLOWING) || arrows[0] || list).focus();
}
function rowOf(at, t) { return (trackListCache[at.provider + '|' + at.link] || { rows: {} }).rows[t.num]; }

function closePanel(at, t) {
  const p = panelsOf(at.info).get(t.key), ref = rowOf(at, t);
  if (!p) return;
  panelsOf(at.info).delete(t.key);
  p.el.remove();
  const list = trackListCache[at.provider + '|' + at.link];
  if (list) list.el.classList.toggle('has-panel', panelsOf(at.info).size > 0);
  if (ref && ref.arrow) { setAttr(ref.arrow, 'aria-expanded', 'false'); ref.arrow.removeAttribute('aria-controls'); }
}
function openPanel(at, t) {
  const ref = rowOf(at, t), el = mk('div', 'near');
  el.id = 'near-' + (++uid);
  el.setAttribute('role', 'group');
  el.setAttribute('aria-label', `Matches for ${t.title}`);
  panelsOf(at.info).set(t.key, { el, busy: false, url: '', title: '' });
  setAttr(ref.arrow, 'aria-expanded', 'true');
  setAttr(ref.arrow, 'aria-controls', el.id);
  ref.row.after(el);
  ref.row.parentNode.classList.add('has-panel');
  if (t.found) { drawPanel(at, t); bringIntoSight(at, t); } else lookForMatches(at, t, false);
}

async function lookForMatches(at, t, again) {
  const p = panelsOf(at.info).get(t.key);
  const had = p.el.contains(document.activeElement);
  const wait = mk('p', 'near-say', again ? 'Searching YouTube again…' : 'Looking for matches…');
  p.el.replaceChildren(wait);
  if (had) { wait.tabIndex = -1; wait.focus(); }        // the button that was pressed is gone
  else announce(wait.textContent);
  let wrong = '';
  try {
    t.found = await api('/api/live/matches', { method: 'POST', body: { provider: at.provider, link: at.link, key: t.key, again } });
  } catch (e) { wrong = e.message; }
  if (panelsOf(at.info).get(t.key) !== p) return;         // closed meanwhile
  const here = p.el.contains(document.activeElement);
  drawPanel(at, t, wrong);
  bringIntoSight(at, t);
  if (here) (p.el.querySelector('input:checked') || p.el.querySelector('button, input')).focus();
  if (!wrong) announce(t.found.candidates.length ? `${t.found.candidates.length} found for ${t.title}` : `YouTube has nothing like ${t.title}`);
}

function drawPanel(at, t, wrong) {
  const p = panelsOf(at.info).get(t.key), found = t.found || { candidates: [] };
  p.el.textContent = '';
  const again = linkButton('Search again', () => lookForMatches(at, t, true));
  const say = mk('p', 'near-wrong');
  say.setAttribute('role', 'alert');
  p.say = say;
  if (!found.candidates.length) {
    if (!wrong) p.el.appendChild(mk('p', 'near-say', 'YouTube has nothing like this song. Do you know where it is? Paste its link.'));
    p.el.append(say, linkField(at, t), doRow(again));
    if (wrong) setText(say, wrong);
    return;
  }
  const box = mk('fieldset', 'near-list');
  const want = [found.artist, found.length ? fmtClock(found.length * 1000) : ''].filter(Boolean).join(', ');
  box.appendChild(mk('legend', 'near-say', (want ? `You want: ${want}. ` : '') + 'Pick the closest one:'));
  found.candidates.forEach((c, i) => {
    const row = mk('div', 'near-one'), label = mk('label'), radio = mk('input'), text = mk('span');
    radio.type = 'radio';
    radio.name = p.el.id;
    radio.checked = c.url === p.url || (!i && !found.candidates.some(o => o.url === p.url));
    const mark = () => { p.url = c.url; p.title = c.title; for (const r of box.querySelectorAll('.near-one')) r.classList.toggle('on', r === row); };
    if (radio.checked) { p.url = c.url; p.title = c.title; row.classList.add('on'); }
    radio.addEventListener('change', mark);
    const about = [c.score ? `${Math.round(c.score * 100)}% match` : '', c.channel, c.length ? fmtClock(c.length * 1000) : '',
      c.differs ? c.differs[0].toLowerCase() + c.differs.slice(1) : ''];
    text.append(mk('span', 'near-title', c.title), mk('span', 'near-about', about.filter(Boolean).join(' · ')));
    label.append(radio, text);
    const listen = extLink(c.url, 'Listen');
    listen.setAttribute('aria-label', `Listen to ${c.title} on YouTube`);
    row.append(label, listen);
    box.appendChild(row);
  });
  const go = mk('button', 'btn btn-primary', 'Retry with this one');
  go.type = 'button';
  go.addEventListener('click', () => retryWith(at, t, p.url, p.title, go));
  const paste = linkButton('Paste a link', () => {
    const field = linkField(at, t);
    p.el.appendChild(field);
    paste.remove();
    field.querySelector('input').focus();
  });
  p.el.append(box, say, doRow(go, again, paste));
  if (wrong) setText(say, wrong);
}
// Its list scrolls by itself, and the last song on the screen opened out of sight.
function bringIntoSight(at, t) {
  const list = trackListCache[at.provider + '|' + at.link], p = panelsOf(at.info).get(t.key), ref = rowOf(at, t);
  const box = list.el.getBoundingClientRect(), below = p.el.getBoundingClientRect().bottom - box.bottom;
  const room = ref.row.getBoundingClientRect().top - box.top - list.header.offsetHeight;
  if (below > 0) list.el.scrollTop += Math.min(below, room);
}
function linkButton(words, press) {
  const b = mk('button', 'as-link', words);
  b.type = 'button';
  b.addEventListener('click', press);
  return b;
}
function doRow(...what) { const d = mk('div', 'near-do'); d.append(...what); return d; }
function linkField(at, t) {
  const row = mk('div', 'near-link'), field = mk('input'), go = mk('button', 'btn', 'Retry with this link');
  field.type = 'url';
  field.placeholder = 'YouTube or SoundCloud link';
  field.setAttribute('aria-label', `Link to ${t.title}`);
  go.type = 'button';
  const send = () => { if (field.value.trim()) retryWith(at, t, field.value.trim(), '', go); else field.focus(); };
  go.addEventListener('click', send);
  field.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); send(); } });
  row.append(field, go);
  return row;
}

async function retryWith(at, t, url, title, button) {
  const p = panelsOf(at.info).get(t.key);
  if (p.busy) return;
  const was = { status: t.status, error: t.error }, words = button.textContent;
  const controls = [...p.el.querySelectorAll('button, input')], list = trackListCache[at.provider + '|' + at.link].el;
  const tell = d => handleLiveEvent({ type: 'track.progress', provider: at.provider, link: at.link, key: t.key, ...d });
  // In line, it is the run that says what happens to it
  const now = !isBusy();
  p.busy = true;
  setText(p.say, '');
  // Not `disabled`, which would lose the keyboard's place
  for (const c of controls) { c.setAttribute('aria-disabled', 'true'); if (c !== button) c.disabled = true; }
  if (now) { setText(button, 'Downloading…'); tell({ event: 'track_picked', title }); announce(`Downloading ${theOne(title)}. Only this song.`); }
  (at.info._asked || (at.info._asked = new Set())).add(t.key);
  let r;
  try {
    r = await api('/api/live/retry', { method: 'POST', body: { provider: at.provider, link: at.link, key: t.key, url, title, job: attachedJobId || '', ...selectedSound() } });
  } catch (e) {
    at.info._asked.delete(t.key);
    p.busy = false;
    if (now) tell({ event: 'track_failed', error: was.error, unavailable: was.status === 'unavailable' });
    for (const c of controls) { c.disabled = false; c.removeAttribute('aria-disabled'); }
    setText(button, words);
    setText(p.say, e.message);
    return;
  }
  p.busy = false;
  if (r.waiting) {
    if (now) tell({ event: 'track_waiting', title });       // a run began just now
    closePanel(at, t);
    const ref = rowOf(at, t);
    (ref && ref.arrow ? ref.arrow : list).focus();
    announce(`“${t.title}” is in line.`);
    return;
  }
  tell({ event: 'track_complete', match: r.match });
  if (r.complete) handleLiveEvent({ type: 'link.complete', provider: at.provider, link: at.link, code: 0 });
  countOneMore(was.status);
  libraryStale = true;
}
// How the run ended, on top of the tab: with this song in it now. The server does the same (_one_more).
function countOneMore(was) {
  if (!runEnd || !runEnd.counts || !runEnd.counts[was]) return;
  const c = { ...runEnd.counts, [was]: runEnd.counts[was] - 1, done: (runEnd.counts.done || 0) + 1, new: (runEnd.counts.new || 0) + 1 };
  showRunEnd({ ...runEnd, counts: c, status: runEnd.status === 'partial' && !c.failed && !c.pending ? 'completed' : runEnd.status });
}

// ── The missing songs first ─────────────────────────────────────────────

// Once a playlist is done. Eleven rows fit in its list, so an x at 63 of 95 was off the screen.
// They stay where they are after that: a song that is downloaded gets its tick on the spot.
function missingFirst(entry, info) {
  if (entry.placed || !isOver(info)) return;
  entry.placed = true;
  const first = [...info.tracks.filter(t => isMissing(t) && t.status !== 'unavailable'), ...info.tracks.filter(t => t.status === 'unavailable')];
  const rest = info.tracks.length - first.length;
  if (!first.length || !rest) return;
  const had = document.activeElement;
  const rows = first.flatMap(t => [entry.rows[t.num].row, ...(panelsOf(info).has(t.key) ? [panelsOf(info).get(t.key).el] : [])]);
  entry.header.after(...rows, mk('h3', 'trk-rest', `The other ${rest.toLocaleString()}`));
  if (had !== document.activeElement && entry.el.contains(had)) had.focus();      // moving a row takes the keyboard off it
}
