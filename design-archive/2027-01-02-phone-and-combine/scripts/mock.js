// Draws one option over the real page: draw(question, option, state). The iPhone page under P1, P2 and D1 is the last
// round's picked mock-up (../2027-01-01-iphone-page/scripts/mock.js, option d). Every playlist, song and phone is made up.
const E = (tag, cls, ...inside) => { const n = document.createElement(tag); if (cls) n.className = cls; n.append(...inside); return n; };
const svgNS = 'http://www.w3.org/2000/svg';
function I(name) { const s = document.createElementNS(svgNS, 'svg'), u = document.createElementNS(svgNS, 'use'); s.setAttribute('class', 'icon'); u.setAttribute('href', '#i-' + name); s.append(u); return s; }
function B(words, cls, name) { const b = E('button', 'btn ' + (cls || ''), ...(name ? [I(name)] : []), words); b.type = 'button'; return b; }
function brand(p, size = 14) {
  const b = window.BRANDS[p], s = document.createElementNS(svgNS, 'svg'), d = document.createElementNS(svgNS, 'path');
  s.setAttribute('class', 'brand-svg'); s.setAttribute('viewBox', '0 0 24 24'); s.setAttribute('width', size); s.setAttribute('height', size); s.setAttribute('fill', b.color); d.setAttribute('d', b.path); s.append(d); return s;
}
const img = (name, cls = 'cover') => { const i = E('img', cls); i.src = '/api/covers/' + encodeURIComponent(name) + '.png'; i.alt = ''; return i; };
const box = (on, off) => { const i = E('input'); i.type = 'checkbox'; i.checked = on; i.disabled = !!off; return i; };
const toggle = on => E('label', 'switch', box(on), E('span'));
const P = (cls, words) => E('p', cls, words);
function ask(title, parts, buttons, cls = '') { const d = E('dialog', 'fx-ask ' + cls, E('h2', '', title), ...parts, E('div', 'dialog-actions', ...buttons)); document.body.append(d); d.showModal(); document.activeElement.blur(); }

// ── #390: the switch, and how it tells you ──
const AUTO = 'The playlists that are ticked get their new songs by themselves. It never deletes a song without your yes.';
function phonePage() { mock('Q1', 'd', 'plan'); }
function P1(key) {
  if (key === 'a') {
    phonePage();
    document.querySelector('.ip-room').after(E('div', 'fx-auto', toggle(false), E('div', '', E('b', '', 'Update when plugged in'), E('span', 'muted', AUTO))));
    return;
  }
  const b = E('div', 'sys-block', E('h2', '', 'iPhone'), P('', 'When you plug in your iPhone, the playlists that are ticked on the iPhone page get their new songs by themselves. It never deletes a song without your yes.'),
    E('div', 'fx-auto', toggle(false), E('div', '', E('b', '', 'Update Demo iPhone when plugged in'), E('span', 'muted', 'Off: songs only go over when you press Sync'))));
  $('places').closest('.sys-block').after(b);
  $('btn-yt-drop').closest('.sys-block').remove();       // says when the account on this computer was linked: the repo is public
  scrollTo(0, b.getBoundingClientRect().top + scrollY - 190);
}
const SAID = { done: ['Demo iPhone is up to date', '12 new songs went over. You can unplug it.'],
  ask: ['Delete 2 songs from Demo iPhone?', '12 new songs went over. 2 songs left their playlists here. Click to choose.'] };
function P2(key, state) {
  const [head, words] = SAID[state];
  if (key === 'a') {
    const desk = E('div', 'fx-desk', E('div', 'fx-pop', E('div', 'fx-app', I('wave'), 'Multi-MP3'), E('b', '', head), E('span', '', words)),
      E('div', 'fx-task', E('span', 'fx-tray', I('wave')), E('span', '', '6:12 PM')));
    document.body.append(desk); return;
  }
  for (const p of LISTS) { p.add = p.out = 0; p.want = p.was; }
  phonePage();
  document.querySelector('.ip-room-bar .send').remove();
  document.querySelectorAll('.ip-room-key span').forEach((s, i) => { if (i === 1) s.remove(); else s.lastChild.data = i ? 'Free 3.0 GB' : 'Your playlists 1.2 GB'; });
  document.querySelector('.ip-sum').replaceChildren(E('strong', '', 'Everything is up to date'), E('span', 'muted', '3.0 GB is free on the iPhone.'));
  document.querySelector('.ip-bar .btn').disabled = true;
  document.querySelector('.ip-lede').textContent = 'Demo iPhone is plugged in. Updated by itself today at 6:12 PM.';
  const n = state === 'done' ? E('div', 'notice notice-do fx-good', I('check'), E('span', '', E('b', '', '12 new songs went over by themselves. '), 'You can unplug it.'))
    : E('div', 'notice notice-do', I('alert'), E('span', '', E('b', '', '2 songs left their playlists here: '), 'Slow Garden and Paper Highway. Delete them from the iPhone too?'), B('Keep them', 'btn-sm btn-ghost'), B('Delete 2 songs', 'btn-sm btn-ghost-danger'));
  document.querySelector('.ip-head').after(n);
}

// ── #387: combining ──
const PARTS = [['Café Électrique', 'spotify', 11], ['Lo-fi Study Mix', 'youtube', 57], ['Bedroom Producers', 'soundcloud', 24]];
const REST = [['Late Night Drive', 'spotify', 42], ['Sunday Morning Coffee', 'spotify', 15], ['GYM ROTATION', 'soundcloud', 82], ['Live Sessions', 'youtube', 0]];
const count = n => n ? n + ' songs' : 'Nothing yet';
const RULE = 'They download as one playlist into one folder, in the order you tick them. Nothing is downloaded again.';
const SUM = '91 songs. One is in two of them and is kept once.';
function nameBox(v) { const i = E('input'); i.type = 'text'; i.value = v; return i; }
function C1(key) {
  const rows = [...document.querySelectorAll('.link-row')], groups = [...document.querySelectorAll('.link-view .btn')].pop();
  if (key === 'a') {
    groups.before(B('Combine')); document.querySelector('.link-view').classList.add('fx-two');
    const line = ([name, p, n], i) => E('label', 'fx-pickrow', box(i !== undefined), E('span', 'fx-nr', i === undefined ? '' : String(i + 1)), brand(p), E('span', 'fx-name', name), E('span', 'muted', count(n)));
    ask('Combine playlists', [P('', RULE), E('label', 'fx-label', 'Name'), nameBox('Night Mix'), E('div', 'fx-picks', ...PARTS.map(line), ...REST.map(r => line(r))), P('muted', SUM)], [B('Cancel', 'btn-ghost'), B('Combine 3 playlists', 'btn-primary')], 'fx-wide');
    return;
  }
  groups.after(B('Combine', 'fx-on')); document.querySelector('.link-view').classList.add('fx-two');
  for (const r of rows) {
    const name = r.querySelector('.link-label').value || r.querySelector('.link-label').placeholder, at = PARTS.findIndex(p => p[0] === name);
    r.querySelector('.link-grip').style.visibility = 'hidden';
    r.querySelector('.switch').replaceWith(E('label', 'fx-mark' + (at < 0 ? '' : ' on'), at < 0 ? '' : String(at + 1)));
    r.querySelectorAll('.link-run, .icon-btn').forEach(x => { x.style.visibility = 'hidden'; });
  }
  const bar = E('div', 'pick-bar fx-bar', E('div', 'fx-sum', E('strong', '', '3 playlists as one'), E('span', 'muted', SUM)), E('div', 'pick-actions', nameBox('Night Mix'), B('Cancel', 'btn-ghost'), B('Combine', 'btn-primary')));
  $('run-bar').after(bar); $('run-bar').style.display = 'none';
  rows[0].scrollIntoView({ block: 'center' }); scrollBy(0, 110);
}
function C2(key) {
  const find = n => [...document.querySelectorAll('.link-row')].find(r => (r.querySelector('.link-label').value || r.querySelector('.link-label').placeholder) === n);
  const rows = PARTS.map(p => find(p[0])), list = rows[0].parentElement;
  [...document.querySelectorAll('.link-view .btn')].pop().before(B('Combine')); document.querySelector('.link-view').classList.add('fx-two');
  const w = document.createTreeWalker($('run-bar'), NodeFilter.SHOW_TEXT); while (w.nextNode()) w.currentNode.data = w.currentNode.data.replace('8 playlists', '6 playlists');
  const acts = () => E('div', 'fx-acts', B('Change', 'btn-sm'), B('Take apart', 'btn-sm btn-ghost'));
  if (key === 'a') {
    const one = find('Lo-fi Study Mix').cloneNode(true);
    one.querySelector('.link-label').value = 'Night Mix';
    one.querySelector('.link-where').replaceChildren(...PARTS.map(p => brand(p[1])), E('span', 'link-url', '3 playlists in one folder'));
    one.querySelector('.sync').className = 'sync completed'; one.querySelector('.sync').textContent = 'Up to date · 91';
    const last = [...one.querySelectorAll('.icon-btn')].pop(); last.replaceChildren(I('chevron')); last.classList.add('fx-up');
    const inside = E('div', 'fx-inside', ...PARTS.map(([name, p, n], i) => E('div', 'fx-part', E('span', 'fx-nr', String(i + 1)), brand(p), E('span', 'fx-name', name), E('span', 'muted', count(n)))), acts());
    list.prepend(one, inside); rows.forEach(r => r.remove());
  } else {
    const head = E('div', 'fx-head', E('div', '', E('h3', '', 'Night Mix'), E('span', 'muted', '3 playlists in one folder, 91 songs')), acts());
    rows.forEach(r => r.classList.add('fx-sub')); list.prepend(head, ...rows, E('div', 'fx-end'));
  }
  list.scrollIntoView({ block: 'start' }); scrollBy(0, innerWidth < 600 ? -130 : -230);
}
const YT = ['Neon Daydream', 'Silver Echoes', 'Distant Tides (Live)', 'Lucky Parade', 'Glass Weather', 'Slow Garden', 'Hollow Signals', 'Electric Rain', 'Paper Window', 'Wild Avenue'];
function C3(key) {
  const songs = document.getElementById('songs'), rows = [...songs.querySelectorAll('.song')];
  document.querySelector('.pl-page-head h1').textContent = 'Night Mix'; document.title = 'Night Mix';
  const old = document.querySelector('.pl-page-head .cover'); old.replaceWith(img('Lo-fi Study Mix'));
  document.getElementById('meta').textContent = '91 of 91 downloaded · 523 MB';
  const play = document.getElementById('resume'); play.after(B('Combined from 3'));
  const more = YT.map((t, i) => { const r = rows[i].cloneNode(true); r.querySelector('.song-num').textContent = String(rows.length + 1 + i); r.querySelector('.song-title').textContent = t; return r; });
  const head = ([name, p, n]) => E('li', 'fx-from', brand(p, 16), E('h2', '', name), E('span', 'muted', count(n)));
  if (key === 'a') songs.replaceChildren(head(PARTS[0]), ...rows, head(PARTS[1]), ...more);
  else {
    const mark = (r, p) => { r.querySelector('.song-size').before(E('span', 'fx-src', brand(p, 15))); r.classList.add('fx-src-row'); return r; };
    songs.replaceChildren(...rows.map(r => mark(r, 'spotify')), ...more.map(r => mark(r, 'youtube')));
  }
  if (innerWidth < 600) scrollTo(0, rows[5].getBoundingClientRect().top + scrollY - 80);
}

// ── #394: the songs that are on it twice ──
const TWICE = [['Midnight Avenue', 'Théo Marchand', 3, 'Late Night Drive, GYM ROTATION, Lo-fi Study Mix', 41, 6], ['Distant Tides (Live)', 'Selma Okafor', 2, 'Late Night Drive, Lo-fi Study Mix', 28, 0],
  ['Electric Parade', 'DJ Saffron', 2, 'GYM ROTATION, Road Trip Mix', 17, 6], ['Burning Motel', 'Kito Vance', 4, 'GYM ROTATION, Late Night Drive and 2 more', 9, 2],
  ['Neon Daydream', 'Juniper Kay', 2, 'Lo-fi Study Mix, Café Électrique', 0, 0], ['Slow Garden', 'Lumen Drive', 2, 'Late Night Drive, Lo-fi Study Mix', 5, 1],
  ['Silver Echoes', 'North Arcade', 3, 'Lo-fi Study Mix, GYM ROTATION, Café Électrique', 12, 0], ['Golden Weather', 'Mara Ellis', 2, 'Café Électrique, Lo-fi Study Mix', 3, 0]];
function D1(key) {
  phonePage();
  const root = document.querySelector('.ip');
  if (key === 'a') {
    const back = E('a', 'back', I('back'), 'iPhone'); back.href = '#';
    const lost = (t, all, gone) => t === 'Electric Parade' ? 'Left as it is' : gone ? gone + ' of its ' + all + ' plays are lost' : '';
    root.replaceChildren(back, E('div', 'ip-head', E('h1', '', 'On your iPhone more than once'), P('ip-lede', 'The copy you played most stays, in every playlist the song is in now. Untick a song to leave it as it is.')),
      E('div', 'fx-twice', ...TWICE.map(([t, a, n, where, all, gone]) => E('div', 'fx-song', E('label', 'lib-pick', box(t !== 'Electric Parade')), E('div', 'lib-main', E('span', 'ip-title', t), E('span', 'ip-meta', a)),
        E('div', 'fx-where', E('span', '', n + ' copies'), E('span', 'ip-meta', where)), E('span', 'fx-lost' + (t === 'Electric Parade' ? ' off' : ''), lost(t, all, gone))))),
      E('div', 'run-bar ip-bar', E('div', 'ip-sum', E('strong', '', '51 copies to delete, 306 MB'), E('span', 'muted', '37 of 38 songs ticked. 99 plays are lost.')), B('Delete 51 copies', 'btn-danger')));
    return;
  }
  document.querySelector('.ip-room').after(E('div', 'notice notice-do fx-good', I('disc'), E('span', '', E('b', '', '38 songs are on it more than once. '), 'That takes 312 MB.'), B('Tidy up', 'btn-sm')));
  ask('Delete 52 copies from Demo iPhone?', [P('', '38 songs are on it more than once. The copy you played most stays, in every playlist the song is in now. This frees 312 MB.'),
    P('', 'How often a song was played is kept per copy, so 105 plays are lost with the others.'), E('details', 'fx-more', E('summary', '', 'Show the 38 songs'))], [B('Cancel', 'btn-ghost'), B('Delete 52 copies', 'btn-danger')]);
}
function draw(q, key, state) { ({ P1, P2, C1, C2, C3, D1 })[q](key, state); }
