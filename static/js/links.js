// The Links tab: the list, groups, adding and checking a link, the run bar and its preview.
'use strict';

// ── Links ───────────────────────────────────────────────────────────────

let linkEntries = [];
let lastParsed = { total: 0 };

// Which links.txt the list and the text box were made from. A save names it, and
// the server refuses one made from an older file.
let linksVersion = '';
let rawVersion = '';
function applyLinksData(d) {
  linkEntries = d.entries || [];
  linksVersion = d.version;
  if (!rawDirty) { $('links-input').value = d.text || ''; rawVersion = d.version; }
  lastParsed = d.parsed || lastParsed;
  renderParsePreview();
  renderChips();
  renderStartButton();
}

async function loadLinks() {
  try {
    const [d] = await Promise.all([api('/api/links'), loadGroups()]);
    applyLinksData(d);
  } catch (e) { toast(e.message, 'bad'); }
  renderLinks();
}

// ── Groups of playlists (#292) ──────────────────────────────────────────

let groups = [];
// The group Links shows, and the button there downloads. Not kept over a reload: a
// forgotten one would leave playlists out of a run.
let linkGroup = '';
async function loadGroups() {
  [{ groups }, { combined }] = await Promise.all([api('/api/groups'), api('/api/combined')]);
  if (!groups.some(g => g.name === linkGroup)) linkGroup = '';       // deleted on another page
}
function groupOf(name) { return (groups.find(g => g.name === name) || { playlists: [] }).playlists; }
function isIn(playlists, it) { return playlists.some(p => p.provider === it.provider && p.key === it.key); }
function inLinks(e) { return !linkGroup || isIn(groupOf(linkGroup), e); }
function groupChoices() { return groups.map(g => ['group:' + g.name, 'Group: ' + g.name]); }
function fillSelect(select, choices, value) {
  const same = select.options.length === choices.length && choices.every((c, i) => select.options[i].value === c[0]);
  if (!same) {
    select.replaceChildren(...choices.map(([v, label]) => { const o = mk('option', '', label); o.value = v; return o; }));
  }
  select.value = value;
}
function showGroup(name) {
  linkGroup = name;
  renderLinks();
  renderChips();
  renderStartButton();
}
$('link-show').addEventListener('change', e => {
  showGroup(e.target.value.replace(/^group:/, ''));
  const n = linkEntries.filter(isShown).length;
  announce(n ? `${plural(n, 'playlist')} shown` : 'No playlists to show');
});
function renderLinkView() {
  fillSelect($('link-show'), [['', 'All playlists'], ...groupChoices()], linkGroup && 'group:' + linkGroup);
  $('link-show').hidden = $('link-show').labels[0].hidden = !groups.length;
  $('link-view').hidden = !groups.length && linkEntries.length < 2;
  $('link-none').hidden = !linkGroup || linkEntries.some(inLinks);
}

// Every playlist there is to put in one: those in Links, in that order, and then those only in the Library.
async function everyPlaylist() {
  const kept = (await api('/api/library')).items.filter(i => i.key).flatMap(partsOf);
  const all = new Map();
  for (const e of linkEntries) {
    if (e.key) all.set(idOf(e), { provider: e.provider, key: e.key, name: nameOf(e), songs: (e.record && e.record.total) || 0 });
  }
  for (const i of kept) if (!all.has(idOf(i))) all.set(idOf(i), { provider: i.provider, key: i.key, name: i.name || 'A playlist without a name yet', songs: i.total });
  return [...all.values()];
}
let groupable = [];
$('btn-groups').addEventListener('click', async () => {
  try { groupable = await everyPlaylist(); } catch (e) { toast(e.message, 'bad'); return; }
  groupable.sort((a, b) => a.name.localeCompare(b.name));
  setText($('groups-title'), 'Groups of playlists');
  editGroup(linkGroup || (groups[0] || {}).name || '');
  $('groups').showModal();
});
function editGroup(name) {
  fillSelect($('group-pick'), [...groups.map(g => ['group:' + g.name, g.name]), ['', 'New group']], name && 'group:' + name);
  $('group-pick').hidden = $('group-pick').labels[0].hidden = !groups.length;
  $('group-name').value = name;
  $('group-delete').hidden = !name;
  sayGroup('');
  const mine = groupOf(name);
  $('group-playlists').replaceChildren(...groupable.map(p => {
    const row = mk('label'), box = mk('input');
    box.type = 'checkbox';
    box.checked = isIn(mine, p);
    row.append(box, brandMark(p.provider, 16), mk('span', '', p.name));
    return row;
  }));
}
function sayGroup(why) {
  $('group-error').replaceChildren(...(why ? [icon('alert'), mk('span', '', why)] : []));
  setAttr($('group-name'), 'aria-invalid', String(!!why));
}
$('group-pick').addEventListener('change', e => editGroup(e.target.value.replace(/^group:/, '')));
$('group-close').addEventListener('click', () => $('groups').close());
$('groups-form').addEventListener('submit', async ev => {
  ev.preventDefault();
  const was = $('group-pick').value.replace(/^group:/, '') || null;
  const name = $('group-name').value.trim().replace(/\s+/g, ' ');
  const boxes = [...$('group-playlists').querySelectorAll('input')];
  const playlists = groupable.filter((_, i) => boxes[i].checked).map(p => ({ provider: p.provider, key: p.key }));
  try {
    groups = (await api('/api/groups', { method: 'PUT', body: { name, was, playlists } })).groups;
  } catch (e) { sayGroup(e.message); $('group-name').focus(); return; }
  if (was && libView.show === 'group:' + was) setView('show', 'group:' + name);
  $('groups').close();
  showGroup(was && linkGroup === was ? name : linkGroup);
  toast(`Saved “${name}” with ${plural(playlists.length, 'playlist')}.`);
});
$('group-delete').addEventListener('click', async () => {
  const name = $('group-pick').value.replace(/^group:/, '');
  if (!await confirmDialog({ title: `Delete the group “${name}”?`, body: 'Only the group goes. Its playlists and their songs stay as they are.', ok: 'Delete group' })) return;
  try {
    groups = (await api('/api/groups?name=' + encodeURIComponent(name), { method: 'DELETE' })).groups;
  } catch (e) { sayGroup(e.message); return; }
  $('groups').close();
  showGroup(linkGroup === name ? '' : linkGroup);
  toast(`Deleted the group “${name}”.`);
});

// ── Several playlists as one (#387) ─────────────────────────────────────
// They share a folder and a numbering, and are one row here and in the Library. links.txt
// keeps a line for each.

let combined = [];
let openCombined = '';          // the one whose row shows its playlists
function idOf(it) { return it.provider + '/' + it.key; }
function partsOf(it) { return it.parts || [it]; }
function combinedWith(it) { return combined.find(c => isIn(c.parts, it)); }
// The row is where the first of its links is. The others keep theirs, hidden: a row's place is its entry's.
function isShown(e) {
  if (!inLinks(e)) return false;
  const c = combinedWith(e);
  return !c || linkEntries.find(x => inLinks(x) && isIn(c.parts, x)) === e;
}
function titleOfRow(e) { return (combinedWith(e) || { name: nameOf(e) }).name; }
function servicesOf(c) { return [...new Set(c.parts.map(p => p.provider))]; }

// What to combine: ticked in the order it gets.
let combining = { was: null, playlists: [], picked: [], asked: 0 };
async function openCombine(c) {
  let all = [];
  try { all = await everyPlaylist(); } catch (e) { toast(e.message, 'bad'); return; }
  const picked = c ? c.parts.map(idOf) : [];
  const at = p => { const i = picked.indexOf(idOf(p)); return i < 0 ? picked.length : i; };
  combining = { was: c ? c.name : null, playlists: all.sort((a, b) => at(a) - at(b)), picked, asked: 0 };
  setText($('combine-title'), c ? `Change “${c.name}”` : 'Combine playlists');
  $('combine-name').value = c ? c.name : '';
  sayCombine('');
  $('combine-playlists').replaceChildren(...all.map(p => {
    const row = mk('label'), box = mk('input'), other = combinedWith(p);
    box.type = 'checkbox';
    box.checked = picked.includes(idOf(p));
    box.disabled = !!other && other.name !== combining.was;
    box.addEventListener('change', () => {
      combining.picked = combining.picked.filter(id => id !== idOf(p));
      if (box.checked) combining.picked.push(idOf(p));
      drawCombine();
    });
    row.classList.toggle('off', box.disabled);
    row.append(box, mk('span', 'combine-nr'), brandMark(p.provider, 16), mk('span', 'combine-name', p.name),
      mk('span', 'muted', box.disabled ? `In “${other.name}”` : p.songs ? plural(p.songs, 'song') : 'Nothing yet'));
    return row;
  }));
  drawCombine();
  $('combine').showModal();
}
async function drawCombine() {
  const { was, playlists, picked } = combining, mine = ++combining.asked, n = picked.length;
  [...$('combine-playlists').children].forEach((row, i) => {
    const at = picked.indexOf(idOf(playlists[i]));
    setText(row.querySelector('.combine-nr'), at < 0 ? '' : String(at + 1));
  });
  setText($('combine-save'), was ? 'Save' : n > 1 ? `Combine ${n} playlists` : 'Combine');
  let said = '';
  if (n > 1) {
    try {
      const { songs, twice } = await api('/api/combined/look', { method: 'POST', body: { playlists: pickedToCombine() } });
      said = songs ? plural(songs, 'song') + '.' : '';
      if (twice) said += twice === 1 ? ' One is in two of them and is kept once.' : ` ${twice} are in more than one of them and are kept once.`;
    } catch (_) { /* saving says what is wrong */ }
  }
  if (mine === combining.asked) setText($('combine-sum'), said);
}
function pickedToCombine() {
  return combining.picked.map(id => combining.playlists.find(p => idOf(p) === id)).map(p => ({ provider: p.provider, key: p.key }));
}
function sayCombine(why) {
  $('combine-error').replaceChildren(...(why ? [icon('alert'), mk('span', '', why)] : []));
}
$('btn-combine').addEventListener('click', () => openCombine(null));
$('combine-close').addEventListener('click', () => $('combine').close());
$('combine-form').addEventListener('submit', async ev => {
  ev.preventDefault();
  const button = $('combine-save'), { was } = combining, text = button.textContent;
  const name = $('combine-name').value.trim().replace(/\s+/g, ' ');
  sayCombine('');
  button.disabled = true;
  setText(button, was ? 'Saving…' : 'Combining…');
  try {
    combined = (await api('/api/combined', { method: 'PUT', body: { name, was, playlists: pickedToCombine() } })).combined;
  } catch (e) {
    sayCombine(e.message);
    if (!name) $('combine-name').focus();
    return;
  } finally { button.disabled = false; setText(button, text); }
  $('combine').close();
  if (openCombined === was) openCombined = was && name;
  const c = combined.find(x => x.name === name);
  showCombined();
  toast(was ? `Saved “${name}”.` : `“${name}” is one playlist now${c && c.total ? `, with ${plural(c.total, 'song')}` : ''}.`);
});
async function takeApart(c) {
  const n = c.parts.length;
  if (!await confirmDialog({
    title: `Take “${c.name}” apart?`,
    body: `Its ${n} playlists get their own folders and numbers back, and the folder “${c.folder}” goes. No song is deleted, and nothing is downloaded again.`,
    ok: 'Take apart',
  })) return;
  try { combined = (await api('/api/combined?name=' + encodeURIComponent(c.name), { method: 'DELETE' })).combined; }
  catch (e) { toast(e.message, 'bad'); return; }
  showCombined();
  toast(`“${c.name}” is taken apart. Its ${n} playlists have their own folders again.`);
}
function showCombined() {
  libraryStale = true;
  renderLinks();
  renderStartButton();
}

function combinedRow(c, i) {
  const its = linkEntries.filter(e => isIn(c.parts, e)), on = its.some(e => e.enabled);
  const row = mk('div', 'link-row combined' + (on ? '' : ' off'));
  row.setAttribute('role', 'listitem');
  if (linkEntries.filter(isShown).length > 1) row.appendChild(moveHandle(i, row));
  else row.classList.add('alone');
  row.appendChild(linkSwitch('enabled-' + i, c.name, on, now => {
    for (const e of linkEntries) if (isIn(c.parts, e)) e.enabled = now;
    row.classList.toggle('off', !now);
  }));
  row.appendChild(linkCover({ provider: c.parts[0].provider, record: c }));
  const main = mk('div', 'link-main'), where = mk('div', 'link-where');
  where.append(...servicesOf(c).map(p => brandMark(p, 14)), mk('span', 'link-url', `${plural(c.parts.length, 'playlist')} in one folder`));
  main.append(mk('span', 'link-name', c.name), where);
  const [cls, text] = syncBadge({ ...c, gone: !!c.gone_at });
  const run = mk('button', 'btn btn-sm link-run');
  run.type = 'button';
  run.setAttribute('aria-label', `Run only “${c.name}”`);
  run.append(icon('down'), 'Run');
  run.addEventListener('click', () => launchOnce(run, () => launchJob(its.map(e => e.url).join('\n'), [...new Set(its.map(e => e.provider))])));
  const open = mk('button', 'icon-btn link-open'), inside = mk('div', 'link-inside');
  open.type = 'button';
  open.appendChild(icon('chevron'));
  open.setAttribute('aria-label', `Playlists in “${c.name}”`);
  open.setAttribute('aria-controls', inside.id = 'combined-' + i);
  const show = now => { open.setAttribute('aria-expanded', String(now)); inside.hidden = !now; };
  show(openCombined === c.name);
  open.addEventListener('click', () => { openCombined = inside.hidden ? c.name : ''; show(inside.hidden); });
  const list = mk('ol', 'link-parts'), acts = mk('div', 'actions');
  list.setAttribute('role', 'list');
  for (const [n, p] of c.parts.entries()) {
    const mine = its.find(e => isIn([p], e)), part = mk('li');
    const note = [p.gone_at ? 'Gone at the source' : p.total ? plural(p.total, 'song') : 'Nothing yet', !mine ? 'not in Links' : mine.enabled ? '' : on ? 'switched off' : ''];
    part.append(mk('span', 'combine-nr', String(n + 1)), brandMark(p.provider, 16), mk('span', 'combine-name', mine ? nameOf(mine) : p.name), mk('span', 'muted', note.filter(Boolean).join(', ')));
    list.appendChild(part);
  }
  for (const [label, what, cls2] of [['Change', () => openCombine(c), ''], ['Take apart', () => takeApart(c), ' btn-ghost']]) {
    const b = mk('button', 'btn btn-sm' + cls2, label);
    b.type = 'button';
    b.setAttribute('aria-label', `${label}: ${c.name}`);
    b.addEventListener('click', what);
    acts.appendChild(b);
  }
  inside.append(list, acts);
  row.append(main, mk('span', 'sync ' + cls, text), run, open, inside);
  if (movable === linkEntries[i].url && !row.classList.contains('alone')) row.appendChild(moveButtons(i));
  return row;
}

// A save's answer, or an undo's: the file as it is now.
function showSaved(d) {
  const typed = rawDirty ? $('links-input').value : null;
  if (typed !== null) setRawDirty(false);
  applyLinksData(d);
  if (typed === null) return;
  // The list and the box are one file: saving the older text later (Download
  // does it by itself) would undo this change without a word.
  replacedText = typed;
  renderRawState();
  toast('The text box shows links.txt again, with this change. Your unsaved text is kept: “Put my text back” is under the box.');
}

let saveSeq = 0;
let rerenderOnSave = false;
let saving = Promise.resolve();
function saveEntries({ rerender } = {}) {
  // The chips and the start button follow a switch or a removal at once,
  // not a server round trip later.
  renderChips();
  renderStartButton();
  const seq = ++saveSeq;
  rerenderOnSave = rerenderOnSave || !!rerender;
  // One at a time: each save is checked against the file the last one left.
  saving = saving.then(async () => {
    if (seq !== saveSeq) return;     // a later click sends this edit too
    const sent = linkEntries.slice();
    try {
      const d = await api('/api/links', { method: 'PUT', body: { version: linksVersion,
        entries: sent.map(e => ({ line: e.line, url: e.url, label: e.label, enabled: e.enabled, markdown: e.markdown, moved: !!e.moved })),
      } });
      for (const r of d.removed || []) removedLines.set(r.url, r);
      if (seq !== saveSeq) {
        // Clicked again meanwhile: showing this answer would undo that click.
        // Only the file's new line numbers count, for the save that follows.
        linksVersion = d.version;
        let i = 0;
        for (const e of sent) if (d.entries[i] && e.url.includes(d.entries[i].url)) e.line = d.entries[i++].line;
        for (const e of sent) if (e.moved <= seq) e.moved = 0;       // it is there now
        return;
      }
      showSaved(d);
      // Each row goes by its place in the list, so the two may never differ
      if (rerenderOnSave || sent.some((e, n) => !d.entries[n] || !e.url.includes(d.entries[n].url))) { rerenderOnSave = false; renderLinks(); }
      return true;
    } catch (e) {
      if (e.status !== 409) { toast('Couldn’t save links: ' + e.message, 'bad'); return; }
      applyLinksData(e.data);
      renderLinks();
      toast('links.txt was changed somewhere else, so nothing was saved. The list now shows that file: make your change again.', 'bad');
    }
  });
  return saving;
}

// Undo for a removed playlist (#299). The server gave the line as it was in the file, and puts
// it back there: this page only knows the parts it shows.
const removedLines = new Map();
function undoRemove(url, name) {
  saving = saving.then(async () => {
    const was = removedLines.get(url), seq = saveSeq;
    if (!was) { toast(`“${name}” is still in links.txt: removing it wasn’t saved.`, 'bad'); return; }
    try {
      const d = await api('/api/links/restore', { method: 'POST', body: { raw: was.raw, line: was.line, before: was.before, after: was.after, others: was.others } });
      removedLines.delete(url);
      if (seq !== saveSeq) return;      // clicked meanwhile: that save finds the file changed, and says so
      showSaved(d);
      const at = linkEntries.findIndex(e => e.url === url);
      showGroup(at >= 0 && !inLinks(linkEntries[at]) ? '' : linkGroup);
      $('link-list').children[at]?.querySelector('.icon-btn').focus();
      toast(`“${name}” is back in the list.`);
    } catch (e) { toast('Couldn’t put it back: ' + e.message, 'bad'); }
  });
}
// The message is a long way from the list with Tab. In a field these keys undo typing.
document.addEventListener('keydown', e => {
  if (e.key !== 'z' || !(e.ctrlKey || e.metaKey) || e.shiftKey || e.altKey) return;
  if (e.target.matches('textarea, input:not([type=checkbox], [type=radio])')) return;
  const undo = [...$('toasts').querySelectorAll('button')].pop();
  if (undo) { e.preventDefault(); undo.click(); }
});

// A link pasted on any tab, outside a field, goes to Links and is looked at (#300). To add
// it is still a press. What stands in the field already stays, above it.
function holdsLink(text) {
  return /https?:\/\/(?:[\w-]+\.)*(?:spotify\.com|music\.apple\.com|soundcloud\.com|youtube\.com|youtu\.be)\/\S/i.test(text);
}
document.addEventListener('paste', e => {
  const text = ((e.clipboardData && e.clipboardData.getData('text/plain')) || '').trim();
  if (e.target.closest?.('textarea, select, input:not([type=checkbox], [type=radio])') || $('confirm').open || !holdsLink(text)) return;
  e.preventDefault();
  selectTab('links');
  const typed = $('add-url').value.trim();
  setAddField(!typed || typed === text ? text : typed + '\n' + text, '');
  $('add-link').requestSubmit();
});

// ── The first run (#32) ─────────────────────────────────────────────────
// The same three steps twice: in Links while it is empty, and once in the Library
// when the first songs are there. Only for who began here with nothing: the flag is
// set by the empty list, so nobody's existing library gets the card.

function buildSteps(at) {
  const list = mk('ol', 'steps');
  const step = (n, name, title, text) => {
    const li = mk('li', n < at ? 'done' : n === at ? 'now' : '');
    if (n === at) li.setAttribute('aria-current', 'step');
    const head = mk('h2');
    head.append(icon(n < at ? 'check' : name), mk('span', '', title));
    if (n < at) head.appendChild(mk('span', 'sr-only', ' (done)'));
    li.append(head, text);
    list.appendChild(li);
    return li;
  };
  const logos = mk('div', 'steps-logos');
  for (const p of PROVIDER_ORDER) {
    const logo = brandMark(p, 20);
    logo.setAttribute('role', 'img');
    logo.setAttribute('aria-label', PROVIDER_BRANDS[p].label);
    logo.removeAttribute('aria-hidden');
    logos.appendChild(logo);
  }
  step(1, 'plus', 'Paste a playlist', mk('p', '', 'The share link of a playlist or an album. A private playlist has to be shared first.')).appendChild(logos);
  const where = mk('p', '', 'Each playlist becomes a folder of numbered, tagged songs in ');
  where.append(mk('strong', '', (lastStatus && lastStatus.songs_folder) || 'your songs folder'), '. Later runs only fetch what’s new.');
  step(2, 'down', 'Download it', where);
  const phone = mk('p', '', 'On Windows with CopyTrans, on a Mac with the Music app. ');
  const steps = mk('a', '', 'Step by step');
  steps.href = '/iphone';
  phone.append(steps, '.');
  step(3, 'phone', 'Put it on your iPhone', phone);
  return list;
}

function firstRun(set) {
  try {
    if (set) localStorage.setItem('mm3-first-run', set);
    return localStorage.getItem('mm3-first-run');
  } catch (_) { return null; }         // private mode: no card, rather than one that keeps coming back
}

function renderNoLinks() {
  const none = !!linksVersion && !linkEntries.length;
  const root = $('links-empty');
  if (none && !root.firstChild) root.appendChild(buildSteps(1));
  if (none && !firstRun()) firstRun('started');
  root.hidden = !none;
  $('run-bar').hidden = none;           // nothing to download, and step 2 says where songs go
  $('songs-in').hidden = none || !(lastStatus && lastStatus.songs_folder);
}

function renderFirstSteps() {
  const root = $('first-steps');
  root.hidden = !(firstRun() === 'started' && libItems.some(i => i.done));
  if (root.hidden || root.firstChild) return;
  const ok = mk('button', 'btn btn-sm', 'Got it');
  ok.type = 'button';
  ok.addEventListener('click', () => { firstRun('seen'); root.hidden = true; $('library-heading').focus(); });
  root.append(buildSteps(3), ok);
}

function syncBadge(rec) {
  if (!rec || !rec.total) return ['pending', 'New'];
  if (rec.gone) return ['pending', 'Gone · files kept'];
  // How many failed was only in a tooltip, which a phone never shows (#197)
  if (!rec.left) return ['completed', `Up to date · ${rec.done}` + (rec.unavailable ? ` · ${rec.unavailable} unavailable` : '')];
  if (rec.failed === rec.left) return ['partial', `${rec.failed} of ${rec.total} failed`];
  return ['partial', `${rec.left} of ${rec.total} to do` + (rec.failed ? ` · ${rec.failed} failed` : '')];
}

// The rows are drawn again on every removal and after its save. The control in use went with them, and
// the next Tab started at the top of the page (#319): the same one gets the focus in the row that is
// there now, or the last row, or the field when none are left.
function renderLinks() {
  const root = $('link-list');
  const at = root.contains(document.activeElement) ? document.activeElement : null;
  const row = at ? [...root.children].indexOf(at.closest('.link-row')) : -1;
  drawLinks(root);
  if (row < 0) return;
  const rows = [...root.children];
  const now = rows.slice(row).find(r => !r.hidden) || rows.reverse().find(r => !r.hidden);
  const same = now && [...now.querySelectorAll('input, a, button')].find(c => c.tagName === at.tagName && c.className === at.className);
  (same || $('add-url')).focus();
}
// ── Another order (#301): by dragging a row's handle, or its arrow keys, or the buttons it opens ──
let movable = '';           // the playlist whose buttons are open
function moveLink(i, to, control) {
  const name = titleOfRow(linkEntries[i]), at = linkEntries[to];
  if (to !== i && at) {
    const c = combinedWith(linkEntries[i]);
    const going = c ? linkEntries.filter(e => isIn(c.parts, e)) : [linkEntries[i]];        // all its links go along
    linkEntries = linkEntries.filter(e => !going.includes(e));
    let place = linkEntries.indexOf(at);
    // Below a combined row is below its other links too, when they are together
    if (to > i) do place += 1; while (linkEntries[place] && inLinks(linkEntries[place]) && !isShown(linkEntries[place]));
    linkEntries.splice(place, 0, ...going);
    for (const e of going) e.moved = saveSeq + 1;       // by the save that is next
    to = linkEntries.findIndex(e => going.includes(e) && isShown(e));
    drawLinks($('link-list'));
    saveEntries();
  }
  $('link-list').children[to].querySelector(control).focus();
  const shown = linkEntries.filter(isShown);
  announce(`“${name}” is ${shown.indexOf(linkEntries[to]) + 1} of ${shown.length}`);
}
function nameOf(e) { return e.label || (e.record && e.record.name) || shortUrl(e.url); }
// Where a step leads among the rows that are shown: a group hides the others.
function stepFrom(i, step) {
  const shown = linkEntries.map((e, n) => n).filter(n => isShown(linkEntries[n]));
  return shown[Math.max(0, Math.min(shown.length - 1, shown.indexOf(i) + step))];
}
function moveButtons(i) {
  const box = mk('div', 'link-move');
  for (const [cls, text, step] of [['move-up', 'Up', -1], ['move-down', 'Down', 1], ['move-top', 'To the top', -Infinity]]) {
    const b = mk('button', 'btn btn-sm ' + cls, text);
    b.type = 'button';
    b.setAttribute('aria-label', `${text}: ${titleOfRow(linkEntries[i])}`);
    // Not disabled: the one that was just pressed would lose the keyboard's place
    b.setAttribute('aria-disabled', String(stepFrom(i, step) === i));
    b.addEventListener('click', () => moveLink(i, stepFrom(i, step), '.' + cls));
    box.appendChild(b);
  }
  return box;
}
function moveHandle(i, row) {
  const grip = mk('button', 'link-grip');
  grip.type = 'button';
  grip.appendChild(icon('grip'));
  grip.setAttribute('aria-label', `Move “${titleOfRow(linkEntries[i])}”`);
  grip.setAttribute('aria-expanded', String(movable === linkEntries[i].url));
  grip.addEventListener('keydown', ev => {
    const step = { ArrowUp: -1, ArrowDown: 1, Home: -Infinity, End: Infinity }[ev.key];
    if (!step || ev.ctrlKey || ev.metaKey || ev.altKey) return;
    ev.preventDefault();
    moveLink(i, stepFrom(i, step), '.link-grip');
  });
  let dragged = false;
  grip.addEventListener('click', () => {
    if (dragged) { dragged = false; return; }           // the end of a drag is a click as well
    movable = movable === linkEntries[i].url ? '' : linkEntries[i].url;
    drawLinks($('link-list'));
    $('link-list').children[i].querySelector('.link-grip').focus();
  });
  grip.addEventListener('pointerdown', ev => {
    if (ev.button || !ev.isPrimary) return;
    dragged = false;
    const from = ev.clientY + scrollY;
    let y = ev.clientY, to = i, frame = 0;
    const rows = [...$('link-list').children];
    const follow = () => {
      if (!row.isConnected) { end(); return; }          // the list was drawn again under it
      // At an edge of what the two bars leave free, the page goes along
      const bottom = Math.min(innerHeight, $('run-bar').getBoundingClientRect().top) - 48, top = document.querySelector('.topbar').getBoundingClientRect().bottom + 48;
      if (y > bottom) scrollBy(0, Math.min(14, (y - bottom) / 4));
      else if (y < top) scrollBy(0, Math.max(-14, (y - top) / 4));
      row.style.transform = `translateY(${y + scrollY - from}px)`;
      to = i;
      for (const [n, r] of rows.entries()) {
        if (r === row || r.hidden) continue;
        const box = r.getBoundingClientRect(), middle = box.top + box.height / 2;
        if (n < i && y < middle) { to = n; break; }
        if (n > i && y > middle) to = n;
      }
      for (const [n, r] of rows.entries()) {
        r.classList.toggle('drop-above', n === to && to < i);
        r.classList.toggle('drop-below', n === to && to > i);
      }
      frame = requestAnimationFrame(follow);
    };
    const move = e => {
      if (e.pointerId !== ev.pointerId) return;
      y = e.clientY;
      if (dragged || Math.abs(y + scrollY - from) < 5) return;
      dragged = true;
      row.classList.add('dragging');
      follow();
    };
    const end = () => {
      cancelAnimationFrame(frame);
      row.style.transform = '';
      row.classList.remove('dragging');
      for (const r of rows) r.classList.remove('drop-above', 'drop-below');
      for (const [type, fn] of heard) document.removeEventListener(type, fn, true);
    };
    const drop = e => {
      if (e.pointerId !== ev.pointerId) return;
      end();
      if (dragged && to !== i && row.isConnected) moveLink(i, to, '.link-grip');
    };
    const stop = e => { if (e.type !== 'keydown' || e.key === 'Escape') end(); };
    const heard = [['pointermove', move], ['pointerup', drop], ['pointercancel', stop], ['keydown', stop]];
    for (const [type, fn] of heard) document.addEventListener(type, fn, true);
    grip.setPointerCapture(ev.pointerId);
  });
  return grip;
}
// The playlist's cover, and in its place the service's logo while there is none.
function linkCover(e) {
  const box = mk('div', 'cover');
  const cover = e.record && e.record.cover;
  if (!cover) { box.appendChild(brandMark(e.provider, 20)); return box; }
  const img = mk('img', 'cover');
  img.src = cover;
  img.alt = '';
  img.loading = 'lazy';
  img.draggable = false;
  img.addEventListener('error', () => { box.appendChild(brandMark(e.provider, 20)); img.replaceWith(box); });
  return img;
}
function linkSwitch(id, name, on, turn) {
  const sw = mk('label', 'switch'), cb = mk('input');
  cb.type = 'checkbox';
  cb.name = id;
  cb.checked = on;
  cb.setAttribute('aria-label', `Include “${name}” in downloads`);
  cb.addEventListener('change', () => { turn(cb.checked); saveEntries(); });
  sw.append(cb, mk('span'));
  return sw;
}
function drawLinks(root) {
  root.textContent = '';
  renderLinkView();
  renderNoLinks();
  linkEntries.forEach((e, i) => {
    // Every save swaps linkEntries for the server's copy, so the handlers
    // look their entry up when they run. Holding on to `e` meant that after
    // the first save of a visit, switches and labels changed a stale copy:
    // the button's count didn't move and links.txt never heard about it.
    const entry = () => linkEntries[i] || e;
    if (isShown(e) && combinedWith(e)) { root.appendChild(combinedRow(combinedWith(e), i)); return; }
    const row = mk('div', 'link-row' + (e.enabled ? '' : ' off'));
    row.hidden = !isShown(e);           // there all the same: a row's place is its entry's
    row.setAttribute('role', 'listitem');
    const name = nameOf(e);
    if (linkEntries.filter(isShown).length > 1) row.appendChild(moveHandle(i, row));
    else row.classList.add('alone');

    row.appendChild(linkSwitch('enabled-' + i, name, e.enabled, on => {
      entry().enabled = on;
      row.classList.toggle('off', !on);
    }));
    row.appendChild(linkCover(e));

    const main = mk('div', 'link-main');
    const label = mk('input', 'link-label');
    label.type = 'text';
    label.name = 'label-' + i;
    label.value = e.label;
    label.placeholder = (e.record && e.record.name) || 'Add a label';
    label.setAttribute('aria-label', 'Label for ' + shortUrl(e.url));
    label.addEventListener('change', () => { entry().label = label.value.trim(); saveEntries(); });
    label.addEventListener('keydown', ev => { if (ev.key === 'Enter') label.blur(); });
    main.appendChild(label);
    const where = mk('div', 'link-where');
    if (e.record && e.record.cover) where.appendChild(brandMark(e.provider, 14));
    where.appendChild(extLink(e.url, shortUrl(e.url), 'link-url'));
    main.appendChild(where);
    row.appendChild(main);

    const [cls, text] = syncBadge(e.record);
    row.appendChild(mk('span', 'sync ' + cls, text));

    // One playlist, also when it is switched off: the switch is about every run
    const run = mk('button', 'btn btn-sm link-run');
    run.type = 'button';
    run.setAttribute('aria-label', `Run only “${name}”`);
    run.append(icon('down'), 'Run');
    run.addEventListener('click', () => launchOnce(run, () => launchJob(entry().url, [entry().provider])));
    row.appendChild(run);

    const rm = mk('button', 'icon-btn');
    rm.type = 'button';
    rm.setAttribute('aria-label', `Remove “${name}”`);
    rm.appendChild(icon('trash'));
    rm.addEventListener('click', () => {
      const url = entry().url;
      linkEntries.splice(i, 1);
      renderLinks();     // the rows' indexes have to match linkEntries again
      removedLines.delete(url);
      saveEntries({ rerender: true });
      toast(`Removed “${name}”. Its downloaded files are untouched.`, '', { label: 'Undo', name: `Undo: put “${name}” back`, run: () => undoRemove(url, name) });
    });
    row.appendChild(rm);
    if (movable === e.url && !row.classList.contains('alone')) row.appendChild(moveButtons(i));
    root.appendChild(row);
  });
}

// The field: one link, or a list of them with one on each line. What isn't a link
// stays in it, with the reason under it: it used to be wiped (#198).
function setAddField(text, why) {
  const f = $('add-url');
  f.value = text;
  sizeAddField();
  setAttr(f, 'aria-invalid', String(!!why));
  $('add-error').replaceChildren(...(why ? [icon('alert'), mk('span', '', why)] : []));
}
function sizeAddField() {
  const f = $('add-url');
  f.style.height = 'auto';
  f.style.height = Math.min(f.scrollHeight + 2, 160) + 'px';
}
$('add-url').addEventListener('input', () => {
  sizeAddField();
  closeFound();
  if ($('add-error').firstChild) setAddField($('add-url').value, '');
});
$('add-url').addEventListener('keydown', ev => {
  if (ev.key !== 'Enter' || ev.shiftKey || ev.isComposing) return;
  ev.preventDefault();
  $('add-link').requestSubmit();
});

// First a look at what is behind it: a private playlist or a typo was found out
// minutes into a run (#33). Typing on, or Cancel, drops the look.
let checking = 0;
function closeFound() {
  checking += 1;
  $('add-found').hidden = true;
  $('add-found').textContent = '';
  $('btn-check').disabled = false;
  setText($('btn-check').lastChild, 'Check');
}
$('add-link').addEventListener('submit', async ev => {
  ev.preventDefault();
  closeFound();
  const mine = checking;
  $('btn-check').disabled = true;
  setText($('btn-check').lastChild, 'Checking…');
  let read = null;
  try { read = await api('/api/links/check', { method: 'POST', body: { text: $('add-url').value } }); }
  catch (e) { if (mine === checking) toast(e.message, 'bad'); }
  if (mine !== checking) return;
  closeFound();
  if (!read) return;
  const { links, rejected } = read;
  if (!links.length) {
    setAddField($('add-url').value, rejected.length === 1 ? rejected[0].why
      : `These ${rejected.length} lines aren’t Spotify, Apple Music, YouTube or SoundCloud links.`);
    $('add-url').focus();
    return;
  }
  renderFound(links, rejected);
});

function renderFound(links, rejected) {
  // Of a list, what isn't there stays in the field. On its own, you may know better.
  const nothing = c => c.state === 'gone' || c.state === 'unfit';
  const there = links.filter(l => !nothing(l.check));
  const adding = there.length ? there : links;
  const left = [...rejected, ...links.filter(l => !adding.includes(l)).map(l => ({ text: `${l.url} ${l.label}`.trim(), why: l.check.why }))];
  const root = $('add-found');
  const count = c => !c.songs ? '' : c.more ? `${c.songs} songs or more` : plural(c.songs, 'song');
  const alone = links.length + rejected.length === 1;
  root.classList.toggle('one', alone);
  if (alone) {
    const [{ provider, check: c }] = links;
    const art = c.cover ? mk('img', 'cover') : mk('div', 'cover');
    if (c.cover) { art.src = c.cover; art.alt = ''; }
    else art.appendChild(nothing(c) ? icon('alert') : brandMark(provider, 22));
    const text = mk('div');
    text.append(mk('h2', '', c.name), mk('p', 'muted', c.why
      || [PROVIDER_BRANDS[provider].label, count(c), c.by && `by ${c.by}`].filter(Boolean).join(' · ')));
    root.append(art, text);
  } else {
    root.appendChild(mk('h2', '', plural(links.length + rejected.length, 'link')));
    const list = mk('ul');
    const row = (mark, title, note, word, state) => {
      const li = mk('li');
      const text = mk('div');
      if (title) text.append(mk('strong', '', title), ' ');
      text.append(mk('span', 'muted', note));
      li.append(mark, text, mk('span', 'sync ' + state, word));
      list.appendChild(li);
    };
    for (const { provider, url, check: c } of links) {
      if (c.state === 'gone') row(brandMark(provider, 18), '', shortUrl(url), 'Nothing there', 'failed');
      else if (c.state === 'unfit') row(brandMark(provider, 18), shortUrl(url), c.why, 'Not a playlist', 'failed');
      else row(brandMark(provider, 18), c.name, c.why || count(c), c.state === 'found' ? 'Ready' : 'Not checked yet', c.state === 'found' ? 'completed' : '');
    }
    for (const r of rejected) row(icon('alert'), '', r.text, 'Not a link we know', 'failed');
    root.appendChild(list);
  }
  const acts = mk('div', 'actions');
  const no = mk('button', 'btn btn-ghost', 'Cancel');
  const yes = mk('button', 'btn btn-primary', !there.length ? 'Add anyway' : adding.length === 1 ? 'Add playlist' : `Add ${adding.length} playlists`);
  no.type = yes.type = 'button';
  no.addEventListener('click', () => { closeFound(); $('add-url').focus(); });
  yes.addEventListener('click', async () => {
    // Pasted by accident, it is thousands of songs and days of downloading (#305)
    const all = adding.filter(l => l.check.all);
    if (all.length && !await confirmDialog({
      title: all.length === 1 ? 'Add everything on this page?' : `Add everything on these ${all.length} pages?`,
      body: `${all.map(l => (l.check.state === 'found' ? `“${l.check.name}”` : shortUrl(l.url)) + (count(l.check) ? ` (${count(l.check)})` : '')).join(', ')}: that is not one playlist but all there is, and each run also downloads what was added since.`,
      ok: 'Add everything',
    })) { yes.focus(); return; }
    yes.disabled = true;
    await addLinks(adding, left);
    yes.disabled = false;
  });
  acts.append(no, yes);
  root.appendChild(acts);
  root.hidden = false;
  yes.focus();
  announce(alone ? `${links[0].check.name}. ${root.querySelector('p').textContent}` : `${adding.length} of ${plural(links.length + rejected.length, 'link')} can be added`);
}

// Spotify's Liked Songs have no link, so their songs come from a file (#314). It is looked
// at first, like a link, and sent once more when the answer is yes.
$('btn-liked').addEventListener('click', () => $('liked-file').click());
$('liked-file').addEventListener('change', async () => {
  const file = $('liked-file').files[0];
  $('liked-file').value = '';                          // or the same file, chosen again, says nothing
  if (!file) return;
  closeFound();
  const mine = checking;
  const say = why => $('liked-error').replaceChildren(...(why ? [icon('alert'), mk('span', '', why)] : []));
  say('');
  $('btn-liked').disabled = true;
  try {
    const read = await api('/api/liked', { method: 'POST', file });
    if (mine === checking) renderLiked(file, read);
  } catch (e) { say(e.message); }
  $('btn-liked').disabled = false;
  if ($('add-found').hidden) $('btn-liked').focus();
});

function renderLiked(file, read) {
  const root = $('add-found');
  const listed = linkEntries.some(e => e.url === read.url);
  root.classList.add('one');
  const art = mk('div', 'cover');
  art.appendChild(brandMark('spotify', 22));
  const text = mk('div');
  const news = !read.known ? '' : read.new ? `, ${read.new.toLocaleString()} new` : ', none of them new';
  text.append(mk('h2', '', read.name), mk('p', 'muted', `Spotify · ${plural(read.songs, 'song')}${news}`));
  if (read.local) text.append(mk('p', 'muted', `Left out: ${plural(read.local, 'file')} of your own, which Spotify doesn’t have.`));
  if (read.unread) text.append(mk('p', 'muted', `${plural(read.unread, 'line')} of the file couldn’t be read${read.gone ? ', so no song leaves the list' : ''}.`));
  let drop = null;
  if (read.gone && !read.unread) {
    const row = mk('label', 'liked-gone');
    drop = mk('input');
    drop.type = 'checkbox';
    const names = read.gone_names.map(n => `“${n}”`).join(', ') + (read.gone > read.gone_names.length ? ' and more' : '');
    row.append(drop, mk('span', '', `Take out what this file doesn’t have: ${plural(read.gone, 'song')}, ${names}`));
    text.append(row);
  }
  const acts = mk('div', 'actions');
  const no = mk('button', 'btn btn-ghost', 'Cancel');
  const yes = mk('button', 'btn btn-primary', listed ? 'Update list' : 'Add playlist');
  no.type = yes.type = 'button';
  no.addEventListener('click', () => { closeFound(); $('btn-liked').focus(); });
  yes.addEventListener('click', async () => {
    yes.disabled = true;
    const leave = drop !== null && drop.checked;
    try { await api('/api/liked?save=true' + (leave ? '&drop=true' : ''), { method: 'POST', file }); }
    catch (e) { yes.disabled = false; toast(e.message, 'bad'); return; }
    if (!listed) {
      await addLinks([{ url: read.url, label: '', enabled: true, markdown: false, check: { state: 'found', name: read.name } }], []);
      yes.disabled = false;
      return;
    }
    closeFound();
    $('btn-liked').focus();
    const did = [read.new && `${plural(read.new, 'song')} added`, leave && `${read.gone.toLocaleString()} taken out`].filter(Boolean).join(', ');
    toast(did ? `${read.name}: ${did}. The next run does the rest.` : `${read.name} was up to date.`);
  });
  acts.append(no, yes);
  root.append(art, text, acts);
  root.hidden = false;
  yes.focus();
  announce(text.textContent);
}

async function addLinks(urls, rejected) {
  const sorry = n => !rejected.length ? '' : `Added ${plural(n, 'playlist')}. ` + (rejected.length === 1 ? rejected[0].why
    : `The ${rejected.length} lines left weren’t added: there is no playlist behind them that this app can read.`);
  const before = linkEntries.length;
  const fresh = urls.map(e => ({
    // Its own name, so the list doesn't show an address until the first run
    url: e.url, label: e.label || (e.check.state === 'found' && !e.check.name.includes('://') ? e.check.name : ''),
    enabled: e.enabled, markdown: e.markdown,
  }));
  linkEntries.push(...fresh);
  linkGroup = '';           // it isn't in the group that is shown, so it wouldn't be seen
  saveEntries({ rerender: true });
  // A switch clicked meanwhile makes that save the one that counts
  let last, saved;
  do { last = saving; saved = await last; } while (last !== saving);
  if (!saved) {                                        // it said why, and what was typed stays
    linkEntries = linkEntries.filter(e => !fresh.includes(e));
    renderChips();
    renderStartButton();
    return;
  }
  const added = linkEntries.length - before;           // at the end of the list, like in the file
  if (added <= 0) return;
  closeFound();
  setAddField(rejected.map(r => r.text).join('\n'), sorry(added));
  if (rejected.length) { $('add-url').focus(); return; }
  // It lands under the run bar, out of sight: go there, ready to name it (#199).
  const first = linkEntries[before];
  const name = $('link-list').children[before].querySelector('.link-label');
  name.scrollIntoView({ block: 'center' });
  name.focus({ preventScroll: true });
  announce(added === 1 ? `Added “${first.label || shortUrl(first.url)}”` : `Added ${plural(added, 'playlist')}`);
}

// Raw text editing — the same file, for bulk changes.
let rawDirty = false;
let replacedText = null;    // typed, and then replaced in the box because the list changed the file
let parseTimer = null;
let parseSeq = 0;
function setRawDirty(dirty) { rawDirty = dirty; renderRawState(); }
function renderRawState() {
  setText($('raw-state'), rawDirty ? 'Unsaved changes' : replacedText !== null ? 'Shows the file again, with your change in the list.' : '');
  $('raw-undo').hidden = rawDirty || replacedText === null;
}
$('raw-undo').addEventListener('click', () => {
  $('links-input').value = replacedText;
  replacedText = null;
  setRawDirty(true);
  $('links-input').focus();       // the button it was on is gone
  refreshParsePreview();
});
$('links-input').addEventListener('input', () => {
  setRawDirty(true);
  clearTimeout(parseTimer);
  parseTimer = setTimeout(refreshParsePreview, 250);
});
$('raw-save').addEventListener('click', saveRaw);
async function saveRaw() {
  try {
    rawDirty = false;                // typing while it saves makes it unsaved again
    applyLinksData(await api('/api/links', { method: 'PUT', body: { version: rawVersion, text: $('links-input').value } }));
    replacedText = null;
    renderRawState();
    renderLinks();
    toast('Saved links.txt');
  } catch (e) {
    setRawDirty(true);               // the typed text stays, whatever the file says
    if (e.status !== 409) { toast('Couldn’t save: ' + e.message, 'bad'); return; }
    applyLinksData(e.data);
    renderLinks();
    rawVersion = e.data.version;
    toast('links.txt was changed since you opened this text, so it wasn’t saved. Save again to replace the file with your text, or reload the page to start from the file.', 'bad');
  }
}
async function refreshParsePreview() {
  const seq = ++parseSeq;
  try {
    const d = await api('/api/links/parse', { method: 'POST', body: { text: $('links-input').value } });
    if (seq !== parseSeq) return;     // a later keystroke already answered
    lastParsed = d.parsed;
    renderParsePreview();
  } catch (_) { /* keep the last good counts */ }
}
function renderParsePreview() {
  const el = $('parse-preview');
  el.textContent = '';
  if (!lastParsed.total) { el.appendChild(mk('span', '', 'No Spotify, Apple Music, SoundCloud or YouTube links in the text.')); return; }
  el.append(mk('strong', '', plural(lastParsed.total, 'playlist')), ' in the text');
  for (const p of PROVIDER_ORDER) {
    const c = mk('span', 'pp-count');
    c.appendChild(brandMark(p, 13));
    c.appendChild(mk('span', 'num', String(lastParsed[p] || 0)));
    el.appendChild(c);
  }
}

// Provider chips + speed + the start button.
function selectedProviders() {
  return PROVIDER_ORDER.filter(p => { const cb = $('provider-' + p); return !cb || cb.checked; });
}
// The services switched off are remembered like the speed: SoundCloud, off because
// it was blocking, was back on after a refresh (#210). Those off, so a new service starts on.
let providersOff = [];
try { providersOff = JSON.parse(localStorage.getItem('mm3-off') || '[]'); } catch (_) { /* private mode */ }

// The bar's one line: what a run would use. A press unfolds it.
const SPEED_CAPTIONS = {
  careful: 'One song at a time. The slowest, and the least likely to get you rate-limited.',
  balanced: 'The safe middle. Fast can get you rate-limited.',
  fast: 'The most songs at once. SoundCloud and YouTube may rate-limit you.',
};
function renderRunSettings() {
  const on = selectedProviders(), off = PROVIDER_ORDER.filter(p => !on.includes(p));
  const names = list => listJoin(list.map(p => PROVIDER_BRANDS[p].label));
  const { format, quality } = selectedSound();
  const size = sizes[format === 'm4a' ? 'm4a' : quality];
  setText($('run-settings-main'), speedName(selectedSpeed()) + (format ? `, ${format === 'm4a' ? 'AAC' : 'MP3'}` : ''));
  setText($('run-settings-from'), (!off.length ? 'All services' : !on.length ? 'No services'
    : off.length < on.length ? `Without ${names(off)}` : `Only ${names(on)}`) + (size ? ` · about ${size} MB a minute` : ''));
  setText($('speed-caption'), SPEED_CAPTIONS[selectedSpeed()]);
  setText($('lib-speed-caption'), `Speed, here and in Links: ${speedName(selectedSpeed())}. ${SPEED_CAPTIONS[selectedSpeed()]}`);
  $('run-quality').hidden = format !== 'mp3';
  setText($('format-caption'), (format === 'mp3' ? 'For players that can’t play AAC. Each song is converted once more.'
    : `About ${size} MB a minute, in the source’s own quality.`) + ' Songs you already have stay as they are.');
  if (preview.of && preview.of !== previewOf()) closePreview();
  setText($('quality-caption'), `About ${size} MB a minute.` + (quality === 'best' ? ' It can’t sound better than its source.' : ''));
}
// On a short window the open bar goes to its place under the list (#324): follow it there, and back
const barSticks = () => getComputedStyle($('run-bar')).position === 'sticky';
let wasAt = null;
function followBar() {
  if (barSticks()) {
    if (wasAt !== null) scrollTo(0, wasAt);
    wasAt = null;
    return;
  }
  $('run-bar').scrollIntoView({ block: 'nearest' });
}
$('run-settings').addEventListener('click', () => {
  const open = $('run-options').hidden, from = scrollY;
  if (open) closePreview();
  $('run-options').hidden = !open;
  setAttr($('run-settings'), 'aria-expanded', String(open));
  if (open && !barSticks()) wasAt ??= from;
  followBar();
});

function renderChips() {
  const root = $('provider-chips');
  for (const p of PROVIDER_ORDER) {
    const n = linkEntries.filter(e => e.enabled && e.provider === p && inLinks(e)).length;
    let chip = $('chip-' + p);
    if (!chip) {
      chip = mk('label', 'chip');
      chip.id = 'chip-' + p;
      const cb = mk('input');
      cb.type = 'checkbox';
      cb.id = 'provider-' + p;
      cb.name = 'provider';
      cb.value = p;
      cb.checked = !providersOff.includes(p);
      cb.addEventListener('change', () => {
        providersOff = PROVIDER_ORDER.filter(x => !selectedProviders().includes(x));
        try { localStorage.setItem('mm3-off', JSON.stringify(providersOff)); } catch (_) { /* private mode */ }
        renderStartButton();
        renderRunSettings();
      });
      chip.appendChild(cb);
      chip.appendChild(brandMark(p, 15));
      chip.appendChild(mk('span', '', PROVIDER_BRANDS[p].label));
      chip.appendChild(mk('span', 'num'));
      root.appendChild(chip);
    }
    setText(chip.lastChild, String(n));
  }
  renderRunSettings();
}
function listJoin(items) {
  return items.length < 2 ? items.join('') : `${items.slice(0, -1).join(', ')} and ${items[items.length - 1]}`;
}
// "Download 4 playlists from SoundCloud": what a click will start, kept in
// step with the switches and the services in the bar.
let launching = false;
function pickedLinks() {
  const on = selectedProviders();
  return linkEntries.filter(e => e.enabled && on.includes(e.provider) && inLinks(e));
}
// What a run is asked for: nothing means links.txt as it is
function linksToRun() { return linkGroup ? pickedLinks().map(e => e.url).join('\n') : ''; }
function renderStartButton() {
  const picked = pickedLinks();
  const from = PROVIDER_ORDER.filter(p => picked.some(e => e.provider === p)).map(p => PROVIDER_BRANDS[p].label);
  setText($('btn-start-label'), picked.length
    ? `${isBusy() ? 'Queue' : 'Download'} ${plural(new Set(picked.map(e => combinedWith(e) || e)).size, 'playlist')}` : 'No playlists selected');
  setText($('btn-start-from'), !picked.length ? '' : linkGroup ? `in ${linkGroup}` : `from ${listJoin(from)}`);
  $('btn-start-from').classList.toggle('group', !!linkGroup);
  $('btn-start').disabled = launching || picked.length === 0;
  $('btn-preview').hidden = isBusy();          // the records change under it
  $('btn-preview').disabled = picked.length === 0;
  if (preview.of && (isBusy() || preview.of !== previewOf())) closePreview();      // it was about another run
}

// ── Preview: what this run would do (#34) ───────────────────────────────

let preview = { id: null, of: '', shown: -1 };
function previewOf() {
  const { format, quality } = selectedSound();
  return JSON.stringify([pickedLinks().map(e => e.url), format, quality]);
}
function closePreview() {
  if ($('run-preview').hidden) return;
  if (preview.id) api('/api/preview/' + preview.id, { method: 'DELETE' }).catch(() => {});
  preview = { id: null, of: '', shown: -1 };
  $('run-preview').hidden = true;
}
$('btn-preview-close').addEventListener('click', () => { closePreview(); $('btn-preview').focus(); });
$('btn-preview').addEventListener('click', async () => {
  if (rawDirty) {
    await saveRaw();
    if (rawDirty) return;
  }
  closePreview();
  if (!$('run-options').hidden) $('run-settings').click();
  const mine = preview = { id: null, of: previewOf(), shown: -1 };
  $('preview-rows').replaceChildren();
  setText($('preview-summary'), 'Reading your playlists. Nothing is downloaded.');
  $('run-preview').hidden = false;
  $('preview-heading').focus();
  try {
    let p = await api('/api/preview', { method: 'POST',
      body: { links: linksToRun(), providers: selectedProviders(), speed: selectedSpeed(), ...selectedSound() } });
    mine.id = p.id;
    while (mine === preview) {
      renderPreview(p);
      if (!p.running) return;
      await new Promise(done => setTimeout(done, 700));
      if (mine === preview) p = await api('/api/preview/' + mine.id);
    }
    if (mine.id !== preview.id) api('/api/preview/' + mine.id, { method: 'DELETE' }).catch(() => {});   // closed before it had an id
  } catch (e) {
    if (mine === preview) setText($('preview-summary'), e.message);
  }
});
function renderPreview(p) {
  const n = p.playlists.length;
  setText($('preview-summary'), p.running ? `Reading your playlists: ${n} of ${p.asked}. Nothing is downloaded.`
    : p.error ? `The preview stopped: ${p.error}` : p.stopped ? 'The preview was stopped.' : p.summary);
  const shown = p.running ? n : -2;
  if (preview.shown === shown) return;
  preview.shown = shown;
  const open = new Set([...document.querySelectorAll('#preview-rows details[open]')].map(d => d.dataset.link));
  const rows = p.playlists.filter(x => !x.nothing).map(x => previewRow(x, open.has(x.link)));
  const same = p.playlists.filter(x => x.nothing).length;
  if (same) {
    const row = mk('div', 'preview-row');
    row.append(icon('check', 'ok'), mk('span', '', `${plural(same, 'playlist')} ${same === 1 ? 'is' : 'are'} up to date`));
    rows.push(row);
  }
  $('preview-rows').replaceChildren(...rows);
}
function previewRow(x, open) {
  const names = [...x.songs.map(s => ['', s]), ...(x.download > x.songs.length ? [['', `and ${x.download - x.songs.length} more`]] : []),
    ...x.removed.slice(0, 10).map(s => ['To _removed: ', s]), ...(x.removed.length > 10 ? [['', `and ${x.removed.length - 10} more to _removed`]] : [])];
  const row = mk(names.length ? 'summary' : 'div', 'preview-row');
  const name = mk('span', 'preview-name', x.name);
  name.title = x.name;
  row.append(x.state === 'ok' ? brandMark(x.provider, 18) : icon('alert', 'warn'), name, mk('span', 'muted', x.details));
  if (!names.length) return row;
  row.append(icon('chevron'));
  const all = mk('details'), list = mk('ul', 'preview-songs');
  all.dataset.link = x.link;
  all.open = open;
  for (const [what, song] of names) list.append(mk('li', '', what + song));
  all.append(row, list);
  return all;
}
// Runs from before the presets were "parallel" or "sequential".
function speedName(s) { return s ? s[0].toUpperCase() + s.slice(1) : '—'; }
function selectedSpeed() {
  const r = document.querySelector('input[name="speed"]:checked');
  return r ? r.value : 'balanced';
}
// What new songs are saved as: the choice made here before, else the server's
// AUDIO_FORMAT and AUDIO_QUALITY, which come with the first status.
let sizes = {};
function selectedSound() {
  const of = name => (document.querySelector(`input[name="${name}"]:checked`) || {}).value;
  return { format: of('format'), quality: of('quality') };
}
function initSound(s) {
  if (Object.keys(sizes).length) return;
  sizes = s.mb_a_minute || {};
  for (const name of ['format', 'quality']) {
    let saved = null;
    try { saved = localStorage.getItem('mm3-' + name); } catch (_) { /* private mode */ }
    const all = [...document.querySelectorAll(`input[name="${name}"]`)];
    const pick = all.find(r => r.value === saved) || all.find(r => r.value === s['default_' + name]);
    if (pick) pick.checked = true;
    for (const r of all) r.addEventListener('change', () => {
      try { localStorage.setItem('mm3-' + name, r.value); } catch (_) { /* private mode */ }
      renderRunSettings();
    });
  }
  renderRunSettings();
}
// One setting, shown in Links and in the Library, whose buttons use it too (#212)
function setSpeed(value) {
  for (const r of document.querySelectorAll('input[name="speed"], input[name="lib-speed"]')) r.checked = r.value === value;
}
document.querySelectorAll('input[name="speed"], input[name="lib-speed"]').forEach(r => r.addEventListener('change', () => {
  setSpeed(r.value);
  try { localStorage.setItem('mm3-speed', r.value); } catch (_) { /* private mode */ }
  renderRunSettings();
  if (libItems.length) renderLibrary();        // its buttons say the speed
}));
try {
  const saved = localStorage.getItem('mm3-speed');
  if (saved && document.querySelector(`input[name="speed"][value="${saved}"]`)) setSpeed(saved);
} catch (_) { /* private mode */ }

// The pressed button is off until the server has answered, and a second press of
// any of them does nothing: a double click used to start the same run twice.
async function launchOnce(btn, work) {
  if (launching) return;
  launching = true;
  btn.disabled = true;
  try { await work(); } finally {
    launching = false;
    btn.disabled = false;
    renderStartButton();
  }
}
$('btn-start').addEventListener('click', () => launchOnce($('btn-start'), async () => {
  if (rawDirty) {
    await saveRaw();
    if (rawDirty) return;            // it said why; a run now would use other links than the ones typed
  }
  if ('Notification' in window && Notification.permission === 'default') {
    Notification.requestPermission().catch(() => {});
  }
  if (linkGroup && !pickedLinks().length) return;      // no links at all would mean every one
  await launchJob(linksToRun(), selectedProviders());
}));

// Shared by Links' start button and the Library's Resume / Retry buttons.
async function launchJob(links, providers) {
  let r;
  const speed = selectedSpeed();
  try {
    r = await api('/api/jobs', { method: 'POST', body: { links, providers, speed, ...selectedSound() } });
  } catch (e) { toast(e.message, 'bad'); return; }
  if (r.status === 'queued') {
    toast(r.existing ? `Already queued — starts after the current run (#${r.position} in line).`
      : `Queued at ${speedName(speed)} speed — starts after the current run (#${r.position} in line).`);
    pollStatus();
    return true;
  }
  attachToJob(r.job_id, { switchTab: true, links: r.links });
  // The button that was pressed is on a tab that is now hidden. Without this the
  // keyboard starts over at the top of the page, and a screen reader says nothing.
  $('live-heading').focus();
  if (r.existing) toast('This run is already going.');
  else toast(`Started ${plural(r.total_links, 'playlist')} at ${speedName(speed)} speed.`);     // read out as well
  return true;
}
