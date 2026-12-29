// Draws one option of the round over the real page. mock(question, option, state).
const WORDS = {
  why: 'YouTube sometimes refuses songs to somebody who isn’t signed in: “confirm you’re not a bot”. With an account linked, songs download as that account. Videos with an age limit work too.',
  spare: 'Use a spare Google account. YouTube can block an account that downloads a lot, and your own also has your mail and photos.',
  wait: 'Waiting for you to close that window…',
  off: 'YouTube no longer accepts this sign-in, so songs download as a guest again.',
};
const el = (tag, cls, words) => mk(tag, cls || '', words);
function press(words, cls) { const b = el('button', 'btn ' + (cls || ''), words); b.type = 'button'; return b; }
function line(cls, name, words) { const p = el('p', cls); p.append(icon(name), el('span', '', words)); return p; }
function row(...what) { const d = el('div', 'sys-actions'); d.append(...what); return d; }
function note(words) { const d = el('div', 'notice'); d.append(icon('alert'), el('span', '', words)); return d; }
function steps() {
  const ol = el('ol', 'fx-steps');
  for (const s of ['A browser window has opened, separate from your own browser. Sign in to YouTube there.',
    'When you see YouTube’s home page, close that window.',
    'The app keeps the YouTube sign-in on this computer and deletes everything else from that window.']) ol.appendChild(el('li', '', s));
  return ol;
}
function block() {
  const b = el('div', 'sys-block yt');
  b.appendChild(el('h2', '', 'YouTube account'));
  $('places').closest('.sys-block').after(b);
  return b;
}
function system(q, key, state) {
  const b = block();
  if (state === 'linked' || q === 'Q3') {
    b.append(line('fx-ok', 'check', 'Linked today at 2:31 AM.'));
    b.append(el('p', '', q !== 'Q3' ? 'Songs from YouTube download as this account.'
      : key === 'a' ? 'Used only when YouTube refuses a guest. The rest downloads without an account.' : 'Used for every song from YouTube.'));
    b.append(row(press('Unlink', 'btn-ghost-danger')));
  } else if (state === 'broken') {
    b.append(el('p', 'fx-bad', WORDS.off), row(press('Link again'), press('Unlink', 'btn-ghost-danger')));
  } else if (key === 'a') {
    b.append(el('p', '', WORDS.why));
    if (state === 'wait') b.append(steps(), line('fx-wait', 'clock', WORDS.wait), row(press('Cancel', 'btn-ghost')));
    else b.append(note(WORDS.spare), row(press('Link YouTube'), press('Use a cookies.txt', 'btn-ghost')));
  } else {
    b.append(el('p', '', 'For when YouTube refuses songs, or a video has an age limit.'), row(press('Link YouTube…')));
    if (state === 'wait' || state === 'ask') {
      const d = el('dialog', 'yt');
      d.appendChild(el('h2', '', state === 'ask' ? 'Link a YouTube account' : 'Sign in to YouTube'));
      if (state === 'ask') d.append(el('p', '', WORDS.why), note(WORDS.spare));
      else d.append(steps(), line('fx-wait', 'clock', WORDS.wait));
      const does = el('div', 'dialog-actions');
      does.append(press('Cancel', 'btn-ghost'));
      if (state === 'ask') does.append(press('Use a cookies.txt', 'btn-ghost'), press('Open the window', 'btn-primary'));
      d.appendChild(does);
      document.body.appendChild(d);
      d.showModal();
      document.activeElement.blur();
    }
  }
}
const REFUSED = 'YouTube refuses this connection for now: it asks to confirm that you’re not a bot';
function run(over) {
  mmpDemoLive();
  const link = 'https://open.spotify.com/playlist/37i9demoSundayCof02';
  const words = liveState.providers.spotify.links[link].tracks.map(t => t.title);
  handleLiveEvent({ type: 'link.metadata', provider: 'spotify', link, tracks: Array.from({ length: 18 }, (_, i) => ({ num: i + 1, id: 'demo' + i,
    title: words[i % words.length], artists: ['Mara Ellis'], status: i > 1 && i < 7 ? 'failed' : 'downloaded', error: i > 1 && i < 7 ? REFUSED : '' })) });
  handleLiveEvent({ type: 'link.complete', provider: 'spotify', link, name: 'Sunday Morning Coffee', code: 2 });
  if (!over) return;
  const now = Date.now() / 1000;
  handleLiveEvent({ type: 'job.partial', status: 'partial', title: '', summary: '', started_at: now - 1260, finished_at: now - 20,
    counts: { total: 352, new: 171, done: 344, failed: 5, unavailable: 3 } });
}
function live(key, state) {
  const link = 'https://open.spotify.com/playlist/37i9demoSundayCof02';
  if (!liveState.providers.spotify.links[link].expanded) toggleTracks('spotify', link);
  if (key === 'a') {
    const n = note('YouTube refuses this connection for now. A linked account often helps.');
    n.classList.add('fx-live');
    n.appendChild(press('Link YouTube', 'btn-sm'));
    $('run-advice').before(n);
  } else if (key === 'b' && state === 'end') {
    $('run-end-text').after(el('p', 'fx-end', 'YouTube refused 5 of them. A linked account often helps.'));
    $('run-end-actions').prepend(press('Link YouTube'));
  }
}
function mock(q, key, state) {
  if (key === 'today') { if (q === 'Q2') live(key, state); return; }
  if (q === 'Q2') live(key, state); else system(q, key, state);
}
