// The Library tab: the playlists, several at once, failed songs and the matches to check.
'use strict';

// ── Library ─────────────────────────────────────────────────────────────

let libItems = [];
let libraryStale = true;

async function loadLibrary(force) {
  if (!force && !libraryStale && libItems.length) { renderLibrary(); return; }
  try {
    const [d] = await Promise.all([api('/api/library'), loadGroups()]);
    libItems = d.items;
    libraryStale = false;
    let totals = `${plural(d.items.length, 'playlist')} · ${d.total_files.toLocaleString()} tracks · ${fmtBytes(d.total_bytes)}`;
    if (d.removed_files) totals += ` · ${plural(d.removed_files, 'removed song')} kept in _removed`;
    setText($('lib-totals'), totals);
  } catch (e) { toast(e.message, 'bad'); return; }
  renderFirstSteps();
  renderLibrary();
  loadReportCount();
  loadMatches();
}

function renderLibrary() {
  const root = $('file-list');
  // Built again after every reset: without this the keyboard was back at the top
  // of the page each time, 20 rows away (#204).
  const at = root.contains(document.activeElement) && document.activeElement;
  const back = at && { row: at.closest('.lib-row')?.dataset.key, what: at.dataset.act };
  drawLibrary(root);
  if (!back) return;
  const row = [...root.children].find(r => back.row && r.dataset.key === back.row);
  const buttons = row ? [...row.querySelectorAll('button:not([disabled]), input')] : [];
  (buttons.find(b => b.dataset.act === back.what) || buttons[0] || $('library-heading')).focus();
}
// Sort and filter (#290), kept like the speed. The server sends the list by name, and
// playlists that are equal stay in that order.
function libraryView(items, sort, show, group) {
  const failures = i => (i.failed || 0) + (i.unavailable || 0);
  const by = { size: i => i.size_bytes || 0, changed: i => i.key ? i.changed_at || 0 : -1, failures }[sort];
  const inIt = i => partsOf(i).some(p => isIn(group || [], p));
  const shown = items.filter(i => show === 'all' || (show === 'failed' ? failures(i) > 0 : show.startsWith('group:') ? inIt(i) : partsOf(i).some(p => p.provider === show)));
  return shown.sort((a, b) => !!b.pinned - !!a.pinned || (by ? by(b) - by(a) : 0));
}
const libView = { sort: 'name', show: 'all' };
for (const name of Object.keys(libView)) {
  try { libView[name] = localStorage.getItem('mm3-lib-' + name) || libView[name]; } catch (_) { /* private mode */ }
  $('lib-' + name).addEventListener('change', e => {
    setView(name, e.target.value);
    const n = $('file-list').querySelectorAll('.lib-row').length;
    if (name === 'show') announce(n ? `${plural(n, 'playlist')} shown` : 'No playlists to show');
  });
}
function setView(name, value) {
  libView[name] = value;
  try { localStorage.setItem('mm3-lib-' + name, value); } catch (_) { /* private mode */ }
  renderLibrary();
}
// Only the services there are. One that was chosen and is gone since would show nothing.
function drawViewChoices() {
  const here = Object.keys(PROVIDER_BRANDS).filter(p => libItems.some(i => partsOf(i).some(x => x.provider === p)));
  const choices = [['all', 'All playlists'], ['failed', 'With failures'], ...here.map(p => [p, PROVIDER_BRANDS[p].label]), ...groupChoices()];
  const select = $('lib-show');
  if (!choices.some(c => c[0] === libView.show)) libView.show = 'all';
  fillSelect(select, choices, libView.show);
  $('lib-sort').value = libView.sort;
  if (!$('lib-sort').value) $('lib-sort').value = libView.sort = 'name';
  $('lib-view').hidden = !libItems.some(i => i.key);
  for (const el of [$('lib-sort'), select]) el.hidden = el.labels[0].hidden = libItems.length < 2;
}
// ── Several playlists at once (#294) ────────────────────────────────────

// A combined playlist is one row (#387), and its buttons are for all the playlists in it.
function targetsOf(items) { return items.flatMap(partsOf).map(p => ({ provider: p.provider, key: p.key })); }
function servicesFor(items) { return [...new Set(items.flatMap(i => i.providers || [i.provider]))]; }
let picking = false;
const picked = new Set();       // "provider/key"
let shownItems = [];
function canPick(it) { return !!(it.key && it.url && !it.gone_at); }
// Only what is on the screen: one that a search hides is never reset with the others
function pickedItems() { return shownItems.filter(i => canPick(i) && picked.has(i.provider + '/' + i.key)); }
function drawPicked() {
  const items = pickedItems(), n = items.length;
  $('pick-bar').hidden = !picking;
  setAttr($('btn-pick'), 'aria-pressed', String(picking));
  if (!picking) return;
  setText($('pick-count'), n ? `${plural(n, 'playlist')} selected` : 'Nothing selected');
  const all = shownItems.filter(canPick).length;
  setText($('pick-all'), n && n === all ? 'Select none' : 'Select all shown');
  $('pick-all').disabled = !all;
  $('pick-run').disabled = !n;
  $('pick-retry').disabled = isBusy() || !items.some(i => i.failed || i.unavailable);
  $('pick-reset').disabled = isBusy() || !n;
}
function setPicking(on) {
  picking = on;
  picked.clear();
  renderLibrary();
  if (on) announce('Choose playlists in the list. The buttons for them are after it.');
}
function endPicking() { setPicking(false); $('btn-pick').focus(); }
$('btn-pick').addEventListener('click', () => setPicking(!picking));
$('pick-done').addEventListener('click', endPicking);
$('panel-library').addEventListener('keydown', e => { if (e.key === 'Escape' && picking && e.target.type !== 'search') endPicking(); });
$('pick-all').addEventListener('click', () => {
  const all = shownItems.filter(canPick), none = pickedItems().length === all.length;
  for (const i of all) picked[none ? 'delete' : 'add'](i.provider + '/' + i.key);
  renderLibrary();
});
$('pick-run').addEventListener('click', () => launchOnce($('pick-run'), async () => {
  const items = pickedItems();
  if (await launchJob(items.map(i => i.url).join('\n'), servicesFor(items))) setPicking(false);
}));
$('pick-retry').addEventListener('click', () => launchOnce($('pick-retry'), async () => {
  if (await retryAndRun(pickedItems().filter(i => i.failed || i.unavailable))) setPicking(false);
}));
$('pick-reset').addEventListener('click', () => {
  const items = pickedItems();
  resetProgress(targetsOf(items), items[0].name);
});

function drawLibrary(root) {
  root.textContent = '';
  drawViewChoices();
  const q = $('lib-search').value.trim().toLowerCase();
  const items = libraryView(libItems, libView.sort, libView.show, groupOf(libView.show.replace(/^group:/, '')))
    .filter(i => (i.name || '').toLowerCase().includes(q) || (i.folder || '').toLowerCase().includes(q)
      || partsOf(i).some(p => (p.name || '').toLowerCase().includes(q)));
  $('btn-reset-all').disabled = !libItems.some(i => i.key) || isBusy();
  shownItems = items;
  $('btn-pick').hidden = !picking && libItems.filter(canPick).length < 2;
  drawPicked();
  if (!items.length) {
    const filtered = libView.show !== 'all';
    const said = mk('p', 'empty', q ? `No ${filtered ? 'shown ' : ''}playlists match that search. ` : libView.show.startsWith('group:') ? 'No playlist of this group is in the Library yet. ' : filtered ? 'No playlist has failures. ' : 'Nothing downloaded yet.');
    if (filtered) {
      const all = mk('button', 'as-link', 'Show all playlists');
      all.type = 'button';
      all.addEventListener('click', () => { setView('show', 'all'); $('lib-show').focus(); });
      said.appendChild(all);
    }
    root.appendChild(said);
    return;
  }
  for (const it of items) root.appendChild(libraryRow(it));
}
let searchTimer = null;
$('lib-search').addEventListener('input', () => {
  renderLibrary();
  clearTimeout(searchTimer);        // said once they stop typing, not at each letter
  searchTimer = setTimeout(() => {
    const n = $('file-list').querySelectorAll('.lib-row').length;
    announce(n ? `${plural(n, 'playlist')} shown` : 'No playlists match that search');
  }, 600);
});

function libraryRow(it) {
  const row = mk('div', 'lib-row');
  row.dataset.key = `${it.provider || ''}/${it.key || it.folder}`;
  row.dataset.state = !it.key || it.gone_at ? 'pending' : it.left ? 'partial' : 'completed';

  if (picking && canPick(it)) {
    const pick = mk('label', 'lib-pick'), box = mk('input'), id = it.provider + '/' + it.key;
    box.type = 'checkbox';
    box.dataset.act = 'pick';
    box.checked = picked.has(id);
    box.setAttribute('aria-label', `Select ${it.name}`);
    box.addEventListener('change', () => { picked[box.checked ? 'add' : 'delete'](id); drawPicked(); });
    pick.appendChild(box);
    row.appendChild(pick);
  } else if (it.cover) {
    const img = mk('img', 'cover');
    img.src = it.cover;
    img.alt = '';
    img.loading = 'lazy';
    row.appendChild(img);
  } else {
    const ph = mk('div', 'cover');
    ph.appendChild(partsOf(it)[0].provider ? brandMark(partsOf(it)[0].provider, 20) : icon('disc'));
    row.appendChild(ph);
  }

  const main = mk('div', 'lib-main');
  const name = mk(it.has_folder ? 'a' : 'span', 'lib-name', it.name || it.folder);
  if (it.has_folder) name.href = '/playlist/' + encodeURIComponent(it.folder);
  name.title = name.textContent;        // a long one is cut
  const head = mk('div', 'lib-head');
  head.appendChild(name);
  if (it.key) {
    const pin = mk('button', 'icon-btn lib-pin');
    pin.type = 'button';
    pin.dataset.act = 'pin';
    pin.appendChild(icon('pin'));
    pin.setAttribute('aria-label', `Pin ${it.name}`);
    pin.setAttribute('aria-pressed', String(!!it.pinned));
    pin.title = it.pinned ? 'Pinned: at the top, and first in a run. Press to unpin' : 'Pin: at the top here, and first in a run';
    pin.addEventListener('click', () => pinPlaylist(it));
    head.appendChild(pin);
  }
  main.appendChild(head);
  const meta = mk('div', 'lib-meta');
  const service = it.parts ? listJoin(servicesOf(it).map(p => PROVIDER_BRANDS[p].label)) : PROVIDER_BRANDS[it.provider]?.label || it.provider;
  if (service) meta.appendChild(mk('span', '', it.parts ? `${plural(it.parts.length, 'playlist')} from ${service}` : service));
  if (it.gone_at) {
    const gone = mk('span', 'left', `Gone at ${service}, deleted or made private. Files kept, runs skip it`);
    meta.appendChild(gone);
  }
  if (it.key) {
    meta.appendChild(mk('span', 'num', `${it.done}/${it.total} done`));
    if (it.pending) meta.appendChild(mk('span', 'left', `${it.pending} to do`));
    if (it.failed) meta.appendChild(mk('span', 'bad', `${it.failed} failed`));
    if (it.unavailable) meta.appendChild(mk('span', '', `${it.unavailable} unavailable`));
    if (it.ignored) meta.appendChild(mk('span', '', `${it.ignored} ignored`));
    if (it.removed) {
      meta.appendChild(mk('span', '', `${it.removed} removed, kept in _removed`));
    }
  } else {
    meta.appendChild(mk('span', '', 'Not tracked yet: that starts with its next run'));
  }
  meta.appendChild(mk('span', 'num', `${plural(it.files, 'file')} · ${fmtBytes(it.size_bytes)}`));
  main.appendChild(meta);
  row.appendChild(main);

  const progress = mk('div', 'progress');
  if (it.key && it.total) {
    const bar = mk('div', 'bar');
    const fill = mk('div', 'fill');
    setWidth(fill, Math.round(it.done / it.total * 100));
    bar.appendChild(fill);
    progress.appendChild(bar);
  }
  row.appendChild(progress);

  const actions = mk('div', 'lib-actions');
  if (it.key && it.url && !picking) {
    const go = mk('button', 'btn btn-sm', it.gone_at ? 'Check again' : it.left ? 'Resume' : 'Check for new');
    go.type = 'button';
    go.dataset.act = 'go';
    const at = ` at ${speedName(selectedSpeed())} speed`;
    go.title = it.gone_at ? `See if the playlist is back at ${service}` : it.left ? `Download the ${plural(it.left, 'track')} still to do${at}` : `Re-check the playlist and fetch anything added since${at}`;
    go.addEventListener('click', () => launchOnce(go, () => launchJob(it.url, servicesFor([it]))));
    actions.appendChild(go);
    if (!it.gone_at && (it.failed || it.unavailable)) {
      const retry = mk('button', 'btn btn-sm btn-ghost', 'Retry failed');
      retry.type = 'button';
      retry.dataset.act = 'retry';
      retry.title = 'Try the failed and unavailable tracks again' + at;
      retry.addEventListener('click', () => launchOnce(retry, () => retryAndRun([it])));
      actions.appendChild(retry);
    }
    if (!it.gone_at) {      // a reset would only forget songs that nothing can download again
      const reset = mk('button', 'btn btn-sm btn-ghost-danger', 'Reset');
      reset.type = 'button';
      reset.dataset.act = 'reset';
      reset.addEventListener('click', () => resetProgress(targetsOf([it]), it.name));
      actions.appendChild(reset);
    }
  }
  // A screen reader's list of buttons said Reset eight times, and not of what (#322)
  for (const b of actions.children) b.setAttribute('aria-label', `${b.textContent}: ${it.name}`);
  row.appendChild(actions);
  return row;
}

// The row moves, and the keyboard with it (renderLibrary). Shown at once, and put back
// when it wasn't kept (#291).
async function pinPlaylist(it) {
  const pinned = !it.pinned;
  it.pinned = pinned;
  renderLibrary();
  announce(pinned ? `${it.name} is pinned: at the top, and first in a run` : `${it.name} is no longer pinned`);
  try {
    for (const p of targetsOf([{ parts: partsOf(it).filter(p => p.url) }])) await api('/api/library/pin', { method: 'PUT', body: { ...p, pinned } });
  } catch (e) {
    it.pinned = !pinned;
    renderLibrary();
    toast(e.message, 'bad');
  }
}

async function retryAndRun(items) {
  try {
    const r = await api('/api/state/retry', { method: 'POST', body: { targets: targetsOf(items) } });
    toast(`Retrying ${plural(r.tracks, 'track')}.`);
  } catch (e) { toast(e.message, 'bad'); return; }
  return launchJob(items.map(i => i.url).join('\n'), servicesFor(items));
}

// Reset keeps the files: each one is replaced only once its re-download has
// completely finished, so a rate-limited run never leaves fewer files.
async function resetProgress(targets, name) {
  const items = libItems.filter(i => i.key && (targets ? partsOf(i).some(p => isIn(targets, p)) : !i.gone_at));
  const songs = items.reduce((s, i) => s + i.done, 0);
  // Two links to one playlist share its folder, so a folder's size can be more than this one's songs.
  const bytes = items.reduce((s, i) => s + (i.files ? i.size_bytes * Math.min(1, i.done / i.files) : 0), 0);
  const cost = songs
    ? `The next run downloads ${songs.toLocaleString()} ${songs === 1 ? 'song' : 'songs'} (about ${fmtBytes(bytes)}) again and replaces the files you have. Each file stays until its replacement has fully downloaded.`
    : 'Nothing here is downloaded yet, so the next run only tries every song again.';
  const ok = await confirmDialog({
    title: !targets ? 'Reset every playlist?' : items.length > 1 ? `Reset ${plural(items.length, 'playlist')}?` : `Reset “${name}”?`,
    body: cost,
    ok: 'Reset',
  });
  if (!ok) return;
  try {
    const r = await api('/api/state/reset', { method: 'POST', body: targets ? { targets } : {} });
    toast(`Reset ${plural(r.reset, 'playlist')}. Run it again to re-download.`);
  } catch (e) { toast(e.message, 'bad'); }
  loadLibrary(true);
}
$('btn-reset-all').addEventListener('click', () => resetProgress(null));

// Failed tracks: what couldn't be downloaded, why, and where to look by hand.
let reportOpen = false;
async function loadReportCount() {
  try {
    const report = await api('/api/report/failed');
    const n = report.reduce((s, r) => s + r.tracks.length, 0);
    setText($('btn-report-label'), n ? `Failed tracks (${n})` : 'Failed tracks');
    const badge = $('failed-count');
    badge.hidden = !n;
    // Said in words, or the tab reads "Library 21". A label on a plain span isn't read (#201).
    setText(badge.firstChild, String(n));
    setText(badge.lastChild, `, ${plural(n, 'failed track')}`);
    if (reportOpen) renderReport(report);
  } catch (_) { /* non-essential */ }
}
function showReport(open) {
  reportOpen = open;
  setAttr($('btn-report'), 'aria-expanded', String(open));
  $('failed-report').hidden = !open;
}
$('btn-report').addEventListener('click', async () => {
  if (reportOpen) { showReport(false); return; }
  // Opened only once there is something to show: a failed request used to
  // leave an empty panel and say nothing.
  try { renderReport(await api('/api/report/failed')); } catch (e) { toast(e.message, 'bad'); return; }
  showReport(true);
});
function renderReport(report) {
  const root = $('failed-report');
  const at = [...root.querySelectorAll('a, button')].indexOf(document.activeElement);
  drawReport(root, report);
  if (at >= 0) (root.querySelectorAll('a, button')[at] || $('btn-report')).focus();
}
function drawReport(root, report) {
  root.textContent = '';
  const head = mk('div', 'report-head');
  const total = report.reduce((s, r) => s + r.tracks.length, 0);
  head.appendChild(mk('h2', '', total ? `${plural(total, 'track')} couldn’t be downloaded` : 'Nothing failed'));
  const actions = mk('div', 'actions');
  const txt = extLink('/api/report/failed.txt', '', 'btn btn-sm btn-ghost');
  txt.append(icon('file'), document.createTextNode('Open as text'));
  actions.appendChild(txt);
  head.appendChild(actions);
  root.appendChild(head);
  if (total) root.appendChild(mk('p', 'muted', 'Press Retry these to try a playlist’s songs once more, or Try again for just one. A song that keeps failing is often gone at the source: its links look for another copy.'));
  for (const g of report) {
    const group = mk('div', 'report-group');
    const h = mk('h3');
    h.append(brandMark(g.provider, 15), document.createTextNode(g.name || g.url));
    const retry = mk('button', 'btn btn-sm btn-ghost', 'Retry these');
    retry.type = 'button';
    retry.style.marginLeft = 'auto';
    retry.setAttribute('aria-label', `Retry these: ${g.name || g.url}`);
    retry.addEventListener('click', () => launchOnce(retry, () => retryAndRun([g])));
    h.appendChild(retry);
    group.appendChild(h);
    for (const t of g.tracks) {
      const row = mk('div', 'report-track');
      row.appendChild(mk('span', 'num', String(t.index)));
      const song = [(t.artists || [])[0], t.title].filter(Boolean).join(' – ');
      row.appendChild(mk('span', 'report-song', song));
      for (const [url, site] of [[t.youtube_url, 'YouTube'], [t.soundcloud_url, 'SoundCloud']]) {
        const a = extLink(url, site);
        a.setAttribute('aria-label', `Search ${site} for ${song} (opens in a new tab)`);
        row.appendChild(a);
      }
      const why = mk('span', 'why', (t.status === 'unavailable' && !/available/i.test(reason(t)) ? 'Unavailable: ' : '') + reason(t));
      if (g.folder) row.appendChild(againButton(g, t, song, why));
      row.appendChild(why);
      group.appendChild(row);
    }
    root.appendChild(group);
  }
}

// One song, looked for now and without a run (#293). What came of it is said in its row.
function againButton(g, t, song, why) {
  const again = mk('button', 'as-link', 'Try again');
  again.type = 'button';
  again.setAttribute('aria-label', `Try again: ${song}`);
  again.addEventListener('click', async () => {
    again.disabled = true;
    setText(again, 'Looking for it…');
    why.removeAttribute('role');
    try {
      await api('/api/state/song/again', { method: 'POST', body: { folder: g.folder, provider: g.provider, key: t.key, ...selectedSound() } });
      toast(`“${song}” is downloaded.`);
      again.disabled = false;
      again.focus();              // so the list, drawn again, keeps the keyboard at this place
      await loadLibrary(true);
    } catch (e) {
      again.disabled = false;
      setText(again, 'Try again');
      why.setAttribute('role', 'alert');
      setText(why, e.message);
      again.focus();
      loadMatches();
    }
  });
  return again;
}

// Check matches: songs YouTube had something close for, but nothing sure enough to take
// without asking. "Use this" is the playlist page's "Use another source" with that link.
let matchesOpen = false;
let matchesAsked = 0;
async function loadMatches() {
  const mine = ++matchesAsked;
  let songs;
  try { songs = await api('/api/matches'); } catch (_) { return; }       // non-essential
  if (mine !== matchesAsked) return;        // an older answer that came late hid the button again
  const button = $('btn-matches');
  button.hidden = !songs.length;
  setText(button.lastChild, `Check matches (${songs.length})`);
  if (!songs.length) showMatches(false);
  // Not under somebody's hands: a song being downloaded, or a button the keyboard is on
  else if (!$('match-list').querySelector(':disabled') && !$('match-list').contains(document.activeElement)) drawMatches(songs);
}
function showMatches(open) {
  matchesOpen = open;
  setAttr($('btn-matches'), 'aria-expanded', String(open));
  $('match-list').hidden = !open;
}
$('btn-matches').addEventListener('click', () => showMatches(!matchesOpen));
function drawMatches(songs) {
  const root = $('match-list');
  root.textContent = '';
  root.appendChild(mk('h2', '', `${plural(songs.length, 'song')} to check`));
  root.appendChild(mk('p', 'muted', 'YouTube had something close, but not close enough to download without asking you.'));
  for (const s of songs) {
    const song = mk('div', 'match'), want = mk('div', 'match-want'), facts = [s.artist, s.length ? fmtClock(s.length * 1000) : '', s.playlist];
    want.append(mk('h3', '', s.title), mk('span', 'muted', facts.filter(Boolean).join(' · ')));
    const none = mk('button', 'as-link', 'None of these');
    none.type = 'button';
    none.setAttribute('aria-label', `None of these is ${s.title}`);
    none.addEventListener('click', () => answerMatch(song, none, async () => {
      await api('/api/state/song', { method: 'POST', body: { folder: s.folder, provider: s.provider, key: s.key, do: 'none' } });
      toast(`“${s.title}” stays missing. Those videos aren’t offered for it again.`);
    }));
    want.appendChild(none);
    song.appendChild(want);
    for (const c of s.candidates) {
      const row = mk('div', 'match-row'), use = mk('button', 'btn btn-sm', 'Use this');
      use.type = 'button';
      use.setAttribute('aria-label', `Use this for ${s.title}: ${c.title}`);
      use.addEventListener('click', () => answerMatch(song, use, async () => {
        setText(use, 'Downloading…');
        await api('/api/state/song/link', { method: 'POST', body: { folder: s.folder, provider: s.provider, key: s.key, url: c.url, ...selectedSound() } });
        toast(`“${s.title}” is downloaded, in ${s.playlist}.`);
        loadLibrary(true);
      }, () => setText(use, 'Use this')));
      const about = [c.length ? fmtClock(c.length * 1000) : '', c.differs];
      row.append(extLink(c.url, c.title), mk('span', 'muted', c.channel), mk('span', 'muted', about.filter(Boolean).join(' · ')), use);
      song.appendChild(row);
    }
    root.appendChild(song);
  }
}
// One answer for a song: it leaves the list, or says why it couldn't.
async function answerMatch(song, button, work, undo) {
  const buttons = song.querySelectorAll('button');
  song.querySelector('.bad')?.remove();
  for (const b of buttons) b.disabled = true;
  try { await work(); } catch (e) {
    const said = mk('p', 'bad', e.message);
    said.setAttribute('role', 'alert');
    song.appendChild(said);
    for (const b of buttons) b.disabled = false;
    undo?.();
    button.focus();
    return;
  }
  const next = song.nextElementSibling || (song.previousElementSibling?.matches('.match') ? song.previousElementSibling : null);
  song.remove();
  const left = $('match-list').querySelectorAll('.match').length;
  setText($('btn-matches').lastChild, `Check matches (${left})`);
  setText($('match-list').firstChild, `${plural(left, 'song')} to check`);
  if (next) next.querySelector('button').focus();
  else { showMatches(false); $('btn-matches').hidden = true; $('btn-report').focus(); }
  loadReportCount();
}
