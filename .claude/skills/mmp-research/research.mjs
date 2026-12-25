#!/usr/bin/env node
// research.mjs — helper for the overnight research skill: pacing, labels, duplicates, filing, index.
// No dependencies beyond node and gh. Everything it writes goes under the research folder (default .research/).
//
//   node research.mjs setup                make the research folder; hide it from git through .git/info/exclude, or show it when TRACK
//   node research.mjs pace                 the budget verdict and what to do next (GO / SMALL / WRAP / STOP / UNKNOWN)
//   node research.mjs wait [--under 60]    block until the verdict is GO again (and the 5-hour figure under the line), in chunks of at most 50 minutes
//   node research.mjs wait --once          ONE chunk of at most 50 minutes, then exit: 0 at GO, 10 still waiting (run it in the
//                                          background, so its exit wakes the chat; start the next one until GO)
//   node research.mjs refresh              cache every issue title (number, state, title, labels) for duplicate checks
//   node research.mjs dup <words...>       likely duplicates: the cache, then GitHub's own title search
//   node research.mjs labels               create the run's labels that are missing (never edits an existing one)
//   node research.mjs file <findings.json> [--dry]   file every finding not yet filed; ledger + STATE after each
//   node research.mjs index                counts by category and severity, and the filed list grouped for the index issue
//   node research.mjs coverage <dir...> [--top N] [--since H]   tracked files no agent opened, least-read first
//
// Paths resolve from the repo this file is installed in (<repo>/.claude/skills/<prefix>-research/), never from the
// shell's working directory, so the helper works from any folder.
//
// Config (optional): research.config.mjs beside this file may export DIR, BUDGET (path to a sprint.mjs whose
// `budget` prints the verdict), LABELS ([name, color, description] rows), EXTRA_LABELS (added to every issue), PLACE (a command
// run after a filed batch), TRACK (true: the research folder is kept in git, so setup never excludes it).
import { execFileSync } from 'node:child_process';
import { createReadStream, existsSync, readFileSync, writeFileSync, appendFileSync, mkdirSync, readdirSync, statSync } from 'node:fs';
import { homedir } from 'node:os';
import { createInterface } from 'node:readline';
import { join, dirname, resolve, sep } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
let cfg = {};
if (existsSync(join(HERE, 'research.config.mjs'))) cfg = await import('./research.config.mjs');
// The repo root: three folders up from an installed copy, else the working directory (the library's own tests).
export const ROOT = HERE.split(sep).slice(-3, -1).join('/') === '.claude/skills' ? resolve(HERE, '..', '..', '..') : process.cwd();
const DIR = resolve(ROOT, cfg.DIR || '.research');
const findBudget = () => {
  if (cfg.BUDGET) return resolve(ROOT, cfg.BUDGET);
  const skills = join(ROOT, '.claude', 'skills');
  if (!existsSync(skills)) return null;
  const d = readdirSync(skills).find(n => n.endsWith('-sprint') && existsSync(join(skills, n, 'sprint.mjs')));
  return d ? join(skills, d, 'sprint.mjs') : null;
};
const LABELS = cfg.LABELS || [
  ['awaiting-maintainer-decision', 'fbca04', 'Research finding: the maintainer approves, rejects or picks an option'],
  ['feature-gap', '1d76db', 'Something users expect that the product lacks'],
  ['ui-slop', 'c5def5', 'Generic or careless visual design'],
  ['copy-slop', 'c5def5', 'Generic, hyped or machine-sounding wording'],
  ['code-slop', 'c5def5', 'Dead, duplicated or careless code'],
  ['ux', 'bfdadc', 'Friction, confusion or missing feedback'],
  ['accessibility', '0e8a16', 'Accessibility'],
  ['bug', 'd73a4a', "Something isn't working"],
  ['performance', 'f9d0c4', 'Speed, size or scale'],
  ['security', 'b60205', 'Security or privacy'],
  ['tech-debt', 'e4e669', 'Makes future work harder'],
  ['docs', '0075ca', 'Documentation'],
  ['tooling', 'ededed', 'Build, CI, developer tools'],
  ['source:brainstorm', 'd4c5f9', 'Came from the independent brainstorm'],
  ['sev:high', 'b60205', 'Severity: high'],
  ['sev:med', 'fbca04', 'Severity: medium'],
  ['sev:low', 'c2e0c6', 'Severity: low'],
];
const EXTRA = cfg.EXTRA_LABELS || ['awaiting-maintainer-decision'];
const sleep = ms => new Promise(r => setTimeout(r, ms));
const gh = (args, input) => execFileSync('gh', args, { encoding: 'utf8', input, cwd: ROOT, stdio: ['pipe', 'pipe', 'pipe'] });
// A flag's value, only when the flag is there: `rest[rest.indexOf(x) + 1]` read rest[0] when it was not.
export const flag = (args, name, fallback) => { const i = args.indexOf(name); return i >= 0 && args[i + 1] != null ? args[i + 1] : fallback; };
// The project folder Claude keeps transcripts in, named after the repo root.
const projectDir = () => join(homedir(), '.claude', 'projects', ROOT.replace(/[^A-Za-z0-9]/g, '-'));
const out = s => process.stdout.write(s + '\n');

// ---- pacing: the same verdicts and lines as the sprint skill ----
export function parseBudget(text) {
  const first = (text || '').split('\n')[0];
  const verdict = (first.match(/^(GO|SMALL|WRAP|STOP|UNKNOWN)\b/) || [])[1] || 'UNKNOWN';
  const mins = s => { if (!s) return null; const h = s.match(/(\d+)h(\d+)?/); if (h) return (+h[1]) * 60 + (+(h[2] || 0)); const m = s.match(/(\d+)m/); return m ? +m[1] : null; };
  const five = first.match(/5-hour (\d+)%[^)]*in ([0-9hm]+)\)/), week = first.match(/weekly (\d+)%[^)]*in ([0-9hm]+)\)/);
  const f = five ? { pct: +five[1], resetMin: mins(five[2]) } : null, w = week ? { pct: +week[1], resetMin: mins(week[2]) } : null;
  const binding = w && w.pct >= 98 ? 'weekly' : '5-hour';
  const lim = binding === 'weekly' ? w : f;
  return { verdict, five: f, weekly: w, binding, resumeInSeconds: lim && lim.resetMin != null ? lim.resetMin * 60 + 60 : null, line: first };
}
function pace() {
  const b = findBudget();
  if (!b) return { verdict: 'UNKNOWN', line: 'no <prefix>-sprint/sprint.mjs found: pace by hand', resumeInSeconds: null };
  let t = '';
  try { t = execFileSync('node', [b, 'budget'], { encoding: 'utf8', cwd: ROOT }); } catch (e) { t = String(e.stdout || ''); }
  return parseBudget(t);
}
const ADVICE = {
  GO: 'start the next step; a new subagent wave only if the 5-hour figure is under 70% (a wave of five costs ~20-25%)',
  SMALL: 'no new subagent wave; let running agents finish; do single-agent or own-context work (filing, writing, merging findings)',
  WRAP: 'start nothing new; update STATE.md; then pause (below)',
  STOP: 'update STATE.md now and pause (below)',
  UNKNOWN: 'usage cannot be read: finish the current step, update STATE.md, then pause 30 minutes and look again',
};

// ---- ledger ----
const LJ = join(DIR, 'ledger.json');
const ledger = () => existsSync(LJ) ? JSON.parse(readFileSync(LJ, 'utf8')) : [];
const saveLedger = rows => {
  writeFileSync(LJ, JSON.stringify(rows, null, 1));
  const md = ['# Ledger', '', '| id | title | category | severity | evidence | status |', '|---|---|---|---|---|---|',
    ...rows.map(r => `| ${r.id} | ${(r.title || '').replace(/\|/g, '/')} | ${r.category || ''} | ${r.severity || ''} | ${(r.evidence || '').replace(/\|/g, '/').replace(/\n/g, ' ').slice(0, 140)} | ${r.status || 'drafted'} |`)];
  writeFileSync(join(DIR, 'LEDGER.md'), md.join('\n') + '\n');
};

async function main() {
mkdirSync(DIR, { recursive: true });
const [cmd, ...rest] = process.argv.slice(2);
if (cmd === 'setup') {
  // TRACK decides whether the run's folder is part of the repo. Excluded through .git/info/exclude, never .gitignore,
  // so hiding it changes no tracked file.
  const ex = join(ROOT, '.git', 'info', 'exclude');
  const name = DIR.slice(ROOT.length + 1).replace(/\\/g, '/') + '/';
  const lines = existsSync(ex) ? readFileSync(ex, 'utf8').split('\n') : [];
  const has = lines.some(l => l.trim() === name);
  if (cfg.TRACK) {
    if (has) writeFileSync(ex, lines.filter(l => l.trim() !== name).join('\n'));
    out(`${name} is tracked (TRACK): save screenshots as WebP; offer one commit of it at the wrap-up`);
  } else {
    if (!has && existsSync(dirname(ex))) appendFileSync(ex, (lines.length && lines.at(-1) !== '' ? '\n' : '') + name + '\n');
    out(`${name} is kept out of git through .git/info/exclude`);
  }
} else if (cmd === 'pace') {
  const p = pace();
  out(p.line); out(`VERDICT: ${p.verdict}`); out(`DO: ${ADVICE[p.verdict]}`);
  if (!['GO', 'SMALL'].includes(p.verdict) && p.resumeInSeconds != null) {
    const d = Math.max(60, Math.min(3000, p.resumeInSeconds));
    out(`PAUSE: the ${p.binding} limit resets in ${Math.round(p.resumeInSeconds / 60)} min. Wake the chat every 50 minutes at most, never one long wait: under /loop, ScheduleWakeup delaySeconds=${d} with the same prompt; otherwise run \`node research.mjs wait --once\` in the background (its exit wakes the chat). Each wake: pace; not GO, start the next.`);
  }
} else if (cmd === 'wait') {
  // The reading can stay stale after a reset (nothing refreshes the status line while the session waits),
  // so the clock decides too: once the first reading's reset time has passed, the window is new.
  // The clock follows the LATEST readable reading (a first reading that came out early once ended a wait two hours
  // before the reset), and an UNKNOWN reading never moves it or ends the wait on its own.
  const under = +flag(rest, '--under', 101), once = rest.includes('--once');
  let resetAt = null;
  const ready = p => p.verdict === 'GO' && (!p.five || p.five.pct < under);
  for (let i = 0; i < (once ? 1 : 12); i++) {
    const p = pace();
    if (ready(p)) { out(`GO again: ${p.line}`); process.exit(0); }
    if (p.verdict !== 'UNKNOWN' && p.resumeInSeconds != null) resetAt = Date.now() + p.resumeInSeconds * 1000;
    if (p.verdict !== 'UNKNOWN' && resetAt !== null && Date.now() >= resetAt) { out(`the reset time has passed (reading still says: ${p.line}); carry on and pace again after the first step`); process.exit(0); }
    const left = resetAt !== null ? Math.ceil((resetAt - Date.now()) / 1000) : 1800;
    const s = Math.max(60, Math.min(3000, left));
    out(`${new Date().toISOString()} ${p.verdict}: waiting ${Math.round(s / 60)} min (${p.line})`);
    await sleep(s * 1000);
  }
  if (once) { const p = pace(); if (ready(p)) { out(`GO again: ${p.line}`); process.exit(0); } out(`still waiting: ${p.line} (start the next wait --once)`); process.exit(10); }
  out('still not GO after 12 waits'); process.exit(1);
} else if (cmd === 'harvest') {
  // An agent cut off by the usage limit (or a crash) writes nothing, but its transcript keeps every
  // tool call (not its reasoning): list the agents, then follow the leads a cut-off one was chasing.
  const base = projectDir();
  const hours = +flag(rest, '--since', 48);
  const want = rest.find(a => /^a[0-9a-f]{6,}$/.test(a));
  const since = Date.now() - hours * 3600e3;
  const found = [];
  for (const s of existsSync(base) ? readdirSync(base) : []) {
    const sub = join(base, s, 'subagents');
    if (!existsSync(sub)) continue;
    for (const f of readdirSync(sub).filter(f => f.endsWith('.jsonl'))) {
      const p = join(sub, f);
      if (statSync(p).mtimeMs < since) continue;
      const id = f.replace(/^agent-|\.jsonl$/g, '');
      if (want && !id.startsWith(want)) continue;
      let desc = '';
      try { desc = JSON.parse(readFileSync(p.replace(/\.jsonl$/, '.meta.json'), 'utf8')).description || ''; } catch { /* no meta */ }
      const calls = [], texts = [];
      for (const l of readFileSync(p, 'utf8').split('\n')) {
        let o; try { o = JSON.parse(l); } catch { continue; }
        const c = o.message?.content;
        if (o.type !== 'assistant' || !Array.isArray(c)) continue;
        for (const b of c) {
          if (b.type === 'text' && b.text.trim()) texts.push(b.text.trim());
          if (b.type === 'tool_use') {
            const i = b.input || {};
            const line = b.name === 'Grep' ? `grep ${i.pattern} ${i.path || ''}` : b.name === 'Read' ? `read ${i.file_path}${i.offset ? ':' + i.offset : ''}` : b.name === 'Bash' ? i.command : `${b.name} ${JSON.stringify(i)}`;
            calls.push(String(line).replace(/\s+/g, ' ').slice(0, 160));
          }
        }
      }
      const last = texts.at(-1) || '';
      found.push({ id, desc, calls, last, cut: !texts.length || /hit your .*limit|limit · resets/i.test(last), at: statSync(p).mtimeMs });
    }
  }
  found.sort((a, b) => a.at - b.at);
  if (!want) {
    for (const a of found) out(`${a.id.slice(0, 12)}  ${a.cut ? 'CUT OFF ' : 'finished'}  ${String(a.calls.length).padStart(4)} calls  ${a.desc}${a.cut ? '' : '  | ' + a.last.replace(/\s+/g, ' ').slice(0, 90)}`);
    out(`${found.filter(a => a.cut).length} cut off. 'harvest <id>' prints one's last 30 calls (and a finished one's report, for its "not covered" list).`);
  } else for (const a of found) {
    out(`# ${a.id} ${a.desc} (${a.cut ? 'cut off' : 'finished'}, ${a.calls.length} calls)`);
    for (const c of a.calls.slice(-30)) out('  ' + c);
    if (!a.cut) out('\n' + a.last.slice(0, 4000));
  }
} else if (cmd === 'overlaps') {
  // Two agents can find one defect from two sides; dup sees only GitHub, so compare our own findings.
  const stop = new Set('the and for with not from its are can one when that this into than has have only any each all every web server app android ios'.split(' '));
  const words = t => new Set((String(t).toLowerCase().match(/[a-z0-9/._-]{3,}/g) || []).filter(w => !stop.has(w)));
  const ledgerFile = join(DIR, 'ledger.json');
  const ledger = existsSync(ledgerFile) ? JSON.parse(readFileSync(ledgerFile, 'utf8')) : [];
  const status = id => ledger.find(r => r.id === id)?.status || 'not filed';
  const rows = [];
  const fdir = join(DIR, 'findings');
  for (const f of existsSync(fdir) ? readdirSync(fdir).filter(f => f.endsWith('.json')) : []) {
    let list; try { list = JSON.parse(readFileSync(join(fdir, f), 'utf8')); } catch { continue; }
    for (const x of Array.isArray(list) ? list : []) {
      // file:start-end spans from the evidence; two findings on overlapping lines of one file, or naming one route, look at one thing.
      const spans = [...String(x.evidence || '').matchAll(/([\w./-]+\.[a-z]{1,5}):(\d+)(?:-(\d+))?/g)].map(m => ({ f: m[1], a: +m[2], b: +(m[3] || m[2]) }));
      rows.push({ id: x.id, title: x.title, w: words(x.title), spans, routes: new Set((String(x.title + ' ' + (x.evidence || '')).match(/\/api\/[a-z0-9/_:-]+/gi) || []).map(r => r.toLowerCase())) });
    }
  }
  const pairs = [];
  for (let i = 0; i < rows.length; i++) for (let j = i + 1; j < rows.length; j++) {
    if (rows[i].id === rows[j].id) continue;
    const shared = [...rows[i].w].filter(w => rows[j].w.has(w));
    const score = shared.length / Math.max(1, Math.min(rows[i].w.size, rows[j].w.size));
    const sameLines = rows[i].spans.some(s => rows[j].spans.some(t => s.f === t.f && s.a <= t.b + 5 && t.a <= s.b + 5));
    const sameRoute = [...rows[i].routes].some(r => rows[j].routes.has(r));
    if ((shared.length >= 4 && score >= 0.4) || ((sameLines || sameRoute) && shared.length >= 2)) pairs.push({ score: score + (sameLines ? 0.3 : 0) + (sameRoute ? 0.3 : 0), a: rows[i], b: rows[j], shared: [...(sameRoute ? ['[same route]'] : []), ...(sameLines ? ['[same lines]'] : []), ...shared] });
  }
  pairs.sort((x, y) => y.score - x.score);
  for (const p of pairs.slice(0, +flag(rest, '--top', 20))) out(`${p.score.toFixed(2)}  ${p.a.id} (${status(p.a.id)}) ~ ${p.b.id} (${status(p.b.id)})\n      ${p.a.title.slice(0, 100)}\n      ${p.b.title.slice(0, 100)}\n      shared: ${p.shared.slice(0, 8).join(' ')}`);
  out(`${pairs.length} possible overlaps among ${rows.length} findings. Before filing, fold a new one into the other; once both are filed, say so in the index (never edit the issues).`);
} else if (cmd === 'coverage') {
  // Which tracked files under the given folders no agent opened (Read, or sed/cat/head/tail/awk on the path):
  // the next audit's scope. Counts every subagent of this project in the last --since hours (default 72).
  const valued = new Set(['--top', '--since'].map(n => rest.indexOf(n) + 1).filter(i => i > 0));
  const dirs = rest.filter((a, i) => !a.startsWith('--') && !valued.has(i));
  const hours = +flag(rest, '--since', 72), since = Date.now() - hours * 3600e3;
  const files = execFileSync('git', ['ls-files', ...(dirs.length ? dirs : ['.'])], { encoding: 'utf8', cwd: ROOT }).split('\n').filter(f => f && !/\.(png|jpg|jpeg|webp|gif|ico|svg|json|lock|md|ttf|otf|woff2?)$/i.test(f) && !/(^|\/)(locales|fonts|assets)\//.test(f));
  const opened = new Map(files.map(f => [f, 0]));
  // Every transcript counts: the subagents' AND the main thread's own (a file the run read itself was opened too).
  const base = projectDir();
  const transcripts = [];
  for (const s of existsSync(base) ? readdirSync(base) : []) {
    const p = join(base, s);
    if (s.endsWith('.jsonl')) transcripts.push(p);
    else if (existsSync(join(p, 'subagents'))) for (const f of readdirSync(join(p, 'subagents')).filter(f => f.endsWith('.jsonl'))) transcripts.push(join(p, 'subagents', f));
  }
  {
    for (const t of transcripts) {
      if (statSync(t).mtimeMs < since) continue;
      // A line at a time: a long session's file is over the longest string node can hold.
      for await (const l of createInterface({ input: createReadStream(t, 'utf8'), crlfDelay: Infinity })) {
        let o; try { o = JSON.parse(l); } catch { continue; }
        const c = o.message?.content;
        if (o.type !== 'assistant' || !Array.isArray(c)) continue;
        for (const b of c) {
          if (b.type !== 'tool_use') continue;
          const i = b.input || {};
          const s2 = (b.name === 'Read' ? String(i.file_path || '') : b.name === 'Bash' && /\b(sed -n|cat|head|tail|awk)\b/.test(i.command || '') ? i.command : '').replace(/\\/g, '/');
          if (!s2) continue;
          for (const file of files) if (s2.includes(file)) opened.set(file, opened.get(file) + 1);
        }
      }
    }
  }
  const lines = f => { try { return readFileSync(join(ROOT, f), 'utf8').split('\n').length; } catch { return 0; } };
  const rows = [...opened].map(([f, n]) => ({ f, n, l: lines(f) })).sort((a, b) => a.n - b.n || b.l - a.l);
  const never = rows.filter(r => r.n === 0);
  for (const r of rows.slice(0, +flag(rest, '--top', 30))) out(`${String(r.n).padStart(4)} opened  ${String(r.l).padStart(6)} lines  ${r.f}`);
  out(`${never.length} of ${rows.length} files never opened (${never.reduce((a, r) => a + r.l, 0)} lines).`);
} else if (cmd === 'refresh') {
  const all = JSON.parse(gh(['issue', 'list', '--state', 'all', '--limit', '5000', '--json', 'number,title,state,labels']));
  const rows = all.filter(i => !/@/.test(i.title)).map(i => [i.number, i.state[0], i.title, i.labels.map(l => l.name).join(',')].join('\t'));
  writeFileSync(join(DIR, 'issues_all.tsv'), rows.join('\n') + '\n');
  out(`${rows.length} issues cached (${all.length - rows.length} titles with an address left out)`);
} else if (cmd === 'dup') {
  const words = rest.map(w => w.toLowerCase()).filter(w => w.length > 2);
  const f = join(DIR, 'issues_all.tsv');
  const hits = existsSync(f) ? readFileSync(f, 'utf8').split('\n').filter(Boolean).map(l => l.split('\t'))
    .map(r => [words.filter(w => r[2].toLowerCase().includes(w)).length, r]).filter(([n]) => n >= Math.min(2, words.length))
    .sort((a, b) => b[0] - a[0]).slice(0, 8).map(([, r]) => `#${r[0]} ${r[1]} ${r[2]}`) : [];
  let live = '';
  try { live = gh(['issue', 'list', '--state', 'all', '--limit', '8', '--search', rest.join(' '), '--json', 'number,state,title', '--jq', '.[] | "#\\(.number) \\(.state[0:1]) \\(.title)"']); } catch {}
  out('cache:'); hits.forEach(out); out('github:'); out(live.trim());
} else if (cmd === 'labels') {
  const have = new Set(JSON.parse(gh(['label', 'list', '--limit', '500', '--json', 'name'])).map(l => l.name));
  for (const [n, c, d] of LABELS) {
    if (have.has(n)) continue;
    gh(['label', 'create', n, '--color', c, '--description', d]); out('created ' + n); await sleep(1500);
  }
  out('labels ready');
} else if (cmd === 'file') {
  const src = rest.find(a => !a.startsWith('--')), dry = rest.includes('--dry');
  const items = JSON.parse(readFileSync(resolve(src), 'utf8'));
  const rows = ledger();
  // A label the repo does not have makes gh refuse the whole issue: drop unknown ones and say so.
  let known = null;
  try { known = new Set(JSON.parse(gh(['label', 'list', '--limit', '1000', '--json', 'name'])).map(l => l.name)); } catch { /* offline: let gh decide */ }
  let made = 0;
  for (const it of items) {
    let row = rows.find(r => r.id === it.id);
    if (!row) { row = { id: it.id, title: it.title, category: it.category, severity: it.severity, evidence: it.evidence || '', status: it.status || 'drafted' }; rows.push(row); }
    if (/^(filed|duplicate|already tracked)/.test(row.status)) continue;
    if (it.status && /^(duplicate|already tracked)/.test(it.status)) { row.status = it.status; continue; }
    const wanted = [...new Set([...EXTRA, it.category, it.severity && 'sev:' + it.severity, ...(it.labels || [])].filter(Boolean))];
    const labels = known ? wanted.filter(l => known.has(l)) : wanted;
    if (labels.length < wanted.length) out(`${it.id}: no such label ${wanted.filter(l => !labels.includes(l)).join(', ')} (left off; run labels, or fix the finding)`);
    if (dry) { out(`[dry] ${it.id} ${it.title} [${labels.join(', ')}]`); continue; }
    if (made && made % 10 === 0) { const p = pace(); if (p.verdict === 'STOP') { saveLedger(rows); out(`PAUSED at ${it.id}: ${p.line}`); process.exit(3); } }
    const bodyFile = join(DIR, 'tmp-body.md'); writeFileSync(bodyFile, it.body);
    for (let attempt = 0; ; attempt++) {
      try {
        const url = gh(['issue', 'create', '--title', it.title, '--body-file', bodyFile, ...labels.flatMap(l => ['--label', l])]).trim();
        row.status = 'filed #' + url.split('/').pop(); row.url = url; made++;
        out(`${it.id} → ${url}`);
        break;
      } catch (e) {
        const msg = String(e.stderr || e.message);
        if (attempt < 4 && /secondary rate|rate limit|403|429|abuse/i.test(msg)) { out('rate limited, backing off'); await sleep(60000 * (attempt + 1)); continue; }
        row.status = 'error: ' + msg.split('\n')[0].slice(0, 120); out(`${it.id} failed: ${row.status}`); break;
      }
    }
    saveLedger(rows);
    appendFileSync(join(DIR, 'STATE.md'), `\n- filed ${it.id} ${row.status}`);
    await sleep(4000);
  }
  saveLedger(rows); out(`filed ${made}`);
  // PLACE (config): one command run after a batch is filed, so the new cards land in the board columns
  // they belong in now (a decision column, say) instead of waiting for the next board tidy.
  if (cfg.PLACE && made && !dry) { try { const r = execFileSync(cfg.PLACE[0], cfg.PLACE.slice(1), { encoding: 'utf8', stdio: 'pipe', cwd: ROOT }); out(r.trim().split('\n').pop()); } catch (e) { out(`could not place the new cards: ${String(e.stderr || e.message).split('\n')[0]}`); } }
} else if (cmd === 'index') {
  const rows = ledger(), filed = rows.filter(r => /^filed/.test(r.status));
  const by = k => Object.entries(filed.reduce((a, r) => (a[r[k]] = (a[r[k]] || 0) + 1, a), {})).map(([a, b]) => `${a}: ${b}`).join(' · ');
  out(`filed ${filed.length} of ${rows.length} findings`); out('by category: ' + by('category')); out('by severity: ' + by('severity'));
  const sevRank = { high: 0, med: 1, low: 2 };
  const groups = {};
  for (const r of filed) (groups[r.category] ||= []).push(r);
  const md = Object.entries(groups).map(([c, rs]) => `### ${c}\n` + rs.sort((a, b) => (sevRank[a.severity] ?? 3) - (sevRank[b.severity] ?? 3)).map(r => `- [ ] ${r.status.replace('filed ', '')} (${r.severity}) ${r.title}`).join('\n')).join('\n\n');
  writeFileSync(join(DIR, 'index-body.md'), md + '\n'); out('wrote ' + join(DIR, 'index-body.md'));
} else {
  out('usage: node research.mjs setup | pace | wait [--once] [--under N] | refresh | dup <words> | labels | file <findings.json> [--dry] | index | overlaps [--top N] | harvest [id] [--since H] | coverage <dir...> [--top N] [--since H]');
}
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) await main();
