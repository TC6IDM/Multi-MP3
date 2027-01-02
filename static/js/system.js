// The System tab: versions, light or dark, the iPhone's key, space, removed songs and the rest.
'use strict';

// ── System ──────────────────────────────────────────────────────────────

async function loadSystem(check) {
  loadApp();
  loadPlaces();
  loadAccount();
  let v;
  try { v = await api('/api/system' + (check ? '?check=1' : '')); } catch (e) { toast(e.message, 'bad'); return; }
  const dl = $('sys-facts');
  dl.textContent = '';
  const fact = (k, val) => { dl.appendChild(mk('dt', '', k)); dl.appendChild(mk('dd', 'num', val)); };
  let yt = v.yt_dlp || '—';
  if (v.restart_required) yt += ` (running ${v.yt_dlp_loaded} until the app restarts)`;
  if (v.ytdlp_days) yt += `, ${v.ytdlp_days} days old`;
  if (v.yt_dlp_latest) yt += v.yt_dlp_latest === v.yt_dlp ? ' — up to date' : ` — ${v.yt_dlp_latest} available`;
  fact('yt-dlp', yt);
  fact('spotdl', v.spotdl ? `${v.spotdl} (its yt-dlp: ${v.spotdl_yt_dlp || '—'})` : (v.spotdl_found ? 'found' : 'not installed'));
  fact('deno', v.deno || 'not found');
  fact('ffmpeg', v.ffmpeg ? 'found' : 'not found');
  fact('Volume levelling', v.level && v.level.enabled
    ? `On · ${String(v.level.target_lufs).replace('-', '−')} LUFS, lossless`
    : 'Off');
  for (const [name, text] of Object.entries(v.settings || {})) fact(name, text);
  fact('Python', v.python);
  showNotices($('sys-health'), v.notices);
  renderNotifyButton();
  loadLevelling();
  loadRemoved();
  loadSpace();
  loadMusicApp();
  loadAutoPhone();
  loadKey();
}
// Where the songs and the links file are (#348). What was typed and not used yet stays when the tab is opened again
let _places = null;
const PLACES = ['library', 'links'];
async function loadPlaces() {
  let p;
  try { p = await api('/api/system/places'); } catch (e) { setText($('places-why'), e.message); $('places-why').hidden = false; return; }
  for (const name of PLACES) {
    const field = $('place-' + name);
    if (!_places || field.value === _places[name]) field.value = p[name];
    field.readOnly = !!p.why;
    $('btn-pick-' + name).hidden = !p.can_pick;
  }
  _places = p;
  $('btn-places').hidden = !!p.why;
  $('places-why').hidden = !p.why;
  setText($('places-why'), p.why);
  let said = '';
  try { said = sessionStorage.getItem('mm3-places') || ''; sessionStorage.removeItem('mm3-places'); } catch (_) { /* private mode */ }
  if (said) sayPlaces(said, 'ok');
}
function sayPlaces(text, how) {
  $('places-result').className = 'result' + (how ? ' ' + how : '');
  setText($('places-result'), text);
}
for (const name of PLACES) {
  $('btn-pick-' + name).addEventListener('click', async () => {
    const button = $('btn-pick-' + name);
    button.disabled = true;
    sayPlaces('Choose it in the window that opens.');
    try {
      const { path } = await api('/api/system/places/pick', { method: 'POST', body: { what: name } });
      if (path) $('place-' + name).value = path;
      sayPlaces(path && path !== _places[name] ? 'Press “Use these” to change it.' : '');
    } catch (e) { sayPlaces(e.message, 'bad'); }
    button.disabled = false;
    button.focus();
  });
}
$('places').addEventListener('submit', async (ev) => {
  ev.preventDefault();
  const body = { library: $('place-library').value, links: $('place-links').value, sure: false };
  $('btn-places').disabled = true;
  sayPlaces('');
  try {
    let done = await api('/api/system/places', { method: 'POST', body });
    if (done.ask) {
      const sure = await confirmDialog({
        title: 'Start with an empty folder?',
        body: `Multi-MP3 has no songs in that folder. Your ${plural(done.ask, 'playlist')} would stay in ${done.library}, and the next run would download everything again into the new folder. To take the songs along, choose Cancel, quit Multi-MP3, move everything in the old folder to the new one, the hidden folders too, and then change it here.`,
        ok: 'Use the empty folder',
      });
      if (!sure) return;
      done = await api('/api/system/places', { method: 'POST', body: { ...body, sure: true } });
    }
    if (!done.changed) { sayPlaces('Those are the ones in use.'); return; }
    // Every tab shows something from there, so the page starts over
    const said = `In use now. ${plural(done.playlists, 'playlist')} on record in that folder.${done.copied ? ' The links file is new, so your list was copied into it.' : ''}`;
    try { sessionStorage.setItem('mm3-places', said); } catch (_) { /* private mode: it just doesn't say so */ }
    location.reload();
  } catch (e) { sayPlaces(e.message, 'bad'); }
  finally { $('btn-places').disabled = false; }
});
// A YouTube account for when YouTube refuses a guest (#367). The server never sends the sign-in itself
let _ytTimer = 0;
function renderAccount(y) {
  clearTimeout(_ytTimer);
  const waiting = !!y.window, may = !y.why && !waiting, good = !!y.linked && !y.refused;
  const state = $('yt-state');
  state.hidden = !y.linked || waiting;
  state.classList.toggle('bad', !!y.refused);
  setText(state.lastElementChild, !y.linked ? '' : y.refused ? 'YouTube no longer accepts this sign-in, so songs download as a guest again.'
    : `Linked ${fmtWhen(y.linked)}.`);
  setText($('yt-text'), good ? 'Used only when YouTube refuses a guest. The rest downloads without an account.'
    : 'YouTube sometimes refuses songs to somebody who isn’t signed in: “confirm you’re not a bot”. With an account linked, those songs download as that account. Videos with an age limit work too.');
  $('yt-spare').hidden = !may || good;
  $('yt-steps').hidden = !waiting;
  setText($('yt-close'), y.mac ? 'When you see YouTube’s home page, press ⌘Q in that window. Closing it isn’t enough on a Mac.'
    : 'When you see YouTube’s home page, close that window.');
  setText($('yt-wait'), !waiting ? '' : y.window === 'open' ? `Waiting for you to ${y.mac ? 'quit that browser' : 'close that window'}…` : 'Reading the sign-in…');
  $('yt-why').hidden = !y.why;
  setText($('yt-why'), y.why);
  $('btn-yt-link').hidden = !may || good || !y.can_open;
  setText($('btn-yt-link'), y.linked ? 'Link again' : 'Link YouTube');
  $('btn-yt-file').hidden = !may || good;
  $('btn-yt-cancel').hidden = y.window !== 'open' || !!y.why;
  $('btn-yt-drop').hidden = !may || !y.linked;
  if (good) showYoutubeRefused(null);
  if (waiting) _ytTimer = setTimeout(async () => {
    await loadAccount();
    if (!$('yt-steps').hidden) return;
    $('yt-heading').focus();          // Cancel, which had the focus, is gone
  }, 1500);
  else if (y.error) sayAccount(y.error, 'bad');
}
function sayAccount(text, how) {
  $('yt-result').className = 'result' + (how ? ' ' + how : '');
  setText($('yt-result'), text);
}
async function loadAccount() {
  try { renderAccount(await api('/api/system/youtube')); } catch (e) { sayAccount(e.message, 'bad'); }
}
async function changeAccount(path, opts) {
  sayAccount('');
  try { renderAccount(await api('/api/system/youtube' + path, opts)); $('yt-heading').focus(); }
  catch (e) { sayAccount(e.message, 'bad'); }
}
$('btn-yt-link').addEventListener('click', () => changeAccount('/window', { method: 'POST' }));
$('btn-yt-cancel').addEventListener('click', () => changeAccount('/window', { method: 'DELETE' }));
$('btn-yt-drop').addEventListener('click', () => changeAccount('', { method: 'DELETE' }));
$('btn-yt-file').addEventListener('click', () => $('yt-file').click());
$('yt-file').addEventListener('change', async () => {
  const file = $('yt-file').files[0];
  $('yt-file').value = '';            // or choosing the same file again does nothing
  if (!file) return;
  if (file.size > 900000) { sayAccount('That file is too big to be a cookies.txt.', 'bad'); return; }
  changeAccount('', { method: 'POST', body: { text: await file.text() } });
});
// The key for a Shortcut on the iPhone (#309). The server keeps only its fingerprint
let hasKey = false;
function renderKey(k) {
  hasKey = !!k.made;
  setText($('key-text'), !hasKey ? 'There is no key now.'
    : `There is a key, made ${fmtWhen(k.made)}. ${k.used ? `Last used ${fmtWhen(k.used)}.` : 'It hasn’t been used yet.'}`);
  setText($('btn-key-make'), hasKey ? 'Make a new key' : 'Make a key');
  $('btn-key-drop').hidden = !hasKey;
}
async function loadKey() {
  try { renderKey(await api('/api/system/shortcut')); } catch (e) { setText($('key-text'), e.message); }
}
function showKey(key, address) {
  $('key-value').value = key || '';
  $('key-new').hidden = !key;
  const here = ['localhost', '127.0.0.1', '[::1]'].includes(location.hostname);
  setText($('key-address'), here
    ? `The address for the Shortcut is the one your phone opens this page with, and then ${address}. “localhost” only works on this computer.`
    : `The address for the Shortcut: ${location.origin}${address}`);
}
$('btn-key-make').addEventListener('click', async () => {
  if (hasKey && !await confirmDialog({
    title: 'Make a new key?', body: 'The one you have stops working at once. Put the new one in your Shortcut.', ok: 'Make a new key',
  })) return;
  setText($('key-result'), '');
  try {
    const k = await api('/api/system/shortcut', { method: 'POST' });
    renderKey(k);
    showKey(k.key, k.address);
    $('key-value').focus();
    $('key-value').select();
  } catch (e) { toast(e.message, 'bad'); }
});
$('btn-key-copy').addEventListener('click', async () => {
  const field = $('key-value');
  field.focus();
  field.select();
  // A page over plain http, from another device, may not use the clipboard
  let done = false;
  try { await navigator.clipboard.writeText(field.value); done = true; } catch (_) { /* said below */ }
  $('key-result').className = 'result' + (done ? ' ok' : '');
  setText($('key-result'), done ? 'Copied.' : 'The key is selected: copy it from there.');
});
$('btn-key-drop').addEventListener('click', async () => {
  if (!await confirmDialog({ title: 'Take the key back?', body: 'Your Shortcut can’t start a run any more. You can make a new key whenever you like.', ok: 'Take it back' })) return;
  try {
    renderKey(await api('/api/system/shortcut', { method: 'DELETE' }));
    showKey('', '');
    $('key-result').className = 'result ok';
    setText($('key-result'), 'The key doesn’t work any more.');
    $('btn-key-make').focus();          // the button that was pressed is gone
  } catch (e) { toast(e.message, 'bad'); }
});
// The Windows and the Mac app get a newer version themselves (#336): the app closes, and opens again as the new one
let _updatingFrom = null;
let _updateTimer = 0;
async function followUpdate() {
  clearTimeout(_updateTimer);
  let a = null;
  try { a = await api('/api/system/app'); } catch (e) { if (e.status) { _updatingFrom = null; loadApp(); return; } }   // no answer: it is closed just now
  if (a && a.version !== _updatingFrom) { location.reload(); return; }
  if (a && a.update.state === 'idle') { _updatingFrom = null; showUpdate(a); showNewer(a); return; }
  setText($('app-update-text'), a && a.update.state === 'fetching' ? 'Getting the new version…' : 'Putting it in place. This page comes back by itself, in a minute or two…');
  _updateTimer = setTimeout(followUpdate, 2000);
}
function showUpdate(a) {
  const { can, auto, error } = a.update;
  const busy = _updatingFrom !== null;
  $('btn-app-update').hidden = !can;
  $('btn-app-update').disabled = busy;
  setText($('btn-app-update'), `Download and install ${a.newest}`);
  $('app-get').hidden = can && !error;
  $('app-update-text').hidden = !can;
  $('app-update-text').className = 'result' + (error && !busy ? ' bad' : '');
  if (can && !busy) setText($('app-update-text'), error ? `The update didn’t work. ${error}` : auto ? 'It updates by itself when nothing is running and nobody is using it. Or do it now.' : '');
}
async function startUpdate() {
  $('btn-app-update').disabled = $('btn-newer').disabled = true;
  try {
    const a = await api('/api/system/app');
    await api('/api/system/update-app', { method: 'POST' });
    _updatingFrom = a.version;
    showNewer(a);
    $('app-update-text').className = 'result';
    announce('Updating');
    followUpdate();
  } catch (e) {
    _updatingFrom = null;
    $('btn-app-update').disabled = $('btn-newer').disabled = false;
    toast(e.message, 'bad');
  }
}
$('btn-app-update').addEventListener('click', startUpdate);
// At the top right of every tab, for as long as a newer one is out (#347). It was a line that "Not now" put away for good
let _toldOf = '';
function showNewer(a) {
  const busy = _updatingFrom !== null;
  $('btn-newer').hidden = a.state !== 'newer' && !busy;
  if ($('btn-newer').hidden) return;
  $('btn-newer').disabled = busy;
  $('btn-newer').dataset.can = a.update.can && !a.update.error ? '1' : '';
  setText($('newer-text'), busy ? 'Updating…' : 'Update');
  $('newer-text').nextElementSibling.hidden = busy;
  if (!busy && _toldOf !== a.newest) { _toldOf = a.newest; announce(`Multi-MP3 ${a.newest} is out. There is a button for it at the top of the page.`); }
}
async function lookForNewer() {
  try { showNewer(await api('/api/system/app')); } catch (_) { /* System says why */ }
}
$('btn-newer').addEventListener('click', () => {
  selectTab('system', true);
  // What can't update itself, or just failed to, has its way to get it there
  if ($('btn-newer').dataset.can) startUpdate();
});
async function checkForUpdates() {
  const button = $('btn-app-check');
  button.disabled = true;
  setText($('app-text'), 'Asking GitHub…');
  await loadApp(true);
  button.disabled = false;
}
$('btn-app-check').addEventListener('click', checkForUpdates);
// Is a newer Multi-MP3 out (#308)?
async function loadApp(check) {
  let a;
  try { a = await api('/api/system/app' + (check ? '?check=true' : '')); } catch (e) { setText($('app-text'), e.message); return; }
  $('btn-app-check').hidden = a.state === 'off';
  showNewer(a);
  const looked = a.asked ? ` Last looked ${fmtWhen(a.asked)}.` : '';
  // Only the installer and the Mac app have their own number; another copy has the number of the code it is from
  const numbered = a.kind === 'installer' || a.kind === 'mac';
  const mine = numbered ? `Version ${a.version}` : a.state === 'latest' ? `Version ${a.newest}, or later` : `Version ${a.version}, or a little later`;
  setText($('app-text'), {
    newer: numbered ? `Version ${a.newest} is out. You have ${a.version}.` : `Version ${a.newest} is out, and this copy is older.`,
    latest: `${mine}. There is nothing newer.${looked}`,
    none: `${mine}. No version has been released on GitHub yet.${looked}`,
    unknown: `${mine}. GitHub couldn’t be asked if there is a newer one. Is the internet working?`,
    off: `${mine}. It doesn’t look for a newer one, because UPDATE_CHECK=0 is in .env.`,
  }[a.state] + (check && a.answered === false && a.state !== 'unknown' ? ' GitHub couldn’t be asked just now. Is the internet working?' : ''));
  $('app-newer').hidden = a.state !== 'newer';
  if (a.state !== 'newer') return;
  $('app-new').hidden = !a.new.length;
  $('app-new').querySelector('ul').replaceChildren(...a.new.map(line => mk('li', '', line)));
  const [how, ...commands] = {
    installer: ['Get Multi-MP3-setup.exe from its page and open it.'],
    mac: ['Quit the app, get Multi-MP3-mac.dmg from its page and drag the new one into Applications.'],
    git: ['Close the app and run these in its folder:', 'git pull', 'uv sync --extra web'],
    docker: ['Run these in the app’s folder:', 'git pull', 'docker compose up -d --build web'],
    copy: ['Download the code from its page and put it over this copy.'],
  }[a.kind];
  showUpdate(a);
  $('app-how').replaceChildren(...(a.update.can && !a.update.error ? [] : [how, ...commands.map(c => mk('code', '', c))]));
  $('app-get').href = a.url;
  setText($('app-get').lastElementChild, numbered ? `Get ${a.newest}` : `See ${a.newest} on GitHub`);
}
// New songs go into the Music app by themselves (#338). Only a Mac has the block
let _musicTimer = 0;
async function loadMusicApp() {
  clearTimeout(_musicTimer);
  let m;
  try { m = await api('/api/system/music-app'); } catch (_) { return; }
  renderMusicApp(m);
}
function renderMusicApp(m) {
  $('music-app').hidden = !m.can;
  setText($('btn-music-app'), m.on ? 'Stop doing this' : 'Do this from now on');
  $('btn-music-app').dataset.on = m.on ? '1' : '';
  $('music-app-result').className = 'result' + (m.running ? '' : m.error ? ' bad' : m.said && m.on ? ' ok' : '');
  setText($('music-app-result'), m.running ? 'Putting the songs into Music… If macOS asks whether Multi-MP3 may control Music, allow it.' : m.error || (m.on ? m.said || 'On.' : ''));
  if (m.running && !$('panel-system').hidden) _musicTimer = setTimeout(loadMusicApp, 2000);
}
$('btn-music-app').addEventListener('click', async () => {
  const on = !$('btn-music-app').dataset.on;
  try {
    renderMusicApp(await api('/api/system/music-app', { method: 'POST', body: { on } }));
    if (on) _musicTimer = setTimeout(loadMusicApp, 500);
  } catch (e) { toast(e.message, 'bad'); }
});
// An iPhone that is updated when it is plugged in (#390): its switch, how it went, and the songs it asks about
let _autoTimer = 0, _autoSeen = '';
async function loadAutoPhone() {
  clearTimeout(_autoTimer);
  try {
    const [about, now] = await Promise.all([api('/api/iphone/auto'), api('/api/iphone')]);
    renderAutoPhone(about, now);
    if (about.can && about.phones.length && !$('panel-system').hidden) _autoTimer = setTimeout(loadAutoPhone, 3000);
  } catch (_) { _autoTimer = setTimeout(loadAutoPhone, 10000); }
}
function renderAutoPhone(a, now) {
  $('auto-iphone').hidden = !a.can && !(a.why && a.phones.length);
  const why = a.can ? a.phones.length ? '' : 'Send a playlist to your iPhone first, from the playlist’s page. Then its switch is here.' : a.why;
  setText($('auto-iphone-why'), why);
  $('auto-iphone-why').hidden = !why;
  const busy = ['sending', 'deleting'].includes(now.state);
  setText($('auto-iphone-now'), now.state === 'deleting' ? 'Deleting the songs from your iPhone…'
    : now.by_itself ? `Updating your iPhone${now.name ? `: “${now.name}”, ${Math.min(now.done + 1, now.total)} of ${now.total}` : ''}…`
      : now.state === 'deleted' ? `${plural(now.deleted.length, 'song')} deleted from your iPhone.`
        : now.state === 'failed' && !now.folder ? now.error : a.waiting);
  const seen = JSON.stringify([a.phones, a.can, busy]);
  if (seen === _autoSeen) return;         // a pressed button would lose the keyboard
  _autoSeen = seen;
  const at = document.activeElement?.closest('#auto-iphones') ? document.activeElement.dataset.key : '';
  $('auto-iphones').replaceChildren(...a.phones.map(p => autoPhone(p, a.can, busy)));
  if (at) ($('auto-iphones').querySelector(`[data-key="${at}"]`) || $('auto-iphones').querySelector('input'))?.focus();
}
function autoPhone(p, can, busy) {
  const li = mk('li'), row = mk('div', 'auto-phone'), flip = mk('label', 'switch'), box = mk('input'), text = mk('div');
  const ask = async (path, body) => {
    try { await api('/api/iphone' + path, { method: 'POST', body }); } catch (e) { toast(e.message, 'bad'); }
    _autoSeen = '';
    loadAutoPhone();
  };
  Object.assign(box, { type: 'checkbox', checked: p.on, disabled: !can, id: 'auto-' + p.id });
  box.dataset.key = p.id;
  box.addEventListener('change', () => ask('/auto', { id: p.id, on: box.checked }));
  flip.append(box, mk('span'));
  const name = mk('label', 'auto-name', `Update ${p.name} when it is plugged in`);
  name.htmlFor = box.id;
  text.append(name);
  if (p.said) text.append(mk('p', p.failed ? 'result bad' : 'result', `${new Date(p.at * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })}: ${p.said}`));
  row.append(flip, text);
  li.append(row);
  if (p.left.length) {
    const note = mk('div', 'notice notice-do'), some = p.left.length > 4 ? `${p.left.slice(0, 3).join(', ')} and ${p.left.length - 3} more` : p.left.join(', ');
    note.append(icon('alert'), mk('span', '', `${plural(p.left.length, 'song')} left the playlists here and ${p.left.length === 1 ? 'is' : 'are'} still on ${p.name}: ${some}. Delete ${p.left.length === 1 ? 'it' : 'them'} there too?`));
    const answers = mk('div', 'sys-actions');
    for (const [words, cls, gone] of [['Keep', 'btn btn-sm btn-ghost', false], [`Delete ${plural(p.left.length, 'song')}`, 'btn btn-sm btn-ghost-danger', true]]) {
      const b = mk('button', cls, words);
      b.type = 'button';
      b.disabled = !can || busy;
      b.dataset.key = p.id + words;
      b.addEventListener('click', () => ask('/left', { id: p.id, delete: gone }));
      answers.append(b);
    }
    note.append(answers);
    li.append(note);
  }
  return li;
}
// How much space everything uses (#310). A big library on a slow disk takes a while to count
let _spaceTimer = 0;
async function loadSpace(again) {
  clearTimeout(_spaceTimer);
  let s;
  try { s = await api('/api/system/space' + (again ? '?again=true' : '')); } catch (e) { setText($('space-text'), e.message); return; }
  if (s.counting && !$('panel-system').hidden) _spaceTimer = setTimeout(loadSpace, 1500);
  setText($('space-text'), s.counting ? 'Counting…' : 'What is in the songs’ folder. Removed songs and Housekeeping, below, can make room.');
  const size = n => n && n < 1024 ** 2 ? 'under 1 MB' : fmtBytes(n);
  const rows = !s.sizes ? [] : [['Songs', s.sizes.songs], ['Removed songs', s.sizes.removed],
    ['Unfinished downloads', s.sizes.unfinished], ['Covers, records and caches', s.sizes.own]];
  if (s.free !== null) rows.push(['Free on this disk', s.free]);
  $('space-facts').replaceChildren(...rows.flatMap(([what, n]) => [mk('dt', '', what), mk('dd', 'num', size(n))]));
  $('space-facts').hidden = !rows.length;
}
// Songs that left their playlists: how many, where, and which can go (#141)
let removedSongs = null;
async function loadRemoved() {
  try { removedSongs = await api('/api/system/removed'); } catch (e) { setText($('removed-text'), e.message); return; }
  const r = removedSongs;
  setText($('removed-text'), r.songs
    ? `${plural(r.songs, 'song')} (${fmtBytes(r.bytes)}) that left their playlists are kept in _removed, in the songs’ folder. A song that is added to its playlist again comes back from there.`
    : 'Songs that leave a playlist are kept in _removed, in the songs’ folder, not deleted. There are none now.');
  $('removed-some').hidden = !r.songs;
  $('removed-folders').replaceChildren(...r.folders.map(f => {
    const li = mk('li');
    const at = f.name === '.' ? mk('span', '', '_removed') : mk('a', '', f.name);
    if (f.name !== '.') at.href = '/playlist/' + encodeURIComponent('_removed/' + f.name);
    li.append(at, mk('span', 'muted', `${plural(f.songs, 'song')} · ${fmtBytes(f.bytes)}`));
    return li;
  }));
  renderRemovedAge();
}
function removedAge() { return document.querySelector('input[name="removed-age"]:checked'); }
function renderRemovedAge() {
  const old = removedSongs.older[removedAge().value];
  setText($('btn-empty-removed').lastChild, old.songs ? `Delete ${plural(old.songs, 'song')}` : 'None that old');
  $('btn-empty-removed').disabled = !old.songs;
}
document.querySelectorAll('input[name="removed-age"]').forEach(r => r.addEventListener('change', renderRemovedAge));
$('btn-empty-removed').addEventListener('click', async () => {
  const days = Number(removedAge().value), old = removedSongs.older[days];
  const ok = await confirmDialog({
    title: `Delete ${plural(old.songs, 'removed song')}?`,
    body: `They left their playlists more than ${removedAge().nextSibling.textContent} ago. This frees ${fmtBytes(old.bytes)} and can’t be undone. Songs in your playlists stay as they are.`,
    ok: 'Delete for good',
  });
  if (!ok) return;
  const out = $('removed-result');
  try {
    const r = await api('/api/system/empty-removed', { method: 'POST', body: { days } });
    out.className = 'result ' + (r.failed ? 'bad' : 'ok');
    setText(out, `Deleted ${plural(r.removed, 'song')}, freed ${fmtBytes(r.freed_bytes)}.` + (r.failed
      ? ` ${plural(r.failed, 'song')} couldn’t be deleted. Close them in your player or CopyTrans, then try again.` : ''));
  } catch (e) { toast(e.message, 'bad'); }
  loadRemoved();
  loadSpace(true);
});
let _levelTimer = 0;
async function loadLevelling() {
  clearTimeout(_levelTimer);
  let v;
  try { v = await api('/api/system/levelling'); } catch (e) { setText($('level-text'), e.message); return; }
  setText($('level-text'), v.enabled
    ? 'Every song is turned up or down to the same loudness, without re-encoding it. To undo that, set LEVEL_VOLUME=0 in .env and restart the app: a button here then gives every song its own volume back.'
    : v.songs ? `Levelling is off, but ${plural(v.songs, 'song')} still ${v.songs === 1 ? 'has' : 'have'} the volume it gave them. They can get their own back, exactly as downloaded. Songs already on your phone don’t change: copy them again.`
    : 'Levelling is off, and every song has its own volume.');
  $('btn-unlevel').hidden = v.enabled || !(v.songs || v.running);
  $('btn-unlevel').disabled = v.running;
  const out = $('level-result');
  out.className = 'result' + (v.running || !v.total ? '' : v.failed ? ' bad' : ' ok');
  if (v.running) {
    setText(out, 'Turning songs back…');
    setText($('level-text'), `${v.done} of ${plural(v.total, 'song')} checked.`);
    if (!$('panel-system').hidden) _levelTimer = setTimeout(loadLevelling, 1000);
  } else if (v.total) {
    setText(out, `Turned back ${plural(v.restored, 'song')}.` + (v.failed
      ? ` ${plural(v.failed, 'song')} couldn’t be changed. Close them in your player or CopyTrans, then try again.` : ''));
  }
}
$('btn-unlevel').addEventListener('click', async () => {
  const ok = await confirmDialog({
    title: 'Give every song its own volume back?',
    body: 'Loud songs will be loud again and quiet ones quiet. Nothing is downloaded or re-encoded. Downloads wait until it is done.',
    ok: 'Remove levelling',
  });
  if (!ok) return;
  try { await api('/api/system/remove-levelling', { method: 'POST' }); } catch (e) { toast(e.message, 'bad'); }
  loadLevelling();
});
async function updateYtdlp() {
  try {
    const r = await api('/api/system/update-ytdlp', { method: 'POST' });
    if (!r.ok) return [false, 'yt-dlp wasn’t updated: ' + r.error];
    const text = r.before === r.after ? `Already on the latest (${r.after}).` : `Updated ${r.before} → ${r.after}. ${r.restart}`;
    return r.spotdl && !r.spotdl.ok
      ? [false, text + ' spotdl’s own copy, which downloads the Spotify playlists, wasn’t updated: ' + r.spotdl.error] : [true, text];
  } catch (e) { return [false, e.message]; }
}
// Said before a run, not only after one that failed (#37)
let oldYtdlp = null;       // what pressing "Update it" came to: [ok, text]
function renderOldYtdlp() {
  const days = lastStatus && lastStatus.ytdlp_days;
  $('run-old').hidden = !oldYtdlp && !days;
  setText($('run-old-text'), oldYtdlp ? oldYtdlp[1] : days ? `yt-dlp is ${days} days old. Old versions fail more often.` : '');
  $('btn-update-old').hidden = !!oldYtdlp && oldYtdlp[0];
}
$('btn-update-old').addEventListener('click', async () => {
  oldYtdlp = [true, 'Updating yt-dlp… this can take a minute.'];
  renderOldYtdlp();
  $('run-settings').focus();           // the button is gone while it works
  oldYtdlp = await updateYtdlp();
  renderOldYtdlp();
});
$('btn-check-update').addEventListener('click', () => loadSystem(true));
$('btn-update-ytdlp').addEventListener('click', async () => {
  const out = $('update-result');
  out.className = 'result';
  setText(out, 'Updating… this can take a minute.');
  $('btn-update-ytdlp').disabled = true;
  const [ok, text] = await updateYtdlp();
  out.className = 'result ' + (ok ? 'ok' : 'bad');
  setText(out, text);
  $('btn-update-ytdlp').disabled = false;
  loadSystem();
});
$('btn-cleanup').addEventListener('click', async () => {
  try {
    const r = await api('/api/system/cleanup', { method: 'POST' });
    const out = $('cleanup-result');
    out.className = 'result ok';
    setText(out, (r.removed ? `Removed ${plural(r.removed, 'file')}, freed ${fmtBytes(r.freed_bytes)}.` : 'Nothing to clean up.')
      + (r.busy ? ' A run is going on, so its files were left alone. Try again after it.' : ''));
    loadSpace(true);
  } catch (e) { toast(e.message, 'bad'); }
});
function renderNotifyButton() {
  const btn = $('btn-notify-permission');
  if (!('Notification' in window)) { btn.disabled = true; setText(btn.lastChild, 'Not supported in this browser'); return; }
  const p = Notification.permission;
  btn.disabled = p !== 'default';
  setText(btn.lastChild, p === 'granted' ? 'Browser notifications on' : p === 'denied' ? 'Blocked in browser settings' : 'Allow browser notifications');
  const on = !!(lastStatus && lastStatus.notify_configured);
  $('btn-test-notify').disabled = !on;
  if (lastStatus && !on) setText($('notify-result'), 'To send messages to your phone, set NOTIFY_URL in .env and restart the app.');
}
$('btn-notify-permission').addEventListener('click', async () => {
  try { await Notification.requestPermission(); } catch (_) { /* ignore */ }
  renderNotifyButton();
});
$('btn-test-notify').addEventListener('click', async () => {
  const out = $('notify-result');
  try {
    const r = await api('/api/system/test-notification', { method: 'POST' });
    out.className = 'result ' + (r.sent ? 'ok' : 'bad');
    setText(out, r.sent ? 'Sent.' : 'It didn’t get through. Check that NOTIFY_URL in .env is right and that this computer is online.');
  } catch (e) { out.className = 'result bad'; setText(out, e.message); }
});

// ── Light or dark (#302): _head.html shows it ──
for (const r of document.getElementsByName('theme')) {
  r.checked = r.value === themeChoice();
  r.addEventListener('change', () => {
    try { localStorage.setItem('mm3-theme', r.value); } catch (_) { /* private mode: until the page is closed */ }
    showTheme(r.value);
  });
}
addEventListener('storage', () => { for (const r of document.getElementsByName('theme')) r.checked = r.value === themeChoice(); });
