// The playlist page's "Send to iPhone" (#384): what would change there, the yes, and how far it is.
// The server does it in the background, so a reload or another tab finds it as it is.
'use strict';
{
const button = document.getElementById('to-iphone'), panel = document.getElementById('iphone');
const title = document.getElementById('iphone-title'), body = document.getElementById('iphone-body');
const folder = document.getElementById('songs').dataset.folder;
let drawn = '', timer = 0;

const el = (tag, props = {}, ...inside) => {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...inside);
  return node;
};
const songs = n => n === 1 ? '1 song' : `${n.toLocaleString()} songs`;
const MB = 1048576;       // as in the rest of the page
const size = b => b >= 1024 * MB ? `${(b / 1024 / MB).toFixed(1)} GB` : `${Math.max(1, Math.round(b / MB))} MB`;
// Three by name, and how many more: a sentence has to stay one
const names = list => list.length > 4 ? `${list.slice(0, 3).join(', ')} and ${list.length - 3} more` : list.join(', ');
const label = text => { button.querySelector('span').textContent = text; };

async function ask(path, body, method = 'POST') {
  const r = await fetch('/api/iphone' + path, { method, headers: { 'Content-Type': 'application/json' }, body: body && JSON.stringify(body) });
  const answer = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof answer.detail === 'string' ? answer.detail : 'That didn’t work. Reload the page and try again.');
  return answer;
}
async function go(path, body, method) {
  try { draw(await ask(path, body, method)); }
  catch (e) { draw({ state: 'failed', folder, error: e instanceof TypeError ? 'Can’t reach the server. Check that the app is still running.' : e.message }); }
}
function later() {
  clearTimeout(timer);
  timer = setTimeout(async () => {
    try { draw(await ask('', undefined, 'GET')); } catch (_) { later(); }      // the server is gone for a moment
  }, 1000);
}
const look = () => go('/look', { folder });
const close = async () => { await go('', undefined, 'DELETE'); button.focus(); };
const actions = (...buttons) => el('div', { className: 'actions' }, ...buttons);
const act = (text, onclick, main) => el('button', { type: 'button', className: main ? 'btn btn-primary' : 'btn', onclick }, text);

// What the person says yes to, in sentences
function changes(s) {
  const said = [];
  if (s.add.length) said.push(`${songs(s.add.length)} ${s.change === 'new' ? 'to send' : 'to add'}` + (s.replace.length ? '.' : `, ${size(s.size)}.`));
  if (s.replace.length) said.push(`${songs(s.replace.length)} with a new file: ${names(s.replace)}. The old one goes, and its play count with it.` + (s.add.length ? ` Together ${size(s.size)}.` : ` ${size(s.size)}.`));
  const there = s.songs - s.add.length - s.replace.length - s.too_big.length;
  if (s.change === 'new' && there > 0) said.push(`${songs(there)} ${there === 1 ? 'is' : 'are'} on it already and ${there === 1 ? 'isn’t' : 'aren’t'} sent again.`);
  if (s.retag.length) said.push(`Another title or artist for ${names(s.retag)}.`);
  if (s.out.length) said.push(`Out of the playlist, because ${s.out.length === 1 ? 'it' : 'they'} left it here: ${names(s.out)}.`);
  if (s.kept) said.push(`${songs(s.kept)} you added on the iPhone ${s.kept === 1 ? 'stays' : 'stay'}, after these.`);
  if (s.too_big.length) said.push(`Too big for this, over 64 MB: ${names(s.too_big)}.`);
  if (s.cover) said.push('The playlist gets the cover it has here.');
  if (!said.length) said.push('The playlist gets the name and the order it has here.');
  if (s.size && s.free !== null) said.push(`${size(s.free)} is free on the iPhone.`);
  return el('ul', { role: 'list' }, ...said.map(text => el('li', {}, text)));
}
const ways = {
  looking: () => ['Looking at your iPhone…', el('p', { className: 'now' }), el('p', {}, 'Keep it plugged into the computer Multi-MP3 runs on, and unlocked.')],
  ready(s) {
    if (s.change === 'same') return [`“${s.name}” is up to date on ${s.phone}`,
      el('p', {}, s.too_big.length ? `Left out, over 64 MB: ${names(s.too_big)}.` : 'All its songs are there, in this order.'), actions(act('Close', close))];
    const list = changes(s), parts = [list];
    if (!s.fits) {
      parts.push(el('p', { className: 'bad' }, 'There isn’t enough room on the iPhone for these songs. Make some and look again.'),
        actions(act('Look again', look, true), act('Cancel', close)));
      return [`“${s.name}” doesn’t fit on ${s.phone}`, ...parts];
    }
    const word = s.change === 'new' ? 'Send' : 'Update', yes = act(word, () => go('/send', { look: s.look, delete: Boolean(tick?.checked) }), true);
    let tick = null;
    if (s.leaving.length) {
      tick = el('input', { type: 'checkbox', onchange: () => { yes.textContent = tick.checked ? `${word} and delete ${songs(s.leaving.length)}` : word; } });
      parts.push(el('label', {}, tick, el('span', {}, `Also delete from the iPhone: ${s.leaving.join(', ')}`)));
    }
    if (s.beside) parts.push(el('p', {}, `Does ${s.beside} sync music onto this iPhone too? Its next sync can delete the songs you send from here. `,
      el('a', { href: '/iphone#g-direct' }, 'What to do first'), '.'));
    parts.push(actions(yes, act('Cancel', close)));
    return [s.change === 'new' ? `Send “${s.name}” to ${s.phone}?` : `Update “${s.name}” on ${s.phone}?`, ...parts];
  },
  sending: () => ['Sending to your iPhone', el('p', { className: 'now' }),
    el('div', { className: 'progress' }, el('div', { className: 'bar', role: 'progressbar', ariaLabel: 'Sent', ariaValueMin: '0', ariaValueMax: '100' }, el('div', { className: 'fill' }))),
    actions(act('Stop', e => { e.target.disabled = true; go('/stop'); }))],
  done(s) {
    if (!s.songs) return ['Nothing went over', el('p', { className: 'bad' }, `The iPhone didn’t take ${names(s.refused)}.`), actions(act('Look again', look, true), act('Close', close))];
    label(s.stopped || s.refused.length ? 'Update on iPhone' : 'On your iPhone');
    const said = [s.stopped ? `${s.sent} of ${songs(s.total)} went over. Press Update on iPhone for the rest.` : s.sent ? `${songs(s.sent)} went over.` : 'No song had to be sent.'];
    if (s.deleted) said.push(`${songs(s.deleted)} deleted from it.`);
    if (s.refused.length) said.push(`Didn’t make it: ${names(s.refused)}.`);
    if (s.same_artist.length) said.push(`The artist stays as it was there for ${names(s.same_artist)}: the iPhone would change it for the artist’s other songs too.`);
    if (!s.stopped) said.push('You can unplug it. On System you can have it updated whenever it is plugged in.');
    return [s.stopped ? 'Stopped' : `“${s.name}” is on your iPhone${s.refused.length ? `, without ${songs(s.refused.length)}` : ''}`, el('p', {}, said.join(' ')), actions(act('Close', close))];
  },
  failed: s => ['That didn’t work', el('p', { className: 'bad' }, s.error), actions(act('Try again', look, true), act('Close', close))],
};
function draw(s) {
  clearTimeout(timer);
  const mine = s.folder === folder && ways[s.state];
  panel.hidden = !mine;
  button.setAttribute('aria-expanded', String(Boolean(mine)));
  button.disabled = Boolean(mine) && ['looking', 'sending'].includes(s.state);
  if (!mine) { drawn = ''; return; }
  const now = s.state + (s.look || '') + (s.error || '');
  if (now !== drawn) {            // not at each second: a pressed button would lose the keyboard
    const had = panel.contains(document.activeElement);
    const [heading, ...parts] = ways[s.state](s);
    title.textContent = heading;
    body.replaceChildren(...parts);
    drawn = now;
    if (had) (body.querySelector('button') || button).focus();
  }
  const reading = 'reading' in s && `Reading the music on your iPhone first, ${s.reading}%. This takes a few minutes, only this once…`;
  if (s.state === 'looking') { body.querySelector('.now').textContent = reading || ''; body.querySelector('.now').hidden = !reading; }
  if (s.state === 'sending') {
    body.querySelector('.now').textContent = s.stopping ? 'Stopping after the songs in hand…' : s.finishing ? 'Putting the playlist in order…'
      : reading ? reading
      : s.total ? `${Math.min(s.done + 1, s.total)} of ${s.total}${s.title ? ' · ' + s.title : ''}` : 'Changing the playlist…';
    const bar = body.querySelector('.bar');
    bar.setAttribute('aria-valuenow', s.percent);
    bar.firstChild.style.width = s.percent + '%';
  }
  if (['looking', 'sending'].includes(s.state)) later();
}
button.addEventListener('click', look);
ask('', undefined, 'GET').then(draw).catch(() => {});
}
