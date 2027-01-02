// A playlist's own page: its one player, and what can be done with each song.
'use strict';
// One player for the whole page: 120+ <audio> elements used to sit in the
// table, each a separate control with its own buffering.
const listed = () => Array.from(document.querySelectorAll('.song[data-file]'));      // a missing one can't be played
let songs = listed();
const audio = document.getElementById('audio');
const player = document.getElementById('player');
const nowPlaying = document.getElementById('now-playing');
const shuffleBtn = document.getElementById('shuffle');
let order = songs.map((_, i) => i);
let pos = -1;
let failures = 0;       // in a row
const MAX_FAILURES = 3;

function shuffled() {
  const a = songs.map((_, i) => i);
  for (let i = a.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [a[i], a[j]] = [a[j], a[i]]; }
  return a;
}
function setShuffle(on) {
  shuffleBtn.setAttribute('aria-pressed', String(on));
  const current = order[pos];
  order = on ? shuffled() : songs.map((_, i) => i);
  if (current !== undefined) pos = order.indexOf(current);
}
function playAt(p) {
  if (p < 0 || p >= order.length) return;
  pos = p;
  const song = songs[order[p]];
  songs.forEach(s => {
    s.classList.toggle('playing', s === song);
    if (s === song) s.setAttribute('aria-current', 'true'); else s.removeAttribute('aria-current');
  });
  player.hidden = false;
  audio.src = song.dataset.file + '/download';
  nowPlaying.textContent = titleOf(song);
  document.getElementById('now-artist').textContent = artistOf(song);
  if ('mediaSession' in navigator) {
    const cover = document.querySelector('.pl-page-head img.cover');
    navigator.mediaSession.metadata = new MediaMetadata({
      title: titleOf(song),
      artist: artistOf(song),
      album: document.querySelector('h1').textContent,
      artwork: cover ? [{ src: cover.src }] : [],
    });
  }
  audio.play().catch(() => {});
}
function titleOf(song) { return song.querySelector('.song-title').textContent; }
function artistOf(song) { return song.querySelector('[data-rename]')?.dataset.artist || ''; }     // none for a file no record knows
function playSong(index) { playAt(order.indexOf(index)); }

document.getElementById('songs')?.addEventListener('click', e => {
  const i = songs.findIndex(s => s.querySelector('button').contains(e.target));
  if (i < 0) return;
  if (order[pos] === i && !audio.paused) audio.pause(); else if (order[pos] === i) audio.play(); else playSong(i);
});
// A song that was missing is in the list now, or one has another file. What plays goes on.
function relist(row, now) {
  const before = songs, at = order.map(i => before[i] === row ? now : before[i]), playing = before[order[pos]];
  songs = listed();
  if (shuffleBtn.getAttribute('aria-pressed') === 'true') order = [...at.filter(s => songs.includes(s)), ...songs.filter(s => !at.includes(s))].map(s => songs.indexOf(s));
  else order = songs.map((_, i) => i);
  if (playing) pos = order.indexOf(songs.indexOf(playing === row ? now : playing));
  if (playing === row) { now.classList.add('playing'); now.setAttribute('aria-current', 'true'); }
  syncIcons();
}
if (document.getElementById('play-all')) {
  document.getElementById('play-all').addEventListener('click', () => { setShuffle(false); playAt(0); });
  document.getElementById('shuffle-all').addEventListener('click', () => { setShuffle(true); playAt(0); });
}
// A row's details are read from its file when it is opened, each time: a run may have changed them.
document.getElementById('songs')?.addEventListener('click', async e => {
  const open = e.target.closest('.song-open');
  if (!open) return;
  const more = document.getElementById(open.getAttribute('aria-controls'));
  more.hidden = !more.hidden;
  open.setAttribute('aria-expanded', String(!more.hidden));
  const song = open.closest('.song'), facts = more.querySelector('dl');
  if (song.matches('.missing:not(.ignored)') && !more.querySelector('.another')) more.prepend(anotherForm());
  if (more.hidden || !facts) return;            // a missing song has no file to read
  const said = document.createDocumentFragment();
  const say = (tag, text) => { const el = document.createElement(tag); el.className = 'read'; el.textContent = text; said.append(el); };
  try {
    const r = await fetch(song.dataset.file + '/tags');
    const answer = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(answer.detail || 'Its tags can’t be read.');
    const size = song.querySelector('.song-size');
    if (getComputedStyle(size).display === 'none') answer.tags.push(['Size', size.textContent]);     // on a phone
    for (const [name, value] of answer.tags) { say('dt', name); say('dd', value); }
  } catch (err) {
    say('dt', 'Tags');
    say('dd', err instanceof TypeError ? 'Can’t reach the server. Check that the app is still running.' : err.message);
  }
  facts.querySelectorAll('.read').forEach(old => old.remove());
  facts.prepend(said);
});
for (const from of document.querySelectorAll('.song-from')) from.prepend(brandMark(from.dataset.provider, 16));
// "9 failed" is a link to #missing, so it can be opened from elsewhere too.
function show(what) {
  const filters = Array.from(document.querySelectorAll('#filters button'));
  if (!filters.some(b => b.dataset.show === what)) return;
  for (const b of filters) b.setAttribute('aria-pressed', String(b.dataset.show === what));
  for (const row of document.querySelectorAll('.song')) row.hidden = Boolean(what) && !(what in row.dataset);
  // A combined playlist's headings: one with none of these songs goes too (#387)
  for (const from of document.querySelectorAll('.song-from')) {
    let row = from.nextElementSibling;
    while (row?.matches('.song[hidden]')) row = row.nextElementSibling;
    from.hidden = Boolean(what) && !row?.matches('.song');
  }
}
document.getElementById('filters')?.addEventListener('click', e => {
  const b = e.target.closest('button');
  if (!b) return;
  history.replaceState(null, '', b.dataset.show ? '#' + b.dataset.show : location.pathname);
  show(b.dataset.show);
});
window.addEventListener('hashchange', () => show(location.hash.slice(1)));
show(location.hash.slice(1));

// The same run as the Library's button, with the speed and format chosen in Links.
const resume = document.getElementById('resume');
if (resume) resume.addEventListener('click', run);
async function post(path, body) {
  const r = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  const answer = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof answer.detail === 'string' ? answer.detail : 'That didn’t work. Reload the page and try again.');
  return answer;
}
const wentWrong = e => toast(e instanceof TypeError ? 'Can’t reach the server. Check that the app is still running.' : e.message);
const saved = name => { try { return localStorage.getItem('mm3-' + name) || undefined; } catch (_) { return undefined; } };
async function run() {
  resume.disabled = true;
  try {
    const job = await post('/api/jobs', { links: resume.dataset.url, providers: resume.dataset.provider.split(','),
      speed: saved('speed'), format: saved('format'), quality: saved('quality') });
    if (job.status === 'running') { location.href = '/#live'; return; }
    toast(`Queued: it starts after the current run (#${job.position} in line).`, '');
  } catch (e) { wentWrong(e); }
  resume.disabled = false;
}

// Not fetch and DOMParser: that is making markup of a text, which this page may not (web_app.py)
function pageAgain() {
  return new Promise((done, failed) => {
    const r = new XMLHttpRequest();
    r.open('GET', location.pathname);
    r.responseType = 'document';
    r.onload = () => r.status === 200 && r.response ? done(r.response) : failed(new Error('Reload the page to see the change.'));
    r.onerror = () => failed(new TypeError());        // as fetch says that there is no server
    r.send();
  });
}
// The server draws the page again and only what changed is put in its place: a reload
// would stop the song that is playing.
async function redraw(row) {
  const { provider, key, folder } = row.dataset;
  const now = await pageAgain();
  const next = row.nextElementSibling;
  const same = Array.from(now.querySelectorAll('.song[data-key]')).find(s => s.dataset.provider === provider && s.dataset.key === key && s.dataset.folder === folder);
  if (same) { row.replaceWith(same); relist(row, same); }
  for (const id of ['meta', 'filters']) document.getElementById(id).replaceChildren(...now.getElementById(id).childNodes);
  document.getElementById('filters').hidden = now.getElementById('filters').hidden;
  if (resume) resume.lastChild.textContent = now.getElementById('resume').lastChild.textContent;
  show(location.hash.slice(1));
  const stay = same && !same.hidden ? same : [next, ...document.querySelectorAll('.song')].find(s => s?.matches('.song:not([hidden])'));
  stay?.querySelector('.song-open')?.focus();
}

let forms = 0;
function anotherForm() {
  const form = document.getElementById('another').content.firstElementChild.cloneNode(true);
  form.querySelector('label').htmlFor = form.querySelector('input').id = 'url-' + ++forms;
  return form;
}
// Another place to get a song from: downloaded at once, over the file there is if there is one.
document.getElementById('songs')?.addEventListener('click', e => {
  const button = e.target.closest('[data-another]');
  if (!button) return;
  const form = anotherForm();
  button.replaceWith(form);
  form.querySelector('input').focus();
});
document.getElementById('songs')?.addEventListener('submit', async e => {
  e.preventDefault();
  if (e.target.matches('.rename')) { rename(e.target); return; }
  const form = e.target, row = form.closest('.song'), { provider, key, folder } = row.dataset, title = titleOf(row);
  const field = form.querySelector('input'), button = form.querySelector('button');
  button.disabled = field.readOnly = true;
  button.textContent = 'Downloading…';
  form.querySelector('.bad')?.remove();
  try {
    await post('/api/state/song/link', { folder, provider, key, url: field.value, format: saved('format'), quality: saved('quality') });
    await redraw(row);
    toast(`“${title}” is downloaded from that link. A reset gets it from there again.`, '');
  } catch (err) {
    sayWhy(form, err);
    button.disabled = field.readOnly = false;
    button.textContent = 'Download';
    field.focus();
  }
});

// Another title or artist for one song (#295).
document.getElementById('songs')?.addEventListener('click', e => {
  const button = e.target.closest('[data-rename]');
  if (!button) return;
  const form = document.getElementById('rename').content.firstElementChild.cloneNode(true);
  for (const [name, now, source] of [['title', button.dataset.title, button.dataset.sourceTitle], ['artist', button.dataset.artist, button.dataset.sourceArtist]]) {
    form.elements[name].value = now;
    form.elements[name].placeholder = source;
  }
  button.replaceWith(form);
  form.elements.title.select();
});
async function rename(form) {
  const row = form.closest('.song'), { provider, key, folder } = row.dataset, button = form.querySelector('button');
  button.disabled = true;
  button.textContent = 'Saving…';
  form.querySelector('.bad')?.remove();
  try {
    await post('/api/state/song/name', { folder, provider, key,
      title: form.elements.title.value, artist: form.elements.artist.value });
    await redraw(row);
    toast('Saved. Later runs keep it.', '');
  } catch (err) {
    sayWhy(form, err);
    button.disabled = false;
    button.textContent = 'Save';
    form.elements.title.focus();
  }
}

function sayWhy(where, err) {
  const said = document.createElement('p');
  said.className = 'bad';
  said.setAttribute('role', 'alert');
  said.textContent = err instanceof TypeError ? 'Can’t reach the server. Check that the app is still running.' : err.message;
  where.append(said);
}

// Look for one missing song now, without a run (#293).
document.getElementById('songs')?.addEventListener('click', async e => {
  const button = e.target.closest('[data-again]');
  if (!button) return;
  const row = button.closest('.song'), more = button.closest('.song-more'), title = titleOf(row);
  button.disabled = true;
  button.lastChild.textContent = 'Looking for it…';
  more.querySelector(':scope > .bad')?.remove();
  try {
    await post('/api/state/song/again', { folder: row.dataset.folder,
      provider: row.dataset.provider, key: row.dataset.key, format: saved('format'), quality: saved('quality') });
    await redraw(row);
    toast(`“${title}” is downloaded.`, '');
  } catch (err) {
    sayWhy(more, err);
    button.disabled = false;
    button.lastChild.textContent = 'Try again';
    button.focus();
  }
});

// What to do about a song that isn't there.
document.getElementById('songs')?.addEventListener('click', async e => {
  const button = e.target.closest('[data-do]');
  if (!button) return;
  const row = button.closest('.song'), { provider, key, folder } = row.dataset, title = titleOf(row);
  button.disabled = true;
  try {
    await post('/api/state/song', { folder, provider, key, do: button.dataset.do });
    await redraw(row);
    toast(button.dataset.do === 'ignore' ? `“${title}” is ignored: runs leave it out, and it no longer counts.`
      : `“${title}” is back: the next run looks for it.`, '');
  } catch (err) { wentWrong(err); button.disabled = false; }
});
shuffleBtn.addEventListener('click', () => setShuffle(shuffleBtn.getAttribute('aria-pressed') !== 'true'));
document.getElementById('next').addEventListener('click', () => playAt(pos + 1));
document.getElementById('prev').addEventListener('click', () => audio.currentTime > 3 ? (audio.currentTime = 0) : playAt(pos - 1));
audio.addEventListener('ended', () => playAt(pos + 1));
// A file that was renamed since, or one the browser can't play: the player used to
// sit there silent, with the song marked as playing. After a few in a row it is the
// server or the network, and going on would only mark the whole list.
audio.addEventListener('error', () => {
  if (pos < 0) return;
  const song = songs[order[pos]];
  failures += 1;
  song.querySelector('.song-note').hidden = false;
  if (failures < MAX_FAILURES && pos + 1 < order.length) {
    toast(`“${titleOf(song)}” won’t play, so it was skipped.`);
    playAt(pos + 1);
    return;
  }
  toast(failures < MAX_FAILURES ? `“${titleOf(song)}” won’t play.`
    : `${failures} songs in a row won’t play, so this stopped. Is Multi-MP3 still running?`);
  failures = 0;
  audio.pause();
  syncIcons();
});
audio.addEventListener('playing', () => {
  failures = 0;
  songs[order[pos]].querySelector('.song-note').hidden = true;
});
function toast(message, kind = 'bad') {
  const el = document.createElement('div');
  el.className = `toast ${kind}`;
  el.textContent = message;
  document.getElementById('toasts').replaceChildren(el);     // one at a time: each row keeps its own mark
  setTimeout(() => el.remove(), 8000);
}
// The lock screen's buttons, and a headset's.
if ('mediaSession' in navigator) {
  const on = { play: () => audio.play(), pause: () => audio.pause(),
    previoustrack: () => playAt(pos - 1), nexttrack: () => playAt(pos + 1), seekto: e => { audio.currentTime = e.seekTime; } };
  for (const [action, handler] of Object.entries(on)) {
    try { navigator.mediaSession.setActionHandler(action, handler); } catch (_) { /* this browser has no such button */ }
  }
}
// Without a length the lock screen has no line to jump along (#325). Not for a file whose length nobody knows.
function tellPlace() {
  if (!navigator.mediaSession?.setPositionState || !Number.isFinite(audio.duration)) return;
  navigator.mediaSession.setPositionState({ duration: audio.duration, playbackRate: audio.playbackRate, position: Math.min(audio.currentTime, audio.duration) });
}
for (const when of ['loadedmetadata', 'seeked', 'play', 'pause']) audio.addEventListener(when, tellPlace);
audio.addEventListener('play', () => syncIcons());
audio.addEventListener('pause', () => syncIcons());
function syncIcons() {
  songs.forEach((s, i) => {
    const playing = order[pos] === i && !audio.paused;
    s.querySelector('use').setAttribute('href', playing ? '#i-pause' : '#i-play');
    s.querySelector('button').setAttribute('aria-label', (playing ? 'Pause ' : 'Play ') + s.querySelector('.song-title').textContent);
  });
}
// Space toggles play/pause, unless typing.
document.addEventListener('keydown', e => {
  if (e.code !== 'Space' || pos < 0 || ['INPUT', 'TEXTAREA', 'BUTTON', 'AUDIO'].includes(document.activeElement.tagName)) return;
  e.preventDefault();
  audio.paused ? audio.play() : audio.pause();
});
