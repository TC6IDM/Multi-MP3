// Draws one option of the round over the real Live tab (demo/live.js has to be in the page already).
// mockRun(over) lays out the run; mock(question, option, state) draws on it.
const FX = {
  sunday: 'https://open.spotify.com/playlist/37i9demoSundayCof02',
  gym: 'https://soundcloud.com/demo-user/sets/gym-rotation',
  close: [
    ['Mara Ellis - Golden Motel (Live at Harbour Hall)', '69% match · Harbour Sessions · 4:31 · live, 49 s longer'],
    ['Golden Motel', '61% match · Lowtide Covers · 3:40 · by someone else'],
    ['Mara Ellis - Golden Motel (slowed + reverb)', '52% match · nightdrive loops · 4:28 · slowed'],
    ['Golden Motel (Extended Mix)', '48% match · Mara Ellis · 5:58 · 2:16 longer'],
    ['Golden Motel (Karaoke Version)', '41% match · SingAlong Studio · 3:43 · karaoke'],
  ],
  next: [
    ['Lucky Shadows (Radio Edit)', '68% match · Mara Ellis · 2:51 · 38 s shorter'],
    ['Mara Ellis - Lucky Shadows (Acoustic)', '63% match · Kitchen Takes · 3:34 · acoustic'],
    ['Lucky Shadows', '58% match · The Paper Kites Club · 3:29 · by someone else'],
    ['Lucky Shadows (Sped Up)', '44% match · fastlane audio · 2:44 · sped up'],
    ['Lucky Shadows Instrumental', '40% match · BeatShelf · 3:30 · instrumental'],
  ],
};
const WHY = 'No YouTube result close enough to this song';

function mockRun(over, chosen) {
  mmpDemoLive();
  if (!over) return;
  const words = liveState.providers.spotify.links[FX.sunday].tracks.map(t => t.title);
  const list = (n, bad) => Array.from({ length: n }, (_, i) => ({ num: i + 1, id: 'demo' + i,
    title: words[i % words.length] + (i >= words.length ? ' ' + (i + 1) : ''), artists: ['Mara Ellis'],
    status: bad.includes(i + 1) ? 'failed' : 'downloaded', error: bad.includes(i + 1) ? WHY : '',
    match: chosen && n === 18 && i === 3 ? { by_hand: true, title: FX.close[0][0] } : undefined }));
  for (const [provider, link, name, n, bad] of [['spotify', FX.sunday, 'Sunday Morning Coffee', 18, chosen ? [11, 16] : [4, 11, 16]],
    ['soundcloud', FX.gym, 'GYM ROTATION', 95, [27, 63, 88]]]) {
    handleLiveEvent({ type: 'link.metadata', provider, link, tracks: list(n, bad) });
    handleLiveEvent({ type: 'link.complete', provider, link, name, code: 2 });
  }
  const finals = 'https://soundcloud.com/demo-user/sets/3am-finals';
  handleLiveEvent({ type: 'link.metadata', provider: 'soundcloud', link: finals, tracks: list(137, []) });
  handleLiveEvent({ type: 'link.complete', provider: 'soundcloud', link: finals, code: 0,
    name: 'Songs I Found At 3am While Pretending To Study For Finals (Extended Edition)' });
  const now = Date.now() / 1000;
  handleLiveEvent({ type: 'job.partial', status: 'partial', title: '', summary: '', started_at: now - 1260, finished_at: now - 20,
    counts: { total: 352, new: 171, done: chosen ? 344 : 343, failed: chosen ? 5 : 6, unavailable: 3 } });
}

function openList(provider, link) {
  if (!liveState.providers[provider].links[link].expanded) toggleTracks(provider, link);
  const entry = trackListCache[provider + '|' + link];
  entry.card = domCache.providers[provider].cards[link].root;
  return entry;
}
function arrow(row, open) {
  row.classList.add('fx-has');
  const b = mk('button', 'icon-btn fx-arrow');
  b.type = 'button';
  b.setAttribute('aria-expanded', String(!!open));
  b.setAttribute('aria-label', 'Matches for ' + row.querySelector('.trk-title').textContent);
  b.appendChild(icon('chevron'));
  row.appendChild(b);
}
function choices(songs, at, busy) {
  const box = mk('div', busy ? 'fx-busy' : '');
  songs.forEach(([title, about], i) => {
    const one = mk('label', 'fx-one' + (i === at ? ' on' : '')), pick = mk('input'), text = mk('span');
    pick.type = 'radio'; pick.name = 'fx'; pick.checked = i === at; pick.disabled = !!busy;
    text.append(mk('span', 'fx-t', title), mk('span', 'fx-s', about));
    one.append(pick, text, extLink('https://www.youtube.com/', 'Listen'));
    box.appendChild(one);
  });
  return box;
}
function button(cls, words, off) {
  const b = mk('button', cls, words);
  b.type = 'button'; b.disabled = !!off;
  return b;
}
function linkField() {
  const row = mk('div', 'fx-link'), field = mk('input');
  field.type = 'url'; field.placeholder = 'Paste a link';
  field.setAttribute('aria-label', 'Link to the song');
  row.append(field, button('btn', 'Retry with this link'));
  return row;
}
function doRow(...what) { const d = mk('div', 'fx-do'); d.append(...what); return d; }
function setRow(ref, s, ic, note, cls) {
  ref.row.dataset.s = s;
  if (cls) ref.row.classList.add(cls);
  setIcon(ref.ic, ic);
  setText(ref.note, note);
  ref.note.hidden = !note;
}

function panel(state) {
  const p = mk('div', 'fx-panel');
  if (state === 'none') {
    p.append(mk('p', '', 'YouTube has nothing like this song. Do you know where it is? Paste its link.'), linkField());
    p.appendChild(doRow(button('as-link', 'Search again')));
    return p;
  }
  const busy = state === 'busy';
  p.append(mk('p', '', 'You want: Mara Ellis, 3:42. Pick the closest one:'), choices(FX.close, 0, busy));
  if (busy) p.appendChild(doRow(button('btn btn-primary', 'Downloading…', true), mk('span', 'fx-said', 'Only this song.')));
  else p.appendChild(doRow(button('btn btn-primary', 'Retry with this one'), button('as-link', 'Search again'), button('as-link', 'Paste a link')));
  return p;
}
function windowFor(state) {
  const after = state === 'after', busy = state === 'busy', none = state === 'none';
  const shade = mk('div', 'fx-shade'), win = mk('div', 'fx-win'), top = mk('div', 'fx-top');
  win.setAttribute('role', 'dialog');
  const nav = (cls, name, ic) => { const b = mk('button', 'icon-btn ' + cls); b.type = 'button'; b.setAttribute('aria-label', name); b.appendChild(icon(ic)); return b; };
  top.append(mk('span', '', (after ? '2' : '1') + ' of 3 failed songs'), nav('fx-prev', 'Previous failed song', 'chevron'),
    nav('fx-next', 'Next failed song', 'chevron'), nav('', 'Close', 'x'));
  win.appendChild(top);
  if (after) { const ok = mk('p', 'fx-ok'); ok.append(icon('check'), mk('span', '', '“Golden Motel” is downloaded.')); win.appendChild(ok); }
  win.append(mk('h2', '', after ? 'Lucky Shadows' : 'Golden Motel'), mk('p', 'fx-want', after ? 'Mara Ellis, 3:29' : 'Mara Ellis, 3:42'));
  if (none) win.append(mk('p', '', 'YouTube has nothing like this song. Do you know where it is? Paste its link.'), linkField(), doRow(button('as-link', 'Search again')));
  else {
    win.appendChild(choices(after ? FX.next : FX.close, 0, busy));
    win.appendChild(busy ? doRow(button('btn btn-primary', 'Downloading…', true), mk('span', 'fx-said', 'Only this song.'))
      : doRow(button('btn btn-primary', 'Retry with this one'), button('as-link', 'Search again'), button('as-link', 'Paste a link')));
  }
  shade.appendChild(win);
  document.body.appendChild(shade);
}

function mock(q, option, state) {
  const list = q === 'Q2' ? openList('soundcloud', FX.gym) : openList('spotify', FX.sunday);
  const after = q === 'Q1' && state === 'after';
  const bad = after ? [11, 16] : q === 'Q2' ? [27, 63, 88] : q === 'Q3' ? [4] : [4, 11, 16];
  if (option !== 'today') {
    const inPlace = q !== 'Q1' || option === 'a';
    if (q !== 'Q2') list.card.classList.add('fx-open');
    for (const n of bad) arrow(list.rows[n].row, inPlace && q !== 'Q2' && n === 4 && state !== 'after');
    const ref = list.rows[4];
    if (q === 'Q1') {
      if (state === 'busy') setRow(ref, 'downloading', 'loader', 'Downloading “' + FX.close[0][0] + '”');
      if (option === 'b') windowFor(state);
      else if (state !== 'after') ref.row.after(panel(state));
    }
    if (q === 'Q3' && option === 'a') setRow(ref, 'pending', 'clock', 'Next in line: “' + FX.close[0][0] + '” downloads when the other songs of this playlist are done', 'fx-wait');
    if (q === 'Q3' && option === 'a') ref.row.querySelector('.fx-arrow').setAttribute('aria-expanded', 'false');
    if (q === 'Q3' && option === 'b') {
      const p = panel('open');
      p.lastChild.replaceChildren(button('btn btn-primary', 'Retry with this one', true), mk('span', 'fx-said', 'You can retry when this run is over.'));
      ref.row.after(p);
    }
    if (q === 'Q2' && option === 'a') {
      list.header.after(...bad.map(n => list.rows[n].row), mk('div', 'fx-group rest', 'The other 92'));
    }
    if (q === 'Q2' && option === 'b') {
      list.header.classList.add('fx-head');
      const words = list.header.textContent;
      list.header.replaceChildren(mk('span', '', words), button('btn btn-sm', state === 'on' ? 'All 95 songs' : 'Only the 3 failed'));
      if (state === 'on') for (const [n, r] of Object.entries(list.rows)) r.row.style.display = bad.includes(+n) ? '' : 'none';
    }
  }
  // The same place in every option: the playlist, and on a phone the song itself, or Retry is off the picture
  const phone = matchMedia('(max-width: 760px)').matches;
  const from = phone && q !== 'Q2' ? list.rows[4].row : list.card;
  // Twice: rows that were off the screen only get their real height once they are on it
  const go = () => scrollTo(0, Math.max(0, from.getBoundingClientRect().top + scrollY - (phone ? 112 : 76)));
  go();
  setTimeout(go, 120);
}
