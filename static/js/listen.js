// The page that plays the library (#328): covers, one playlist, all songs, a search, and a player that stays.
// Every view is a hash (#all, #list/<folder>, #find/<words>): the page never reloads, so the music goes on, and Back works.
'use strict';

const audio = $('audio');
const BY_NAME = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' });
const ROWS = 100;               // drawn at a time: nobody scrolls through 5,000, and a phone takes seconds to make them
const MAX_FAILURES = 3;

// ── The library ─────────────────────────────────────────────────────────

let lists = [];
let every = [];                 // each song once
let readAt = 0;

// "cafe" finds "Café"
function plain(text) { return text.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase(); }
function found(songs, words) {
  const want = plain(words).split(/\s+/).filter(Boolean);
  return songs.filter(s => want.every(w => s.words.includes(w)));
}
// A song that is in several playlists, once. Without an artist there is no telling: many songs are called "Intro".
function once(songs) {
  const seen = new Set();
  return songs.filter(s => {
    const id = plain(s.title + '\n' + s.artist);
    if (!s.artist) return true;
    if (seen.has(id)) return false;
    seen.add(id);
    return true;
  });
}
async function readLibrary() {
  const { playlists } = await api('/api/listen');
  lists = playlists.map(p => {
    const list = { name: p.name, folder: p.folder, cover: p.cover };
    list.songs = p.songs.map(s => ({ title: s.title, artist: s.artist, list, words: plain(`${s.title} ${s.artist} ${p.name}`),
      url: '/api/files/' + [p.folder, ...s.file.split('/')].map(encodeURIComponent).join('/') + '/download' }));
    return list;
  });
  every = once(lists.flatMap(p => p.songs)).sort((a, b) => BY_NAME.compare(a.title, b.title));
  readAt = Date.now();
}

// ── The views ───────────────────────────────────────────────────────────

let shown = [];                 // the songs of this view, drawn or not
let drawn = 0;
let numbered = false;
let home = '';                  // the covers, or the search that was on
let homeAt = 0;                 // and how far down
const broken = new Set();       // the addresses that wouldn't play

function coverOf(list) {
  if (!list.cover) {
    const none = mk('span', 'cover');
    none.append(icon('disc'));
    return none;
  }
  const img = mk('img', 'cover');
  img.src = list.cover;
  img.alt = '';
  img.loading = 'lazy';
  return img;
}
function where() {
  const at = location.hash.slice(1), cut = at.indexOf('/');
  if (cut < 0) return { kind: at === 'all' ? 'all' : 'home', what: '' };
  let what = '';
  try { what = decodeURIComponent(at.slice(cut + 1)); } catch (_) { /* cut off half way */ }
  const kind = at.slice(0, cut);
  return { kind: kind === 'list' || (kind === 'find' && what.trim()) ? kind : 'home', what };
}
function drawView() {
  const { kind, what } = where(), list = kind === 'list' ? lists.find(p => p.folder === what) : null;
  const atHome = kind === 'home' || kind === 'find', gone = kind === 'list' && !list;
  const words = kind === 'find' ? what : '';
  const heading = gone ? 'That playlist isn’t here' : list ? list.name : kind === 'all' ? 'All songs' : 'Listen';
  if (atHome) home = location.hash.slice(1);
  setAttr($('listen-back'), 'href', '#' + home);
  $('listen-back').hidden = atHome;
  setText($('listen-heading'), heading);
  document.title = `${heading} · Multi-MP3`;
  $('home-tools').hidden = !atHome || !every.length;
  $('list-tools').hidden = atHome || gone || !every.length;
  if (atHome && $('find').value.trim() !== words.trim()) $('find').value = words;
  $('tiles').hidden = !atHome || Boolean(words);

  shown = list ? list.songs : kind === 'all' ? every : words ? found(every, words) : [];
  numbered = Boolean(list);
  const count = words && !shown.length ? `Nothing here is called “${words.trim()}”.` : plural(shown.length, 'song');
  $('listen-count').hidden = gone || !every.length || (atHome && !words);
  setText($('listen-count'), count);
  const at = document.activeElement?.closest('.track')?.dataset.i;        // drawn again under somebody's hands
  $('tracks').replaceChildren();
  drawn = 0;
  drawMore();
  if (at) $('tracks').querySelector(`[data-i="${at}"]`)?.focus();
  $('listen-empty').hidden = every.length > 0;
}
function drawMore() {
  do {
    const end = Math.min(drawn + ROWS, shown.length), part = document.createDocumentFragment();
    for (; drawn < end; drawn++) part.append(trackRow(shown[drawn], drawn));
    $('tracks').append(part);
  } while (drawn < shown.length && $('more').getBoundingClientRect().top < innerHeight + 800);
  markPlaying();
}
function trackRow(song, i) {
  const li = mk('li'), button = mk('button', 'track'), text = mk('span', 'track-text');
  button.type = 'button';
  button.dataset.i = i;
  text.append(mk('b', '', song.title), mk('span', '', numbered ? song.artist : [song.artist, song.list.name].filter(Boolean).join(', ')));
  button.append(numbered ? mk('span', 'track-n', String(i + 1)) : coverOf(song.list), text, icon('play'));
  li.append(button);
  return li;
}
function drawTiles() {
  $('tiles').replaceChildren(...lists.map(p => {
    const li = mk('li'), a = mk('a', 'tile');
    a.href = '#list/' + encodeURIComponent(p.folder);
    a.append(coverOf(p), mk('b', '', p.name), mk('span', '', plural(p.songs.length, 'song')));
    li.append(a);
    return li;
  }));
  $('find').placeholder = `Search ${plural(every.length, 'song')}`;
}
function markPlaying() {
  const now = queue[at];
  for (const button of $('tracks').querySelectorAll('.track')) {
    const song = shown[button.dataset.i], on = Boolean(now) && song.url === now.url;
    if (on) setAttr(button, 'aria-current', 'true'); else button.removeAttribute('aria-current');
    setIcon(button.lastChild, on && !audio.paused ? 'pause' : 'play');
    const text = button.querySelector('.track-text'), note = text.querySelector('.bad');
    if (broken.has(song.url) && !note) text.append(mk('span', 'bad', 'Won’t play'));
    if (!broken.has(song.url)) note?.remove();
  }
}

// Each view starts at its top, and the covers are where they were left
history.scrollRestoration = 'manual';
let last = where();
addEventListener('scroll', () => { if (['home', 'find'].includes(last.kind)) homeAt = scrollY; }, { passive: true });
addEventListener('hashchange', () => {
  const to = homeAt;
  last = where();
  drawView();
  scrollTo(0, ['home', 'find'].includes(last.kind) ? to : 0);
  $('listen-heading').focus({ preventScroll: true });
});
let said = null;
$('find').addEventListener('input', () => {
  const words = $('find').value;
  // Not a step of its own for each letter, or Back would take them off one by one
  history.replaceState(null, '', words.trim() ? '#find/' + encodeURIComponent(words) : location.pathname);
  last = where();
  drawView();
  clearTimeout(said);
  if (words.trim()) said = setTimeout(() => announce($('listen-count').textContent), 600);
});
document.querySelector('.skip').addEventListener('click', e => { e.preventDefault(); $('listen-heading').focus(); });      // #main is no view
$('find').addEventListener('keydown', e => { if (e.key === 'Enter') $('find').blur(); });       // puts the phone's keyboard away
new IntersectionObserver(seen => { if (seen[0].isIntersecting && drawn < shown.length) drawMore(); }, { rootMargin: '800px' }).observe($('more'));

// ── The player ──────────────────────────────────────────────────────────

let asked = [];                 // what was started, in its own order
let queue = [];                 // and in the order it is played
let at = -1;
let mixed = false;
let failures = 0;               // in a row
let sliding = false;

function shuffled(songs, first) {
  const rest = songs.filter((_, i) => i !== first);
  for (let i = rest.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [rest[i], rest[j]] = [rest[j], rest[i]]; }
  return first >= 0 ? [songs[first], ...rest] : rest;
}
function start(songs, i, mix) {
  if (!songs.length) return;
  asked = songs.slice();
  mixed = mix;
  queue = mix ? shuffled(asked, i) : asked.slice();
  at = mix ? 0 : i;
  failures = 0;
  playNow();
}
function setShuffle(on) {
  const now = queue[at];
  mixed = on;
  queue = on ? shuffled(asked, asked.indexOf(now)) : asked.slice();
  at = queue.indexOf(now);
  showPlaying();
}
function playNow() {
  audio.src = queue[at].url;
  audio.play().catch(() => {});       // the 'error' and 'pause' events say what came of it
  showPlaying();
  showPlace();
}
function next() {
  if (at + 1 >= queue.length) return;
  at += 1;
  playNow();
}
// Back to the start of the song first, as every player does
function previous() {
  if (audio.currentTime > 3 || at < 1) { audio.currentTime = 0; return; }
  at -= 1;
  playNow();
}
function toggle() { if (audio.paused) audio.play().catch(() => {}); else audio.pause(); }

function showPlaying() {
  const song = queue[at];
  if (!song) return;
  $('player').hidden = false;
  setText($('bar-title'), song.title);
  setText($('bar-artist'), [song.artist, song.list.name].filter(Boolean).join(', '));
  if ($('bar-cover').dataset.of !== song.list.folder) {
    $('bar-cover').dataset.of = song.list.folder;
    $('bar-cover').replaceChildren(coverOf(song.list));
  }
  setIcon($('bar-play').firstElementChild, audio.paused ? 'play' : 'pause');
  setAttr($('bar-play'), 'aria-label', audio.paused ? 'Play' : 'Pause');
  setAttr($('bar-shuffle'), 'aria-pressed', String(mixed));
  $('bar-next').disabled = at + 1 >= queue.length;
  markPlaying();
}
function clock(seconds) {
  const s = Math.floor(seconds || 0);
  return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0');
}
function showPlace() {
  const long = Number.isFinite(audio.duration) ? audio.duration : 0, seek = $('bar-seek');
  if (!sliding) {
    seek.max = Math.floor(long);
    seek.value = audio.currentTime;
  }
  const now = sliding ? Number(seek.value) : audio.currentTime;
  seek.disabled = !long;
  setAttr(seek, 'aria-valuetext', `${clock(now)} of ${clock(long)}`);
  setText($('bar-now'), clock(now));
  setText($('bar-long'), clock(long));
  setWidth($('bar-line'), long ? Math.round(now / long * 1000) / 10 : 0);
}
$('bar-seek').addEventListener('input', () => { sliding = true; showPlace(); });
$('bar-seek').addEventListener('change', () => { audio.currentTime = Number($('bar-seek').value); sliding = false; showPlace(); });
for (const when of ['timeupdate', 'loadedmetadata', 'seeked']) audio.addEventListener(when, showPlace);
for (const when of ['play', 'pause']) audio.addEventListener(when, showPlaying);
audio.addEventListener('playing', () => { failures = 0; if (broken.delete(queue[at].url)) markPlaying(); });
audio.addEventListener('ended', next);

// A run that puts a new song on top gives all the others another number, and their files another
// name. A page that was open since then would call the whole library broken.
async function readAgain() {
  const key = s => [s.list.folder, s.title, s.artist].join('\n'), was = queue[at].url;
  try { await readLibrary(); } catch (_) { return false; }
  const now = new Map(lists.flatMap(p => p.songs).map(s => [key(s), s]));
  asked = asked.map(s => now.get(key(s)) || s);
  queue = queue.map(s => now.get(key(s)) || s);
  drawTiles();
  drawView();
  return queue[at].url !== was;
}
audio.addEventListener('error', async () => {
  const src = audio.src, song = queue[at];
  if (!song) return;
  if (Date.now() - readAt > 60000 && await readAgain() && audio.src === src) { playNow(); return; }
  if (audio.src !== src) return;              // somebody chose another one meanwhile
  broken.add(song.url);
  failures += 1;
  if (failures < MAX_FAILURES && at + 1 < queue.length) {
    toast(`“${song.title}” won’t play, so it was skipped.`);
    next();
    return;
  }
  toast(failures < MAX_FAILURES ? `“${song.title}” won’t play.`
    : `${failures} songs in a row won’t play, so this stopped. Is Multi-MP3 still running?`, 'bad');
  failures = 0;
  showPlaying();
});

$('tracks').addEventListener('click', e => {
  const button = e.target.closest('.track');
  if (!button) return;
  const i = Number(button.dataset.i);
  if (queue[at]?.url === shown[i].url && !audio.error) toggle(); else start(shown, i, mixed);
});
$('shuffle-every').addEventListener('click', () => start(every, -1, true));
$('play-list').addEventListener('click', () => start(shown, 0, false));
$('shuffle-list').addEventListener('click', () => start(shown, -1, true));
$('bar-play').addEventListener('click', toggle);
$('bar-next').addEventListener('click', next);
$('bar-prev').addEventListener('click', previous);
$('bar-shuffle').addEventListener('click', () => setShuffle(!mixed));
// Space plays and pauses, unless it types or presses something
document.addEventListener('keydown', e => {
  if (e.code !== 'Space' || at < 0 || document.activeElement.closest('input, button, a')) return;
  e.preventDefault();
  toggle();
});

// ── The start ───────────────────────────────────────────────────────────

function openPage() {
  const empty = $('listen-empty');
  empty.textContent = 'Loading…';
  readLibrary().then(() => {
    if (!every.length) {
      const link = mk('a', '', 'Downloads');
      link.href = '/#links';
      empty.replaceChildren('No songs here yet. Add a playlist in ', link, ' and download it first.');
    }
    drawTiles();
    drawView();
  }).catch(e => {
    const again = mk('button', 'btn btn-sm', 'Try again');
    again.type = 'button';
    again.addEventListener('click', openPage);
    empty.replaceChildren(mk('p', '', e.message), again);
  });
}
openPage();
