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
const where = () => viewOf(location.hash.slice(1));
function viewOf(at) {
  const cut = at.indexOf('/');
  if (cut < 0) return { kind: at === 'all' ? 'all' : 'home', what: '' };
  let what = '';
  try { what = decodeURIComponent(at.slice(cut + 1)); } catch (_) { /* cut off half way */ }
  const kind = at.slice(0, cut);
  return { kind: kind === 'list' || (kind === 'find' && what.trim()) ? kind : 'home', what };
}
function songsOf({ kind, what }) {
  return kind === 'list' ? lists.find(p => p.folder === what)?.songs || [] : kind === 'all' ? every : kind === 'find' ? found(every, what) : [];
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

  shown = songsOf({ kind, what });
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
  // It only tells of a change, and somebody who is at the end before the next frame makes none:
  // watched anew, it always says where the end is
  nearEnd.unobserve($('more'));
  nearEnd.observe($('more'));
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
const nearEnd = new IntersectionObserver(seen => { if (seen.at(-1).isIntersecting && drawn < shown.length) drawMore(); }, { rootMargin: '800px' });

// ── The player ──────────────────────────────────────────────────────────

let asked = [];                 // what was started, in its own order
let queue = [];                 // and in the order it is played
let at = -1;
let mixed = false;
let failures = 0;               // in a row
let sliding = null;             // the line that is being dragged
let repeat = 'off';             // 'all' or 'one'
const AHEAD = 50;               // of what comes next, how much is listed
let from = '';                  // the view it was started in
let resumeAt = 0;               // a song from last time that nobody has pressed play on: where it was
let waiting = false;

function shuffled(songs, first) {
  const rest = songs.filter((_, i) => i !== first);
  for (let i = rest.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [rest[i], rest[j]] = [rest[j], rest[i]]; }
  return first >= 0 ? [songs[first], ...rest] : rest;
}
function lineUp(songs, i, mix, view) {
  asked = songs.slice();
  mixed = mix;
  queue = mix ? shuffled(asked, i) : asked.slice();
  at = mix ? 0 : i;
  from = view;
  failures = 0;
}
function start(songs, i, mix, view = location.hash.slice(1)) {
  if (!songs.length) return;
  lineUp(songs, i, mix, view);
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
  waiting = false;
  resumeAt = 0;
  audio.src = queue[at].url;
  audio.play().catch(() => {});       // the 'error' and 'pause' events say what came of it
  showPlaying();
  showPlace();
}
function next() {
  if (at + 1 >= queue.length && repeat !== 'all') return;
  at = (at + 1) % queue.length;
  playNow();
}
function ended() {
  if (repeat !== 'one') { next(); return; }
  audio.currentTime = 0;
  audio.play().catch(() => {});
}
const REPEAT = { off: ['all', 'Repeat: off'], all: ['one', 'Repeat: everything'], one: ['off', 'Repeat: this song'] };
function setRepeat(to) { repeat = to; showPlaying(); }
// Back to the start of the song first, as every player does
function previous() {
  if (audio.currentTime > 3 || at < 1) { audio.currentTime = 0; return; }
  at -= 1;
  playNow();
}
function toggle() { waiting = false; if (audio.paused) audio.play().catch(() => {}); else audio.pause(); }

function showPlaying() {
  const song = queue[at];
  if (!song) return;
  $('player').hidden = false;
  if ($('bar-title').textContent !== song.title) announce([song.title, song.artist].filter(Boolean).join(', '));
  setText($('bar-title'), song.title);
  setText($('bar-artist'), [song.artist, song.list.name].filter(Boolean).join(', '));
  setAttr($('bar-open'), 'aria-label', `Open the player: ${song.title}`);
  setText($('full-title'), song.title);
  setText($('full-artist'), song.artist);
  setText($('full-list'), song.list.name);
  setText($('full-place'), `${at + 1} of ${queue.length}`);
  for (const box of [$('bar-cover'), $('full-cover')]) {
    if (box.dataset.of === song.list.folder) continue;
    box.dataset.of = song.list.folder;
    box.replaceChildren(coverOf(song.list));
  }
  const buttons = { toggle: [audio.paused ? 'play' : 'pause', audio.paused ? 'Play' : 'Pause'], repeat: [repeat === 'one' ? 'repeat-one' : 'repeat', REPEAT[repeat][1]] };
  for (const button of document.querySelectorAll('[data-do]')) {
    const [name, label] = buttons[button.dataset.do] || [];
    if (name) { setIcon(button.firstElementChild, name); setAttr(button, 'aria-label', label); }
    if (button.dataset.do === 'shuffle') setAttr(button, 'aria-pressed', String(mixed));
    if (button.dataset.do === 'repeat') button.classList.toggle('on', repeat !== 'off');
    if (button.dataset.do === 'next') button.disabled = at + 1 >= queue.length && repeat !== 'all';
  }
  drawQueue();
  markPlaying();
  showOnLockScreen(song);
}

// What the phone shows while it is locked, and a headset's buttons
let locked = null;
function showOnLockScreen(song) {
  if (!('mediaSession' in navigator) || locked === song) return;
  locked = song;
  navigator.mediaSession.metadata = new MediaMetadata({ title: song.title, artist: song.artist, album: song.list.name,
    artwork: song.list.cover ? [{ src: song.list.cover }] : [] });
}
function placeOnLockScreen() {
  if (!navigator.mediaSession?.setPositionState || !Number.isFinite(audio.duration)) return;
  navigator.mediaSession.setPositionState({ duration: audio.duration, playbackRate: audio.playbackRate, position: Math.min(audio.currentTime, audio.duration) });
}
if ('mediaSession' in navigator) {
  const on = { play: () => { if (audio.paused) toggle(); }, pause: () => audio.pause(), previoustrack: previous, nexttrack: next,
    seekto: e => { audio.currentTime = e.seekTime; } };
  for (const [what, does] of Object.entries(on)) {
    try { navigator.mediaSession.setActionHandler(what, does); } catch (_) { /* this browser has no such button */ }
  }
}
for (const when of ['loadedmetadata', 'seeked', 'play', 'pause']) audio.addEventListener(when, placeOnLockScreen);

// Where you were, for the next time the page is opened. A phone throws a page away whenever it likes.
const songKey = s => [s.list.folder, s.title, s.artist].join('\n');
let savedAt = 0;
function remember() {
  if (at < 0 || waiting) return;
  savedAt = Date.now();
  try { localStorage.setItem('mm3-listen', JSON.stringify({ from, song: songKey(queue[at]), at: audio.currentTime, mixed, repeat })); } catch (_) { /* private mode */ }
}
function pickUp() {
  let was;
  try { was = JSON.parse(localStorage.getItem('mm3-listen')); } catch (_) { /* private mode, or not ours */ }
  if (!was || typeof was.from !== 'string') return;
  const songs = songsOf(viewOf(was.from)), i = songs.findIndex(s => songKey(s) === was.song);
  if (i < 0) return;                          // it isn't there any more
  lineUp(songs, i, Boolean(was.mixed), was.from);
  repeat = REPEAT[was.repeat] ? was.repeat : 'off';
  waiting = true;                             // ready, and quiet until somebody presses play
  resumeAt = Number(was.at) || 0;
  audio.src = queue[at].url;
  showPlaying();
}
audio.addEventListener('loadedmetadata', () => {
  if (resumeAt && resumeAt < audio.duration - 5) audio.currentTime = resumeAt;
  resumeAt = 0;
});
audio.addEventListener('timeupdate', () => { if (Date.now() - savedAt > 5000) remember(); });
for (const when of ['pause', 'seeked']) audio.addEventListener(when, remember);
addEventListener('pagehide', remember);

// What comes next. Only while somebody can see it, and only when it changed.
let queueDrawn = [];
function drawQueue() {
  if (!$('full').open) { queueDrawn = []; return; }
  const ahead = queue.slice(at + 1, at + 1 + AHEAD), rest = queue.length - at - 1 - ahead.length;
  setText($('queue-rest'), rest ? `and ${plural(rest, 'more song')}` : ahead.length ? '' : repeat === 'all' ? 'Starts again from the first song' : 'This is the last song');
  if (ahead.length === queueDrawn.length && ahead.every((s, i) => s === queueDrawn[i])) return;
  queueDrawn = ahead;
  $('queue').replaceChildren(...ahead.map((song, i) => {
    const li = mk('li'), play = mk('button', 'track'), text = mk('span', 'track-text'), out = mk('button', 'icon-btn');
    play.type = out.type = 'button';
    play.dataset.ahead = out.dataset.ahead = i;
    text.append(mk('b', '', song.title), mk('span', '', [song.artist, song.list.name].filter(Boolean).join(', ')));
    play.append(coverOf(song.list), text);
    out.append(icon('x'));
    out.setAttribute('aria-label', `Take out ${song.title}`);
    li.append(play, out);
    return li;
  }));
}
$('queue').addEventListener('click', e => {
  const button = e.target.closest('button');
  if (!button) return;
  const i = Number(button.dataset.ahead), song = queue[at + 1 + i];
  if (button.classList.contains('track')) { at += 1 + i; playNow(); return; }
  queue.splice(at + 1 + i, 1);                // out of what plays now: the playlist and the file stay
  asked.splice(asked.indexOf(song), 1);
  showPlaying();
  announce(`${song.title} taken out`);
  const left = $('queue').querySelectorAll('.icon-btn');
  (left[Math.min(i, left.length - 1)] || $('full-close')).focus();
});

// The whole screen. A dialog keeps the keyboard inside and gives it back after; a step in the
// history, so a phone's Back closes it instead of leaving the page.
if (history.state?.player) history.replaceState(null, '');
function openFull() {
  $('full').append(document.querySelector('.toasts'));       // or what they say is behind it
  $('full').showModal();
  history.pushState({ player: true }, '');
  $('full').scrollTo(0, 0);
  drawQueue();
}
$('bar-open').addEventListener('click', openFull);
$('full-close').addEventListener('click', () => $('full').close());
$('full').addEventListener('close', () => {
  document.body.append(document.querySelector('.toasts'));
  if (history.state?.player) history.back();
});
addEventListener('popstate', () => { if ($('full').open && !history.state?.player) $('full').close(); });
function clock(seconds) {
  const s = Math.floor(seconds || 0);
  return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0');
}
function showPlace() {
  const long = Number.isFinite(audio.duration) ? audio.duration : 0, now = sliding ? Number(sliding.value) : audio.currentTime;
  for (const box of document.querySelectorAll('.seek')) {
    const line = box.querySelector('input');
    if (line !== sliding) {
      line.max = Math.floor(long);
      line.value = now;
    }
    line.disabled = !long;
    setAttr(line, 'aria-valuetext', `${clock(now)} of ${clock(long)}`);
    setText(box.firstElementChild, clock(now));
    setText(box.lastElementChild, clock(long));
  }
  setWidth($('bar-line'), long ? Math.round(now / long * 1000) / 10 : 0);
}
for (const line of document.querySelectorAll('.seek input')) {
  line.addEventListener('input', () => { sliding = line; showPlace(); });
  line.addEventListener('change', () => { audio.currentTime = Number(line.value); sliding = null; showPlace(); });
  line.addEventListener('keydown', e => {
    const step = { ArrowLeft: -5, ArrowDown: -5, ArrowRight: 5, ArrowUp: 5 }[e.key];     // a second at a time is no use
    if (!step) return;
    e.preventDefault();
    audio.currentTime = Math.max(0, Math.min(Number(line.max), audio.currentTime + step));
    showPlace();
  });
}
for (const when of ['timeupdate', 'loadedmetadata', 'seeked']) audio.addEventListener(when, showPlace);
for (const when of ['play', 'pause']) audio.addEventListener(when, showPlaying);
audio.addEventListener('playing', () => { failures = 0; if (broken.delete(queue[at].url)) markPlaying(); });
audio.addEventListener('ended', ended);

// A run that puts a new song on top gives all the others another number, and their files another
// name. A page that was open since then would call the whole library broken.
async function readAgain() {
  const was = queue[at].url;
  try { await readLibrary(); } catch (_) { return false; }
  const now = new Map(lists.flatMap(p => p.songs).map(s => [songKey(s), s]));
  asked = asked.map(s => now.get(songKey(s)) || s);
  queue = queue.map(s => now.get(songKey(s)) || s);
  drawTiles();
  drawView();
  return queue[at].url !== was;
}
audio.addEventListener('error', async () => {
  const src = audio.src, song = queue[at];
  if (!song) return;
  if (waiting) { at = -1; queue = []; $('player').hidden = true; markPlaying(); return; }     // from last time, and gone: say nothing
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
$('shuffle-every').addEventListener('click', () => start(every, -1, true, 'all'));
$('play-list').addEventListener('click', () => start(shown, 0, false));
$('shuffle-list').addEventListener('click', () => start(shown, -1, true));
const DO = { toggle, next, previous, shuffle: () => setShuffle(!mixed), repeat: () => setRepeat(REPEAT[repeat][0]) };
for (const button of document.querySelectorAll('[data-do]')) button.addEventListener('click', () => DO[button.dataset.do]());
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
    pickUp();
  }).catch(e => {
    const again = mk('button', 'btn btn-sm', 'Try again');
    again.type = 'button';
    again.addEventListener('click', openPage);
    empty.replaceChildren(mk('p', '', e.message), again);
  });
}
openPage();
