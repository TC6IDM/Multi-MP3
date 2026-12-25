// The other sprints on this computer (claude-workflow#36). They all spend the same 5-hour window and week, and each
// one's state is in <temp>/<prefix>-sprint/, so a sprint can count them: no messages, no server, nobody in charge.
// Read only, and quiet: a folder that cannot be read is a sprint that is not counted.
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { basename, dirname, join } from 'node:path';
import { sprintLive } from './keep-awake.mjs';
import { averageCost, DEFAULT_ISSUE_COST } from './verdict.mjs';

/** Every tool call of a working session writes its heartbeat; silent for longer than this, it is not at work. */
export const WORKING_MINUTES = 30;
/** After a checkpoint a session may still be at work (its person asked for something): then its heartbeat goes on. */
const AFTER_CHECKPOINT_MINUTES = 5;

export function atWork({ pausedAt = null, seen }, now = Date.now()) {
  if (!pausedAt) return now - seen < WORKING_MINUTES * 60e3;
  return seen - Date.parse(pausedAt) > AFTER_CHECKPOINT_MINUTES * 60e3 && now - seen < AFTER_CHECKPOINT_MINUTES * 60e3;
}

const json = p => { try { return JSON.parse(readFileSync(p, 'utf8')); } catch { return null; } };
const mtime = p => { try { return statSync(p).mtimeMs; } catch { return 0; } };
const ahead = (iso, now) => { const t = Date.parse(iso ?? ''); return t > now ? t : null; };

/** Two logins never share a window: their resets differ. Unknown on either side counts as the same login. */
export function sameWindow(a, b, now = Date.now()) {
  const x = ahead(a?.sessionResets, now), y = ahead(b?.sessionResets, now);
  return !x || !y || Math.abs(x - y) < 15 * 60e3;
}

/** The live sprints beside the one in `dir`: [{ name, working, issue, cost, sessionAtStart, usage }]. */
export function otherSprints(dir, now = Date.now()) {
  const mine = json(join(dir, 'statusline-usage.json'));
  let folders = [];
  try { folders = readdirSync(dirname(dir)).filter(d => d.endsWith('-sprint') && d.toLowerCase() !== basename(dir).toLowerCase()); } catch { return []; }
  const found = [];
  for (const d of folders) {
    const at = join(dirname(dir), d), s = json(join(at, 'state.json'));
    if (!s?.branch) continue;
    const seen = Math.max(mtime(join(at, 'state.json')), mtime(join(at, 'keep-awake.beat')));
    const usage = json(join(at, 'statusline-usage.json'));
    if (!sprintLive({ exists: true, mtimeMs: seen, ended: s.ended }, now) || !sameWindow(mine, usage, now)) continue;
    found.push({
      name: d.replace(/-sprint$/, ''), working: atWork({ pausedAt: s.pausedAt, seen }, now),
      issue: s.current?.n ?? null, cost: s.current ? s.current.cost ?? averageCost(s) ?? DEFAULT_ISSUE_COST : 0,
      sessionAtStart: s.current?.sessionAtStart ?? null, usage,
    });
  }
  return found.sort((a, b) => a.name.localeCompare(b.name));
}

/** How much of the window the working sprints' issues in hand are still expected to take (at least 1% each). */
export function heldByOthers(others, session) {
  const busy = others.filter(o => o.working), n = busy.length + 1;
  return Math.round(busy.filter(o => o.issue).reduce((sum, o) => {
    const risen = typeof session === 'number' && typeof o.sessionAtStart === 'number' ? Math.max(0, session - o.sessionAtStart) : 0;
    return sum + Math.max(1, o.cost - risen / n); // the rise since it began is everyone's, so its own part is a share of it
  }, 0));
}

/** One line for budget, next and status, or null when this sprint is alone. For the session only, never a PR: it names repos. */
export function sharedLine(others, held = 0) {
  if (!others.length) return null;
  const busy = others.filter(o => o.working), quiet = others.filter(o => !o.working);
  return `SHARED: ${busy.length + 1} sprint${busy.length ? 's' : ''} working on this computer now: this one${busy.map(o => `, ${o.name} (${o.issue ? `#${o.issue}` : 'between issues'})`).join('')}`
    + (quiet.length ? ` · paused: ${quiet.map(o => o.name).join(', ')}` : '')
    + (busy.length ? ` · the lines are lowered for ${busy.length} other${busy.length === 1 ? '' : 's'}${held ? `, and their issues in hand still need about ${held}%` : ''}` : ' · the lines are the usual ones');
}
