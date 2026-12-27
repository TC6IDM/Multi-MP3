// Draws one option over the real page, on the made-up demo library. A drawing: nothing plays.
// mock('listen-a' | 'listen-b' | 'player-a' | 'player-b' | '…-today', 'start' | 'search')
window.mock = async (option, state) => {
  const h = (tag, cls, ...kids) => { const el = document.createElement(tag); if (cls) el.className = cls; el.append(...kids.filter(k => k != null)); return el; };
  const NS = 'http://www.w3.org/2000/svg';
  const DRAWN = {
    listen: 'M3 14h3a2 2 0 0 1 2 2v3a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-7a9 9 0 0 1 18 0v7a2 2 0 0 1-2 2h-1a2 2 0 0 1-2-2v-3a2 2 0 0 1 2-2h3',
  };
  const ico = name => {
    const s = document.createElementNS(NS, 'svg'); s.setAttribute('class', 'icon');
    if (DRAWN[name]) {
      s.setAttribute('viewBox', '0 0 24 24');
      const p = document.createElementNS(NS, 'path'); p.setAttribute('d', DRAWN[name]);
      p.setAttribute('style', 'fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round;stroke-linejoin:round'); s.append(p);
    } else { const u = document.createElementNS(NS, 'use'); u.setAttribute('href', '#i-' + name); s.append(u); }
    return s;
  };
  const cover = it => { if (!it?.cover) return h('div', 'cover', ico('disc')); const i = h('img', 'cover'); i.src = it.cover; i.alt = ''; return i; };
  const ib = (name, cls = '') => h('button', 'icon-btn ' + cls, ico(name));
  const page = address => new Promise(done => { const x = new XMLHttpRequest(); x.open('GET', address); x.responseType = 'document'; x.onload = () => done(x.response); x.send(); });
  const items = (await (await fetch('/api/library')).json()).items.filter(i => i.files);
  const songs = [];
  for (const it of items) for (const li of (await page('/playlist/' + encodeURIComponent(it.folder))).querySelectorAll('.song[data-file]')) {
    songs.push({ title: li.querySelector('.song-title').textContent, artist: li.querySelector('[data-rename]')?.dataset.artist || '', it });
  }
  const gym = songs.filter(s => s.it.folder === 'GYM ROTATION'), now = gym[2];
  const text = (s, second) => h('div', 'mk-t', h('b', '', s.title), h('span', '', second ?? [s.artist, s.it.name].filter(Boolean).join(', ')));
  const list = (some, act = 'play') => h('ul', 'mk-songs', ...some.map(s => h('li', '', cover(s.it), text(s), ib(act))));
  const seek = () => h('div', 'mk-seek', '1:14', h('div', 'r', h('i')), '3:15');
  const count = n => n + (n === 1 ? ' song' : ' songs');

  const bar = () => {
    document.body.classList.add('mk-room');
    const wide = innerWidth > 760;
    const el = h('div', 'mk-bar', wide ? null : h('div', 'mk-line', h('i')), h('div', 'mk-bar-in' + (wide ? ' wide' : ''), cover(now.it), text(now), wide ? seek() : null,
      h('div', 'mk-btns', ib('shuffle', 'extra'), ib('prev', 'extra'), ib('pause', 'main'), ib('next'))));
    document.body.append(el);
  };

  if (option === 'listen-a') {
    const top = document.querySelector('.topbar-inner');
    document.querySelector('nav.tabs').style.display = 'none';
    top.append(h('button', 'btn btn-ghost mk-top', ico('back'), 'Downloads'));
    const field = h('input'); field.type = 'search'; field.placeholder = 'Search ' + count(songs.length);
    const main = document.querySelector('main');
    main.replaceChildren(h('h1', '', 'Listen'),
      h('div', 'mk-tools', field, h('button', 'btn btn-primary', ico('shuffle'), 'Shuffle everything'), state === 'search' ? null : h('button', 'btn', 'All songs')));
    if (state === 'search') {
      field.value = 'window';
      const hits = songs.filter(s => s.title.toLowerCase().includes('window'));
      main.append(h('h2', 'mk-h', count(hits.length)), list(hits.slice(0, 12)));
    } else {
      main.append(h('ul', 'mk-grid', ...items.map(it => h('li', '', cover(it), h('b', '', it.name), h('span', 'n', count(it.files))))));
    }
    bar();
  }
  if (option === 'listen-b') {
    const field = document.querySelector('#panel-library input[type="search"]'); field.placeholder = 'Playlists and songs';
    if (state === 'search') { field.value = 'window'; field.dispatchEvent(new Event('input', { bubbles: true })); await new Promise(r => setTimeout(r, 400)); }
    for (const row of document.querySelectorAll('.lib-row')) {
      const c = row.querySelector('.cover'), b = h('button', 'mk-cover-play'); c.replaceWith(b); b.append(c, ico('play'));
    }
    if (state === 'search') {
      const hits = songs.filter(s => s.title.toLowerCase().includes('window'));
      const box = document.getElementById('file-list');
      box.replaceChildren(h('h2', 'mk-h', count(hits.length)), list(hits.slice(0, 12)));
    }
    bar();
  }
  if (option === 'listen-today' && state === 'search') {
    const field = document.querySelector('#panel-library input[type="search"]'); field.value = 'window'; field.dispatchEvent(new Event('input', { bubbles: true }));
    await new Promise(r => setTimeout(r, 400));
  }
  if (option.startsWith('player')) {
    const rows = [...document.querySelectorAll('.song[data-file]')], row = rows[2];
    row.classList.add('playing'); row.querySelector('use').setAttribute('href', '#i-pause');
    if (option === 'player-today') { document.getElementById('player').hidden = false; document.getElementById('now-playing').textContent = now.title; }
    const next = n => h('div', 'mk-next', h('h2', 'mk-h', 'Up next'), list(gym.slice(3, 3 + n), 'x'));
    const buttons = () => h('div', 'mk-btns', ib('shuffle'), ib('prev'), ib('pause', 'main'), ib('next'), ib('refresh'));
    if (option === 'player-a') {
      const b = buttons();
      document.body.append(h('div', 'mk-full', h('div', 'mk-full-head', ib('chevron'), now.it.name, h('span', '', '3 of ' + gym.length)),
        h('div', 'mk-play', cover(now.it), text(now, now.artist || now.it.name), seek(), b), next(12)));
    }
    if (option === 'player-b') {
      const b = buttons();
      document.body.append(h('div', 'mk-sheet', h('div', 'mk-sheet-in', h('div', 'row', cover(now.it), text(now), ib('chevron')), seek(), b, next(5))));
    }
  }
  await Promise.all([...document.images].map(i => { i.loading = 'eager'; return i.decode().catch(() => {}); }));
  await document.fonts.ready;
};
