// The History tab: past runs, and what each did.
'use strict';

// ── History ─────────────────────────────────────────────────────────────

async function loadHistory() {
  let jobs;
  try { jobs = await api('/api/jobs'); } catch (e) { toast(e.message, 'bad'); return; }
  const root = $('history-list');
  root.textContent = '';
  if (!jobs.length) { root.appendChild(mk('p', 'empty', 'No runs yet.')); return; }
  const table = mk('table', 'table');
  const thead = mk('thead');
  const hr = mk('tr');
  const heads = ['Started', 'Result', 'Playlists', 'Tracks', 'Speed', 'Took'];
  for (const h of heads) hr.appendChild(mk('th', '', h));
  thead.appendChild(hr);
  table.appendChild(thead);
  const tbody = mk('tbody');
  for (const j of jobs) {
    const tr = mk('tr'), when = fmtWhen(j.created_at), over = j.finished_at && j.started_at;
    tr.appendChild(mk('td', 'num', over ? undefined : when));
    if (over) tr.firstChild.appendChild(runOpener(j.job_id, when, tr));
    const st = mk('td');
    st.appendChild(mk('span', 'status-chip ' + j.status, runWord(j.status) || j.status));
    tr.appendChild(st);
    tr.appendChild(mk('td', 'num', String((j.links || []).length)));
    const tracks = j.total
      ? `${j.done}/${j.total}` + (j.failed ? ` · ${j.failed} failed` : '') + (j.pending ? ` · ${j.pending} to do` : '')
      : '—';
    tr.appendChild(mk('td', 'num', tracks));
    tr.appendChild(mk('td', '', speedName(j.speed)));
    const took = j.finished_at ? j.finished_at - (j.started_at || j.created_at) : null;
    tr.appendChild(mk('td', 'num', fmtDuration(took)));
    [...tr.cells].forEach((td, i) => { if (i > 1) td.dataset.label = heads[i]; });     // a phone shows these, not the head
    tbody.appendChild(tr);
  }
  table.appendChild(tbody);
  root.appendChild(table);
}

// A run opens to what it did in each playlist: the songs that were new, came from
// YouTube, failed, or left.
const openRuns = new Set();         // stay open when the list is drawn again
function runOpener(id, when, tr) {
  const button = mk('button', 'run-open');
  button.type = 'button';
  button.append(icon('chevron'), mk('span', '', when));
  setAttr(button, 'aria-expanded', 'false');
  setAttr(button, 'aria-controls', 'run-' + id);
  button.addEventListener('click', () => toggleRun(id, button, tr));
  if (openRuns.has(id)) queueMicrotask(() => toggleRun(id, button, tr));
  return button;
}
async function toggleRun(id, button, tr) {
  const there = $('run-' + id);
  if (there) {
    openRuns.delete(id);
    there.remove();
    tr.classList.remove('open');
    setAttr(button, 'aria-expanded', 'false');
    return;
  }
  openRuns.add(id);
  const row = mk('tr', 'run-detail'), cell = mk('td'), panel = mk('div', 'report');
  row.id = 'run-' + id;
  cell.colSpan = tr.cells.length;
  panel.appendChild(mk('p', 'muted', 'Loading…'));
  cell.appendChild(panel);
  row.appendChild(cell);
  tr.after(row);
  tr.classList.add('open');
  setAttr(button, 'aria-expanded', 'true');
  let playlists, kept;
  try { ({ playlists, kept } = await api(`/api/jobs/${id}/changes`)); } catch (e) { setText(panel.firstChild, e.message); return; }
  if (!kept) {
    setText(panel.firstChild, 'This run is from an older version, which didn’t keep the songs it changed.' + (playlists.length ? ' Its playlists as they are now:' : ''));
    for (const p of playlists) panel.appendChild(runPlaylist(p));
    return;
  }
  panel.textContent = '';
  const changed = playlists.filter(p => ['new', 'youtube', 'missing', 'removed'].some(k => p[k].count));
  for (const p of changed) panel.appendChild(runPlaylist(p));
  const same = playlists.length - changed.length;
  if (same || !playlists.length) panel.appendChild(mk('p', 'muted', !playlists.length ? 'This run ended before it had read a playlist.'
    : changed.length ? `Nothing changed in the other ${same === 1 ? 'playlist' : same + ' playlists'}.`
    : `Nothing changed in ${same === 1 ? 'the playlist' : `any of the ${same} playlists`}.`));
}
function runPlaylist(p) {
  const box = mk('div', 'run-playlist'), top = mk('div', 'run-top');
  const counts = [`${p.done}/${p.total}`, p.failed ? `${p.failed} failed` : '', p.pending ? `${p.pending} to do` : ''];
  top.append(brandMark(p.provider, 18), mk('h2', '', p.name || p.url), mk('span', 'muted', counts.filter(Boolean).join(' · ')));
  if (p.retry) {
    const retry = mk('button', 'btn btn-sm', 'Retry failed');
    retry.type = 'button';
    retry.setAttribute('aria-label', `Retry failed: ${p.name || p.url}`);
    retry.addEventListener('click', () => launchOnce(retry, () => retryAndRun([p])));
    top.appendChild(retry);
  }
  const songs = mk('dl');
  for (const [k, word] of [['new', 'new'], ['youtube', 'from YouTube'], ['missing', 'failed'], ['removed', 'removed']]) {
    const { count, names } = p[k] || {};
    if (!count) continue;
    const dd = mk('dd', '', names.slice(0, 3).join(', '));
    const rest = names.length - 3;
    if (rest > 0) {
      const more = mk('button', 'as-link', `and ${count - 3} more`);
      more.type = 'button';
      more.addEventListener('click', () => {
        dd.textContent = names.join(', ') + (count > names.length ? ` and ${count - names.length} more` : '');
        dd.tabIndex = -1;
        dd.focus();
      });
      dd.append(' ', more);
    }
    if (k === 'removed') dd.append('. Kept in _removed');
    songs.append(mk('dt', '', `${count} ${word}`), dd);
  }
  box.appendChild(top);
  if (songs.children.length) box.appendChild(songs);
  return box;
}
