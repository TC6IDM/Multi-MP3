// Draws one option of the round over the real page: mock(question, option, state). Every playlist, song and phone is made up.
const el = (tag, cls, ...inside) => { const n = mk(tag, cls || ''); n.append(...inside); return n; };
const press = (words, cls, name) => { const b = el('button', 'btn ' + (cls || ''), ...(name ? [icon(name)] : []), words); b.type = 'button'; return b; };
const LONG = 'Songs I Found At 3am While Pretending To Study For Finals (Extended Edition)';
// was: on the phone now. want: ticked. add/out: what a sync would change
const LISTS = [
  { name: 'GYM ROTATION', songs: 82, mb: 476, was: 1, want: 1, add: 12, out: 0, send: 74, cover: 'GYM ROTATION' },
  { name: 'Late Night Drive', songs: 42, mb: 250, was: 1, want: 1, add: 0, out: 0, cover: 'Late Night Drive' },
  { name: 'Lo-fi Study Mix', songs: 57, mb: 355, was: 1, want: 1, add: 4, out: 1, send: 25, cover: 'Lo-fi Study Mix' },
  { name: 'Café Électrique', songs: 11, mb: 50, was: 1, want: 0 },
  { name: 'Sunday Morning Coffee', songs: 15, mb: 96, was: 0, want: 1, add: 15, out: 0, send: 96, cover: 'Sunday Morning Coffee' },
  { name: 'Bedroom Producers', songs: 24, mb: 142, was: 0, want: 0, cover: 'Bedroom Producers' },
  { name: LONG, songs: 104, mb: 620, was: 0, want: 0, cover: LONG },
  { name: 'Live Sessions', songs: 0, was: 0, want: 0, none: 1 },
];
const OWN = { name: 'Road Trip Mix', songs: 31, own: 1 };
const many = n => n === 1 ? '1 song' : n + ' songs';
function cover(p) {
  if (!p.cover) { const d = el('div', 'cover', icon(p.own ? 'phone' : 'disc')); return d; }
  const i = mk('img', 'cover'); i.src = '/api/covers/' + encodeURIComponent(p.cover) + '.png'; i.alt = ''; return i;
}
function say(p, state) {          // one line: where this playlist stands
  const as = (cls, name, words) => { const s = el('span', 'ip-say ' + cls, icon(name), el('span', '', words)); return s; };
  if (p.own) return as('dim', 'phone', 'Made on the iPhone. Stays as it is');
  if (p.none) return as('dim', 'clock', 'Nothing downloaded yet');
  if (state === 'sync' && p.want) {
    if (p.name === 'GYM ROTATION') return as('ok', 'check', '12 songs sent');
    if (p.name === 'Lo-fi Study Mix') return as('run', 'loader', '2 of 4 sent');
    if (p.add) return as('dim', 'clock', 'Waiting, ' + many(p.add));
  }
  if (p.was && !p.want) return as('warn', 'x', state === 'sync' ? 'Comes off at the end' : 'Comes off at the next Sync');
  if (p.was && p.add) return as('new', 'refresh', p.add + ' to add' + (p.out ? ', ' + p.out + ' to take out' : ''));
  if (p.was) return as('ok', 'check', 'Up to date');
  if (p.want) return as('new', 'plus', many(p.add) + ' to send, ' + p.send + ' MB');
  return as('dim', 'phone', 'Not on it');
}
function tick(p, state) {
  const l = el('label', 'lib-pick'), b = mk('input');
  b.type = 'checkbox'; b.checked = !!p.want || !!p.own; b.disabled = !!p.none || !!p.own || state === 'sync'; b.setAttribute('aria-label', p.name);
  l.append(b); return l;
}
const meta = p => p.none ? '12 songs in the list' : many(p.songs) + (p.mb ? ', ' + p.mb + ' MB' : '');
function main(p) { const n = el('span', 'lib-name', p.name); return el('div', 'lib-main', n, el('div', 'ip-meta', meta(p))); }

function head(state, songs) {
  const h = el('div', 'ip-head');
  h.append(el('h1', '', 'iPhone'));
  if (state !== 'off') h.append(el('p', 'ip-lede', 'Demo iPhone is plugged in. Last synced yesterday at 9:14 PM.'));
  return h;
}
function offNotice() {
  return el('div', 'notice ip-off', icon('phone'), el('span', '', el('b', '', 'No iPhone plugged in. '), 'This is what was on Demo iPhone yesterday at 9:14 PM. You can already choose playlists. Sync works once it is plugged into this computer and unlocked.'));
}
function tools(which, words) {
  const seg = el('div', 'segmented');
  for (const w of ['Playlists', 'Songs']) { const i = mk('input'); i.type = 'radio'; i.name = 'ip'; i.checked = w === which; seg.append(el('label', '', i, el('span', '', w))); }
  const s = mk('input'); s.type = 'search'; s.placeholder = words || 'Search playlists';
  return el('div', 'ip-tools', ...(which ? [seg] : []), s);
}
function bar(state, off) {
  const b = el('div', 'run-bar ip-bar');
  if (state === 'sync') {
    const fill = el('div', 'fill'); fill.style.width = '46%';
    b.append(el('div', 'ip-now', el('strong', '', 'Sending 15 of 31'), el('span', 'muted', 'Velvet Satellites')),
      el('div', 'progress', el('div', 'bar', fill)), press('Stop', '', 'stop'));
    return b;
  }
  const go = press(state === 'off' ? 'Sync' : 'Sync', 'btn-primary', 'refresh');
  if (state === 'off') go.disabled = true;
  b.append(el('div', 'ip-sum', el('strong', '', '31 songs to send, 195 MB'),
    el('span', 'muted', (off === false ? '' : '1 playlist comes off. ') + (state === 'off' ? 'Plug in your iPhone to sync.' : 'Leaves 2.9 GB free.'))), go);
  return b;
}
function room() {
  const seg = (cls, grow) => { const s = el('i', cls); s.style.flexGrow = grow; return s; };
  const key = (cls, words) => el('span', '', el('i', cls), words);
  return el('div', 'ip-room', el('div', 'ip-room-bar', seg('have', 1080), seg('send', 195), seg('free', 2970)),
    el('div', 'ip-room-key', key('have', 'Your playlists 1.1 GB'), key('send', 'This Sync 195 MB'), key('free', 'Free afterwards 2.9 GB')));
}
function row(p, state) { return el('div', 'ip-row' + (p.was && !p.want && !p.own ? ' leaves' : ''), tick(p, state), cover(p), main(p), say(p, state)); }

const layouts = {
  a(root, state) {                                   // one list with ticks
    const on = LISTS.filter(p => p.was), no = LISTS.filter(p => !p.was);
    root.append(tools('Playlists'), el('h2', 'ip-h', 'On your iPhone'), ...on.map(p => row(p, state)), row(OWN, state),
      el('h2', 'ip-h', 'Not on it'), ...no.map(p => row(p, state)));
  },
  b(root, state) {                                   // two sides: a playlist goes across
    const side = (p, there) => {
      const moved = !!p.was !== !!p.want && !p.own;
      const act = p.own || p.none ? el('span') : press(moved ? 'Undo' : there ? 'Take off' : 'Add', 'btn-sm' + (moved || there ? ' btn-ghost' : ''));
      if (state === 'sync' && act.tagName === 'BUTTON') act.disabled = true;
      return el('div', 'ip-row ip-side' + (moved ? ' moved' : ''), cover(p), el('div', 'lib-main', el('span', 'lib-name', p.name), moved && p.want || there || p.none ? say(p, state) : moved ? say(p, state) : el('div', 'ip-meta', meta(p))), act);
    };
    const here = [...LISTS.filter(p => !p.want)], there = [...LISTS.filter(p => p.want), OWN];
    root.append(tools('Playlists'), el('div', 'ip-two',
      el('section', '', el('h2', 'ip-h', 'On your iPhone'), ...there.map(p => side(p, true))),
      el('section', '', el('h2', 'ip-h', 'Only on this computer'), ...here.map(p => side(p, false)))));
  },
  c(root, state) {                                   // the covers, and the room they take
    const tile = p => {
      const t = el('div', 'ip-tile' + (p.want || p.own ? ' on' : '') + (p.none ? ' none' : p.own ? ' own' : ''));
      const c = el('div', 'ip-art', cover(p), el('span', 'ip-tick', ...(p.want || p.own ? [icon(p.own ? 'phone' : 'check')] : [])));
      t.append(c, el('span', 'lib-name', p.name), say(p, state)); return t;
    };
    root.append(room(), tools('Playlists'), el('div', 'ip-tiles', ...[...LISTS.slice(0, 7), OWN, LISTS[7]].map(tile)));
  },
};
layouts.d = (root, state) => { root.append(room()); layouts.a(root, state); };       // the owner's pick: A with C's bar
const SONGS = [
  ['Burning Motel', 'Kito Vance', ['GYM ROTATION'], '3:41'], ['Distant Tides (Live)', 'Selma Okafor', ['Late Night Drive', 'Lo-fi Study Mix'], '4:08'],
  ['Electric Parade', 'DJ Saffron', ['GYM ROTATION'], '2:57'], ['Golden Weather', 'Mara Ellis', ['Café Électrique'], '3:22'],
  ['Hollow Window', 'Oslo Night Bus', ['Road Trip Mix'], '3:50', 1], ['Lucky Satellites', 'Ruby & The Tramlines', ['Late Night Drive'], '3:13'],
  ['Midnight Avenue', 'Théo Marchand', ['Late Night Drive', 'GYM ROTATION'], '4:31'], ['Neon Daydream', 'Juniper Kay', ['Lo-fi Study Mix'], '2:44'],
  ['Paper Highway', 'Faded Postcards', [], '3:36', 1], ['Quiet Signals (Acoustic)', 'The Long Weekends', ['Café Électrique'], '3:05'],
  ['Silver Echoes', 'North Arcade', ['Lo-fi Study Mix'], '3:58'], ['Slow Garden', 'Lumen Drive', ['Late Night Drive'], '4:12'],
];
const songRow = (s, plain) => el('div', 'ip-song' + (plain ? ' plain' : ''), el('div', 'lib-main', el('span', 'ip-title', s[0]), el('span', 'ip-meta', s[1])),
  ...(plain ? [] : [el('span', 'ip-in' + (s[2].length ? '' : ' dim'), s[2].length ? s[2].join(', ') : 'In no playlist')]), el('span', 'ip-len', s[3]));
function songs(root, key) {
  if (key === 'a') {
    const pick = mk('select'); for (const w of ['All songs', 'Not from Multi-MP3', 'In no playlist']) pick.append(el('option', '', w));
    const t = tools('Songs', 'Search songs and artists'); t.append(pick);
    root.append(t, el('p', 'ip-count', '220 songs on it: 177 from Multi-MP3, and 43 that came another way and are only shown.'), ...SONGS.map(s => songRow(s)));
    return;
  }
  const open = (p, yes) => { const r = row(p, ''); r.classList.add('opens'); const c = el('span', 'icon-btn' + (yes ? ' up' : ''), icon('chevron')); r.append(c); return r; };
  const on = LISTS.filter(p => p.was), inside = SONGS.filter(s => s[2].includes('Late Night Drive'));
  root.append(tools(null, 'Search playlists, songs and artists'), el('h2', 'ip-h', 'On your iPhone'), open(on[0]), open(on[1], true),
    el('div', 'ip-inside', ...inside.map(s => songRow(s, true)), el('p', 'ip-count', 'And 38 more')), open(on[2]), open(on[3]), open(OWN),
    (() => { const r = open({ name: 'In no playlist', songs: 12, own: 1 }); r.querySelector('.ip-say span').textContent = 'Came another way. Stays as it is'; return r; })());
}
const GONE = 'Golden Weather, Quiet Signals, Glass Rain, Broken Hearts, Wild Shadows and 4 more';
function dialog(title, parts, buttons) {
  const d = el('dialog', 'ip-ask', el('h2', '', title), ...parts, el('div', 'dialog-actions', ...buttons));
  document.body.append(d); d.showModal(); document.activeElement.blur();
}
function sync(key, off) {
  if (key === 'a') {
    if (off) dialog('Delete the songs of Café Électrique too?', [el('p', '', 'The playlist comes off your iPhone. 9 of its 11 songs are in no other playlist there:'), el('p', 'ip-names', GONE)],
      [press('Cancel', 'btn-ghost'), press('Keep the songs'), press('Delete 9 songs', 'btn-danger')]);
    return;
  }
  const line = (name, cls, head, words) => el('div', 'ip-line ' + cls, icon(name), el('div', '', el('b', '', head), el('span', 'ip-meta', words)));
  const box = mk('input'); box.type = 'checkbox';
  dialog('Sync Demo iPhone?', [
    line('plus', 'new', '31 songs to send, 195 MB', 'GYM ROTATION 12, Lo-fi Study Mix 4, Sunday Morning Coffee 15'),
    line('x', '', '1 song leaves a playlist', 'Slow Garden, from Lo-fi Study Mix. It stays on the iPhone'),
    ...(off ? [line('trash', 'warn', '1 playlist comes off', 'Café Électrique'), el('label', 'ip-box', box, el('span', '', 'Also delete its 9 songs that no other playlist there has: ' + GONE))] : []),
    el('p', 'ip-count', 'Then 2.9 GB is free on the iPhone.')],
    [press('Cancel', 'btn-ghost'), press('Sync now', 'btn-primary')]);
}
function mock(q, key, state) {
  const tab = $('tab-library').cloneNode(false); tab.id = 'tab-iphone'; tab.textContent = 'iPhone';
  document.querySelectorAll('.tab').forEach(t => t.setAttribute('aria-selected', 'false'));
  tab.setAttribute('aria-selected', 'true'); $('tab-library').after(tab);
  document.querySelectorAll('main > section').forEach(s => { s.hidden = true; });
  const root = el('section', 'ip'); document.querySelector('main').prepend(root);
  const plain = q === 'Q3' && state === 'plain';
  if (plain) { LISTS[3].want = 1; LISTS[3].add = LISTS[3].out = 0; }
  const at = plain && key === 'a' ? 'sync' : state;
  root.append(head(at)); if (at === 'off') root.append(offNotice());
  if (q === 'Q2') songs(root, key); else layouts[q === 'Q1' ? key : 'a'](root, at);
  root.append(bar(at, !plain));
  if (q === 'Q3') sync(key, !plain);
  tab.scrollIntoView({ block: 'nearest', inline: 'center' }); scrollTo(0, 0);
}
