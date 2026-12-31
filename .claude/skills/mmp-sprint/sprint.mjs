// A sprint (config.mjs NAME): Claude works GitHub issues one after another and checkpoints
// (push, the PR brought up to date, issue notes) before the 5-hour or weekly usage limit runs out. See SKILL.md.
//
//   node .claude/skills/<prefix>-sprint/sprint.mjs start [--mine] [--small-at 80] [--new-at 94] [--stop-at 96] [--keep-going] [--loop] [--autocompact [tokens]]   (on Fable the three default to 70 / 82 / 88)
//       --keep-going: takes everything it can (below). --loop: the person's message started with
//       /loop, so the sprint waits out resets and wakes itself; without it, it ends at the limit or
//       when nothing is left, keep-going or not (claude-workflow#25).
//       --autocompact: compact at ~200k tokens (or the number given) for this sprint only
//       (.claude/settings.local.json), put back by `end` (or by the hook if the sprint died).
//       Without it, compaction is left alone. `compact-window <tokens>|off` by hand.
//       Needs a clean working tree and room in the budget. --here: carry on the current sprint/
//       branch (and its PR), merging origin/main in, instead of a new branch. Otherwise fetches origin/main, makes the
//       branch sprint/<date-time> from it, and remembers the sprint (state file in the temp folder).
//       --mine: issues already assigned to whoever gh is signed in as first; without it, also
//       unassigned ones. With --keep-going, once those are done it moves on to unassigned
//       ones (maintainer, 2026-11-13). Never an issue assigned to someone else.
//       --issues 12,34,56: do these first, in this order (a parent = its open sub-issues), then
//       the board as usual; add --only to stop after them.
//       --label <name>: only issues that also carry this label (named issues still go first).
//       --external <path>: the work lands in another repo's checkout (the showcase site). This
//       repo's branch is left alone and gets no commits; finish then checks THAT checkout and
//       takes --pr <url>, and checkpoint pushes nothing.
//       --avoid 86,131: never these or anything under them. Anything under a parent assigned to
//       someone else is left out without being asked.
//   ... budget            GO / SMALL / WRAP / STOP / UNKNOWN, with both limits and when they reset.
//   ... budget --hook     The PostToolUse hook: silent unless a sprint is on and it is SMALL, WRAP or STOP.
//   ... next [--limit 8] [--mine] [--issues …] [--only]  The issues Claude can take, named ones first,
//                         then the board best first, and the room left (flags only without a sprint).
//   ... begin N           Re-checks the assignee on GitHub (exit 4 and skipped if someone else has
//                         taken it since), then notes the issue and the usage when it started.
//   ... finish N --note "…" [--needs-live | --needs-device]  After the issue's own commit (refused if the tree is
//                         dirty or the last commit does not name #N; exit 4 if the issue was closed or
//                         given to someone else since begin, as next and budget also check): notes what it cost, pushes, opens
//                         the PR on the first issue (labelled "sprint: running", so CI waits; a new one if the last was merged) or updates
//                         it, and moves the issue to In Review (work.mjs review: the note + the PR).
//                         --needs-live: nobody has tried it on a live job site yet. The PR still says Fixes
//                         (the merge closes it, maintainer 2026-11-12) and adds that it is not yet seen.
//   ... refresh           Rewrite the running PR's body only (the permission hook uses it to say it waits).
//   ... wake <seconds>    Run before every ScheduleWakeup of a paused --loop sprint (refused without it): records the next
//                         wake-up and rewrites the PR's top line to name it (each 55-minute wake moves it).
//   ... checkpoint [--title "…"] [--intro-file f.md] [--wake-in <seconds> | --next-wake <time>] [--reason limit|wind-down|nothing-left|checkpoint]  Rewrite the PR (title,
//                         Claude's description above the generated part, usage) and take the running label off: CI runs once.
//                         --wake-in / --next-wake: when the paused sprint wakes next, which the PR's last line names.
//   ... sizes             What each size has cost, measured on the board ("Usage %", set by finish
//                         from the 5-hour reading at begin and finish), and issues whose size label
//                         looks wrong. `next` shows each candidate's expected cost from the same figures.
//   ... statusline        The status line command: saves the 5-hour and weekly figures Claude Code
//                         hands it, so usage() rarely needs the endpoint (and its 429s).
//   ... skip N --why "…"  Note an issue passed over (needs a phone, a decision, too big…).
//   ... skip N --watched [--why "…"]  The permission hook got no answer (or a no) on the PR: labels it
//                         needs:watched-session and the PR lists it under "Left for a watched session
//                         (on purpose)". A later "allow P<n>" on the PR puts it back (`next` reads it).
//   ... unskip 12,34      Put passed-over issues back among the candidates (their blocker was answered).
//   ... approve 12[,34] --said "<their words>"  In a public repo nothing is started on an issue or a PR the
//                         owner did not open: `next` names it (OUTSIDE), `begin` refuses it (exit 4). This records
//                         the owner's own yes to that number, given in this conversation. Never on a comment's word.
//                         With --merge <commit> (all 40 characters, one PR): their yes to merging that PR at that
//                         commit, which the guard then lets through (approvedMerge in guard-rules.mjs). The sprint's
//                         own PR: only at its newest commit, with every check passed (asked of GitHub here).
//                         --repo <owner/name> for another repo's.
//   ... take-from LOGIN[,LOGIN] [--undo]  The person said the sprint may also take issues assigned to
//                         these developers (e.g. "and Andrew's"): they count as the person's own for
//                         `next`, `begin` and the parent rule. Only on the person's word, never on a guess.
//   ... precompact        PreCompact hook: tells the summary what to keep (silent without a sprint).
//   ... aftercompact      SessionStart "compact" hook: puts the sprint back in Claude's context.
//   ... status            Where the sprint stands, its PR and the questions waiting.
//   ... ask "…" [--options "A | B | C"] [--recommend B] [--link <mock-ups url>]
//                         Note a question for the checkpoint instead of stopping to ask it. The
//                         checkpoint posts every open one as one comment on the PR (options, the
//                         recommended one, the link), and `next` prints the answers under it.
//   ... clarify N --file <json>  Post "Assumptions before building" on the issue (size:M and up), from
//                         [{ assumption, answer, source } | { assumption, question, default }].
//   ... settle N [--why "…"]  Close open question N (as numbered in the posts): it was decided
//                         elsewhere (on its issue, in chat) and must not be asked again.
//   ... summary [--final] The PR body as it stands: Fixes lines, in progress, passed over, usage.
//   ... wind-down [--undo] Shut the sprint down gently: no new issue; the one in progress is
//                         finished and committed, then the checkpoint. Run it from any terminal
//                         while the sprint runs (the hook tells Claude on its next step), or say
//                         "wind down" / "/<prefix>-sprint wind down". --undo carries on as before.
//                         Under /loop it keeps waking after that, starting nothing new; `end` stops it.
//   ... end               Forget the sprint (after the checkpoint).
//
// The usage figures come from the endpoint Claude Code's /usage reads, with this machine's own
// Claude login. The token is read from ~/.claude/.credentials.json (or the macOS Keychain),
// sent only to api.anthropic.com, and never printed or stored anywhere else.
import { execFileSync, spawnSync } from 'node:child_process';
import { readFileSync, writeFileSync, mkdirSync, rmSync, existsSync, readdirSync, statSync } from 'node:fs';
import { homedir, tmpdir, platform } from 'node:os';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import https from 'node:https';
// The permission hook's rules (a synced repo keeps hooks in .claude/hooks, two folders up).
import { readAnswer, requestKey, ranInTerminal, ranFile } from '../../hooks/permission-rules.mjs';
import { ensureKeepAwake } from './keep-awake.mjs';
import { otherSprints, heldByOthers, sharedLine, sameWindow } from './others.mjs';

import { REPO, REPO_NAME, OWNER, PROJECT, MILESTONE_ORDER as MILESTONES, LINKED_REPOS, linkedRepoOf, NAME, PREFIX, NEEDS_LIVE_TEXT } from './repo.mjs';
import { CACHE_WAIT, cacheReturn, cacheLine, windDownLines, STALE_HOURS, LOOP_STALE_HOURS, DEFAULT_SMALL_AT, DEFAULT_NEW_AT, DEFAULT_STOP_AT, DEFAULT_WEEKLY_NEW_AT, DEFAULT_WEEKLY_STOP_AT, FABLE_LINES, LARGE_WEEKLY_UNDER, DEFAULT_ISSUE_COST, defaultLines, largeSessionAt, until, judge, isLarge, largeAllowed, averageCost, finishRefusal, takenAway, USAGE_FIELD, MEASURED_AFTER, issueUsage, usageNote, sizeAverages, expectedCost, misSized, readingLine, usageLines, decisionsComment, ANSWERERS, answersSince, answeredTexts, openQuestions, outsideQuestions, numberQuestions, nowLine, stopReason, wakeAt, pauseLine, withDone, withoutWaiting, findStalls, stallSummary, transcriptSince, takeable, nothingLeft, TIERS, HANDED_OFF, WATCHED, WATCHED_LABEL, watchedLines, sprintRecord, readRecord, resumableSprint, resumeState, closedSettles, answerPrs, ciResult, ownMergeBlock, bodyDue, labelChanges, sameBody, owedReviews, checksFor, dryWake, DRY_AFTER, clarifyComment, needsClarify, LOCK_FILE, conflictPlan } from './verdict.mjs';
// Values a repo may leave out of its config.mjs (DEVICE_LABEL, CHECKS): read by name, so none is an error.
import * as config from './repo.mjs';
const DIR = join(tmpdir(), `${PREFIX}-sprint`);
const STATE = join(DIR, 'state.json');
const CACHE = join(DIR, 'usage.json');
const RESTORE = join(DIR, 'compact-restore.json'); // what settings.local.json had before a sprint
const FAILED = join(DIR, 'usage-failed.json');      // the last failed read, for the back-off
const MODEL = join(DIR, 'statusline-model.json');   // the model id Claude Code last gave the status line
const STATUS = join(DIR, 'statusline-usage.json');  // the figures Claude Code last gave the status line

const args = process.argv.slice(2);
const action = args[0];
const opt = name => { const i = args.indexOf(`--${name}`); return i >= 0 ? args[i + 1] : undefined; };
const flag = name => args.includes(`--${name}`);
// gh goes through the issues folder's gh.mjs: a time limit on every call, and
// read-only calls tried again after a stall (claude-workflow#2). Everything else
// (pushes, work.mjs) gets a limit too, so no step of a sprint can hang for good.
const { gh: ghRun } = await import(new URL(`../${PREFIX}-issues/gh.mjs`, import.meta.url));
const { outsideWhy } = await import(new URL(`../${PREFIX}-issues/ready-rules.mjs`, import.meta.url));
const { readBoard, saveBoard, forgetBoard } = await import(new URL(`../${PREFIX}-issues/board-cache.mjs`, import.meta.url));
// A write that comes to the same thing done twice (a body, a label, a card): tried again after a stall too.
const ghWrite = list => ghRun(list, { quiet: true, repeatable: true });
const SH_TIMEOUT_MS = 5 * 60000;
const sh = (cmd, list, quiet) => cmd === 'gh'
  ? ghRun(list, { quiet })
  : execFileSync(cmd, list, { encoding: 'utf8', timeout: SH_TIMEOUT_MS, killSignal: 'SIGKILL', maxBuffer: 64 << 20, stdio: ['ignore', 'pipe', quiet ? 'ignore' : 'pipe'] }).trim();

// Only a sprint started by a message that begins with /loop waits and wakes (claude-workflow#25).
const NO_LOOP = 'NO LOOP: this sprint was not started with /loop, so no ScheduleWakeup. Checkpoint, give the summary and the questions, then run `sprint.mjs end`.';

// ---------- state ----------
// The Inbox at every step between issues (the owner, 2026-11-21): a sprint's
// start, each begin, finish and checkpoint, and every budget and next, so a
// comment never waits there for a whole sprint. `then` says what to do about it.
function inboxLine(then) {
  try {
    const inbox = sh('node', [new URL(`../${PREFIX}-issues/inbox.mjs`, import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1'), 'count'], true);
    return inbox ? `INBOX: ${inbox} ${then}` : 'Inbox: nothing waiting.';
  } catch {
    return 'Inbox: could not be read (offline or signed out); run inbox.mjs pending by hand.';
  }
}

function readState() {
  try {
    const s = JSON.parse(readFileSync(STATE, 'utf8'));
    const last = Date.parse(s.readings?.at(-1)?.at || s.startedAt);
    return Date.now() - last > (s.loop ? LOOP_STALE_HOURS : STALE_HOURS) * 3600e3 ? null : s;
  } catch { return null; }
}
function writeState(s) { mkdirSync(DIR, { recursive: true }); writeFileSync(STATE, JSON.stringify(s, null, 2)); }

// ---------- usage ----------
function claudeToken() {
  const config = process.env.CLAUDE_CONFIG_DIR || join(homedir(), '.claude');
  try { return JSON.parse(readFileSync(join(config, '.credentials.json'), 'utf8')).claudeAiOauth?.accessToken || null; } catch {}
  if (platform() === 'darwin') {
    try { return JSON.parse(sh('security', ['find-generic-password', '-s', 'Claude Code-credentials', '-w'], true)).claudeAiOauth?.accessToken || null; } catch {}
  }
  return null;
}

// The status line's copy (see `statusline` below): Claude Code hands the status
// line the same 5-hour and weekly figures on every refresh, from its own API
// replies, so reading them costs nothing and never trips the endpoint's 429.
// Another sprint on this computer may have a newer copy of the same figures (claude-workflow#36).
function statusLineUsage() {
  let own = null;
  try { own = JSON.parse(readFileSync(STATUS, 'utf8')); } catch {}
  const newer = own ? others().map(o => o.usage).filter(x => x?.at > own.at && ahead(x) && sameWindow(own, x)).sort((a, b) => b.at - a.at)[0] : null;
  const s = newer || own;
  return s && Date.now() - s.at < 5 * 60000 ? s : null;
}
const ahead = x => Date.parse(x.sessionResets ?? '') > Date.now();

// The other sprints on this computer, read once per command, and the verdict with them counted.
let seen = null;
function others() { return (seen ??= otherSprints(DIR)); }
const atWork = () => others().filter(o => o.working).length;
const judged = (u, s) => judge(u, s, Date.now(), atWork());
const shared = u => sharedLine(others(), heldByOthers(others(), u?.error ? null : u?.session));

// The session's model, as the status line last saw it. Trusted for half an
// hour: the line refreshes on every turn, so anything older is another session.
function sessionModel() {
  try {
    const m = JSON.parse(readFileSync(MODEL, 'utf8'));
    return Date.now() - m.at < 30 * 60000 ? m : null;
  } catch { return null; }
}

// The three lines a sprint starts with when none is named, and why.

async function usage(maxAgeSeconds = 60) {
  const fromStatusLine = statusLineUsage();
  if (fromStatusLine) return fromStatusLine;
  let cached = null;
  try { cached = JSON.parse(readFileSync(CACHE, 'utf8')); } catch {}
  if (cached && Date.now() - cached.at < maxAgeSeconds * 1000) return cached;
  // The endpoint rate-limits (429) when asked too often, and every retry keeps
  // it limited: after a failure, leave it alone for two minutes.
  let failed = null;
  try { failed = JSON.parse(readFileSync(FAILED, 'utf8')); } catch {}
  const fresh = failed && Date.now() - failed.at < 2 * 60000 ? { error: failed.error } : await readUsage();
  if (fresh.error && !(failed && Date.now() - failed.at < 2 * 60000)) { try { mkdirSync(DIR, { recursive: true }); writeFileSync(FAILED, JSON.stringify({ at: Date.now(), error: fresh.error })); } catch {} }
  if (!fresh.error) rmSync(FAILED, { force: true });
  // A reading under twenty minutes old is still a fair guide; older, UNKNOWN.
  if (fresh.error && cached && Date.now() - cached.at < 20 * 60000) return { ...cached, stale: `${fresh.error}; using the reading from ${Math.round((Date.now() - cached.at) / 60000)} min ago` };
  return fresh;
}

async function readUsage() {
  const token = claudeToken();
  if (!token) return { error: 'no Claude login found on this machine' };
  try {
    // node:https without keep-alive, not fetch: on Windows, process.exit() while fetch's pooled
    // socket is closing trips a libuv assertion and the process dies with exit 127.
    const r = await new Promise((resolve, reject) => {
      const req = https.get('https://api.anthropic.com/api/oauth/usage', {
        agent: false,
        headers: { Authorization: `Bearer ${token}`, 'anthropic-beta': 'oauth-2025-04-20' },
        timeout: 8000,
      }, res => {
        let body = '';
        res.setEncoding('utf8');
        res.on('data', c => { body += c; });
        res.on('end', () => resolve({ status: res.statusCode, body }));
      });
      req.on('timeout', () => req.destroy(Object.assign(new Error('timeout'), { name: 'TimeoutError' })));
      req.on('error', reject);
    });
    if (r.status !== 200) return { error: `the usage endpoint answered ${r.status}` };
    const j = JSON.parse(r.body);
    const pct = v => (typeof v === 'number' && Number.isFinite(v) ? v : null);
    // Weekly: the overall limit, and the Opus-only one when the plan has it.
    const weeklies = [j.seven_day, j.seven_day_opus].filter(w => pct(w?.utilization) !== null);
    const weekly = weeklies.sort((a, b) => b.utilization - a.utilization)[0];
    const out = {
      at: Date.now(),
      session: pct(j.five_hour?.utilization), sessionResets: j.five_hour?.resets_at || null,
      weekly: pct(weekly?.utilization), weeklyResets: weekly?.resets_at || null,
    };
    if (out.session === null && out.weekly === null) return { error: 'the usage endpoint gave no figures' };
    mkdirSync(DIR, { recursive: true });
    writeFileSync(CACHE, JSON.stringify(out));
    return out;
  } catch (e) { return { error: `could not reach the usage endpoint (${e.name})` }; }
}



function record(s, u, step) {
  if (!s || u.error) return;
  // A 5-hour reading well below the last one: the window reset (keep-going carried on past it).
  const prev = s.readings?.at(-1);
  if (prev && typeof prev.session === 'number' && typeof u.session === 'number' && u.session < prev.session - 5) s.resets = (s.resets || 0) + 1;
  s.readings = [...(s.readings || []), { at: new Date().toISOString(), session: u.session, sessionResets: u.sessionResets ?? null, weekly: u.weekly, weeklyResets: u.weeklyResets ?? null, step }].slice(-300);
}



// ---------- the sprint's PR (maintainer, 2026-11-13) ----------
// The PR is open from the first finished issue on, so anyone can watch a sprint
// come in commit by commit, each issue reaching In Review as its commit lands,
// and merge it when its owner stops. A real PR, never a draft. While the sprint
// works, the PR carries RUNNING and CI skips it (.github/workflows/ci.yml, once it exists); the
// checkpoint takes the label off, and that one `unlabeled` event runs CI once
// (maintainer's yes, 2026-11-13; it keeps issue #307's saving). While paused the
// PR carries CHECKPOINT (blue) instead, and it swaps back when the sprint works
// again (#334). Taking CHECKPOINT off runs nothing: a CI workflow should react only to RUNNING coming off.
const RUNNING = 'sprint: running';
const CHECKPOINT = 'sprint: checkpoint';
const LABELS = {
  [RUNNING]: ['FBCA04', 'A sprint is still adding commits; CI runs when it checkpoints'],
  [CHECKPOINT]: ['3659E3', 'The sprint is paused at a checkpoint; CI has run on this state']
};
// Puts one sprint label on and the other off. The new one goes on first, so the
// PR is never without a label in between, and only RUNNING's removal runs CI.
// Only what changes is written (claude-workflow#13), and over REST, whose limit is apart from the board's.
// pr: { number, labels } from openPr. Returns true when the other label really came off.
function sprintLabel(pr, on) {
  const off = on === RUNNING ? CHECKPOINT : RUNNING;
  const { add, remove } = labelChanges((pr.labels || []).map(l => l.name), on, off);
  const path = `repos/${REPO}/issues/${pr.number}/labels`;
  if (add) {
  sh('gh', ['label', 'create', on, '--repo', REPO, '--color', LABELS[on][0], '--description', LABELS[on][1], '--force'], true);
    ghWrite(['api', '--method', 'POST', path, '-f', `labels[]=${on}`]);
  }
  let cameOff = false;
  if (remove) {
    try { ghWrite(['api', '--method', 'DELETE', `${path}/${encodeURIComponent(off)}`]); cameOff = true; }
    catch { /* taken off by hand meanwhile */ }
  }
  pr.labels = [{ name: on }];
  return cameOff;
}
const ATTRIBUTION = '🤖 Generated with [Claude Code](https://claude.com/claude-code)';

function openPr(branch) {
  const list = JSON.parse(sh('gh', ['pr', 'list', '--repo', REPO, '--head', branch, '--state', 'open', '--json', 'number,url,body,labels', '--limit', '5']));
  return list[0] || null;
}

// The one place the PR's body is written: nothing when it already says this, and over REST.
// `was`: the body GitHub has, when it was just read.
function writeBody(s, n, running, { title, was } = {}) {
  const text = prBody(s, n, running);
  s.bodyAt = new Date().toISOString();
  delete s.bodyOwed;
  if (title || was == null || !sameBody(was, text)) {
    const file = join(DIR, 'pr.md');
    writeFileSync(file, text);
    ghWrite(['api', '--method', 'PATCH', `repos/${REPO}/pulls/${n}`, '-F', `body=@${file}`, ...(title ? ['-f', `title=${title}`] : [])]);
  }
  writeState(s);
}

const percent = v => (v ?? '?') + '%';

// The body is written here, never by hand, so every sprint PR says what it
// cost (maintainer, 2026-11-13: "keep putting the weekly / 5hr usage in the PRs").
// Claude's own description goes above it with `checkpoint --intro-file`.
function prBody(s, pr, running) {
  // A linked repo's issues are on that repo's PR (#57), never Fixes lines here:
  // this PR's merge would close them with their code still unmerged there.
  // One line per issue, even from a state file written before finish could be run again safely.
  const done = s.done.filter(d => d.pr === pr && !d.repo).reduce(withDone, []);
  const lines = [];
  // What the sprint is on right now, first (claude-workflow#1): rewritten at begin as well as finish.
  const now = nowLine(s, running);
  if (now) lines.push(now, '');
  if (s.intro?.pr === pr) lines.push(s.intro.text.trim(), '');
  lines.push(...(done.length ? ['## Done',
    // Every finished issue closes on merge (maintainer, 2026-11-12), including one
    // nobody has seen on a phone yet; the line says so instead of keeping it open.
    ...done.map(d => `- ${d.title ? `${d.title}: ` : ''}Fixes #${d.n}${d.device ? ` (${NEEDS_LIVE_TEXT})` : ''}${d.cost != null ? ` · ${d.cost}% of the 5-hour window` : ''}${d.weeklyCost != null ? `, ${d.weeklyCost}% of the week` : ''}`)]
    : ['Nothing finished yet.']));
  // Commits on the branch from an earlier sprint on it (a restart, --here) are
  // not in s.done, and without their Fixes lines the merge left them open (#473,
  // 2026-11-14: PR #428 closed only #424 of twelve).
  const listed = new Set([...done.map(d => d.n), ...(s.current ? [s.current.n] : []), ...(s.handedOff || []).map(h => h.n)]);
  const earlier = [];
  let subjects = '';
  try { subjects = sh('git', ['log', '--no-merges', '--format=%s', 'origin/main..HEAD'], true); } catch {}
  for (const subject of subjects.split('\n')) {
    if (/^WIP\b/.test(subject)) continue;
    const named = subject.match(/\((#\d+(?:, #\d+)*)\)\s*$/);
    for (const n of named ? named[1].match(/\d+/g).map(Number) : []) if (!listed.has(n)) { listed.add(n); earlier.push(`- ${subject.replace(/\s*\((#\d+(?:, #\d+)*)\)\s*$/, '')}: Fixes #${n}`); }
  }
  if (earlier.length) lines.push('', '## Also on this branch (an earlier sprint)', ...earlier);
  for (const [name, l] of Object.entries(s.linked || {})) {
    const there = s.done.filter(d => d.repo === name);
    if (there.length) lines.push('', `## In ${name}`, `${l.pr ? `${l.repo}#${l.pr}` : l.repo} holds these; its merge closes them:`, ...there.map(d => `- ${d.title ? `${d.title}: ` : ''}#${d.n}`));
  }
  if (s.current && !running) lines.push('', '## In progress', `- #${s.current.n}${s.current.repo ? ` (in ${s.current.repo})` : ''}: not finished, kept off this PR (see its "Next" comment)`);
  if (s.skipped.length) lines.push('', '## Passed over', ...s.skipped.map(d => `- #${d.n}: ${d.why}`));
  // Left on purpose for a session someone watches (needs:watched-session), so nobody reads them as stuck.
  lines.push(...watchedLines((s.leftForWatched || []).filter(w => !listed.has(w.n))));
  // Claude's part done, the rest waits on a person: listed without Fixes, so the merge leaves them open.
  if (s.handedOff?.length) lines.push('', '## Prepared, waiting on a person (these stay open)', ...s.handedOff.map(h => `- #${h.n}${h.title ? ` ${h.title}` : ''}: ${h.why}`));
  if (s.rules?.length) lines.push('', '## Rules worth keeping', ...s.rules.map(r => `- ${r.rule}${r.n ? ` (from #${r.n})` : ''}`));
  // Each reading says when its windows reset, measured from that reading's own time.
  const usage = usageLines(s.readings, s.resets);
  if (usage.length) lines.push('', ...usage);
  lines.push('', running
    ? `_The sprint is still running: each issue arrives as its own commit and its card moves to In Review. The "${RUNNING}" label holds CI back until the checkpoint takes it off (CI then runs once; take it off by hand to run CI sooner). It can be merged at any time; a later issue then opens a new PR._`
    : pauseLine(s), '', ATTRIBUTION,
  // The sprint's record (claude-workflow#14): a restart, on any machine, carries on from it.
  sprintRecord({ ...s, pr: pr ?? null }));
  return lines.join('\n');
}

// Pushes the branch and makes sure the PR exists and says what is on it.
// Returns the PR's number, or null when nothing is finished yet. A PR merged
// mid-sprint is left alone: the next finished issue opens a new one.
// `ci` says what the last checkpoint's publish did about CI: 'started', 'same' (nothing new) or 'refused'.
let ci = null;
function publish(s, running) {
  const file = join(DIR, 'pr.md');
  let pr = openPr(s.branch);
  const head = sh('git', ['rev-parse', 'HEAD']);
  // A second checkpoint after a fix finds RUNNING already off, and taking off a label that isn't
  // there starts nothing: put it on first when the branch has moved (claude-workflow#38).
  const moved = head !== (s.checkpointSha ?? s.ciCheck?.sha);
  // The label goes on before the push, so the push's CI run skips.
  if (pr && (running || moved)) sprintLabel(pr, RUNNING);
  const opened = !pr;
  sh('git', ['push', '-u', 'origin', s.branch], true);
  const loose = s.done.filter(d => d.pr == null && !d.repo);
  if (!pr) {
    if (!loose.length) return null;
    writeFileSync(file, prBody(s, null, running));
    const title = s.title || loose[0].title || `Sprint ${s.branch}`;
    // Draft, label, then ready: a PR opened before its label would run CI at once.
    const url = sh('gh', ['pr', 'create', '--repo', REPO, '--base', 'main', '--head', s.branch, '--draft', '--title', title, '--body-file', file]);
    pr = { number: Number(url.match(/\/pull\/(\d+)/)[1]), url, labels: [] };
    if (running) sprintLabel(pr, RUNNING);
    sh('gh', ['pr', 'ready', String(pr.number), '--repo', REPO], true);
    if (s.intro?.pr == null && s.intro) s.intro.pr = pr.number;     // written before this PR existed
    else if (s.intro && s.intro.pr !== pr.number) delete s.intro;  // written for a PR already merged
  }
  for (const d of loose) d.pr = pr.number;
  s.pr = pr.number;
  writeState(s);
  writeBody(s, pr.number, running, { title: running ? null : s.title, was: pr.body });
  if (!running) {
    const had = (pr.labels || []).some(l => l.name === RUNNING);
    const cameOff = sprintLabel(pr, CHECKPOINT); // RUNNING comes off: CI runs once
    ci = cameOff || opened ? 'started' : had ? 'refused' : 'same';
    if (ci !== 'refused') { s.checkpointSha = head; writeState(s); }
  }
  return pr.number;
}

// ---------- linked repos (#57) ----------
// One sprint also works ai-job-search (config.mjs LINKED_REPOS). The owner's own
// checkout is never switched, committed to or cleaned: often it is mid-edit on
// a branch of its own. The sprint adds a git worktree beside it instead
// (<parent>/<name>-sprint) on a branch named like this sprint's, made from that
// repo's own main. guard.mjs allows commits and pushes there on that branch only.
const repoRoot = () => sh('git', ['rev-parse', '--show-toplevel']);
const branchExists = (dir, branch) => { try { sh('git', ['-C', dir, 'rev-parse', '--verify', '--quiet', `refs/heads/${branch}`], true); return true; } catch { return false; } };

/** Adds the worktree for each linked repo (or only `only`) to s.linked. Returns what happened, one line each. */
function linkRepos(s, only) {
  s.linked = s.linked || {};
  const said = [];
  for (const [name, cfg] of Object.entries(LINKED_REPOS)) {
    if (only && only !== name) continue;
    if (s.linked[name]) { said.push(`${name}: linked at ${s.linked[name].worktree} on ${s.linked[name].branch}`); continue; }
    const checkout = resolve(repoRoot(), cfg.path);
    try { sh('git', ['-C', checkout, 'rev-parse', '--show-toplevel'], true); }
    catch { said.push(`${name}: no checkout at ${checkout}; its issues are skipped this sprint`); continue; }
    const worktree = resolve(checkout, '..', `${name}-sprint`);
    const branch = s.branch;
    try {
      sh('git', ['-C', checkout, 'fetch', cfg.remote, cfg.base], true);
      const start = ['--no-track', '-b', branch, `${cfg.remote}/${cfg.base}`];
      if (existsSync(worktree)) {
        // Left by an earlier sprint (end keeps one that still had work in it).
        const dirty = sh('git', ['-C', worktree, 'status', '--porcelain']);
        if (dirty) { said.push(`${name}: ${worktree} still has uncommitted work from before; left alone, not linked (ask the owner)`); continue; }
        sh('git', ['-C', worktree, 'switch', ...(branchExists(checkout, branch) ? [branch] : ['--no-track', '-c', branch, `${cfg.remote}/${cfg.base}`])], true);
      } else {
        sh('git', ['-C', checkout, 'worktree', 'add', worktree, ...(branchExists(checkout, branch) ? [branch] : start)], true);
      }
    } catch (e) { said.push(`${name}: could not make the worktree (${String(e.message).split('\n')[0]}); not linked`); continue; }
    s.linked[name] = { checkout, worktree, branch, repo: cfg.repo, remote: cfg.remote, base: cfg.base, pr: null };
    said.push(`${name}: worktree ${worktree} on ${branch} from ${cfg.remote}/${cfg.base} (your checkout ${checkout} is untouched)`);
  }
  writeState(s);
  return said;
}

function linkedPrBody(s, name, running) {
  const done = s.done.filter(d => d.repo === name);
  const lines = [];
  // Titles and numbers only: when the board is public (config.mjs PUBLIC_BOARD) no private data goes in either PR.
  lines.push(...(done.length ? ['## Done', ...done.map(d => `- ${d.title ? `${d.title}: ` : ''}Fixes ${REPO}#${d.n}${d.cost != null ? ` · ${d.cost}% of the 5-hour window` : ''}`)] : ['Nothing finished yet.']));
  if (s.current?.repo === name) lines.push('', '## In progress', `- ${REPO}#${s.current.n}`);
  lines.push('', `The issues live on the ${REPO_NAME} board; this PR's merge closes them. ${s.pr ? `The same sprint's ${REPO_NAME} PR: ${REPO}#${s.pr}.` : ''}`.trim());
  lines.push('', running ? '_The sprint is still running: each issue arrives as its own commit._' : '_The sprint has checkpointed._', '', ATTRIBUTION);
  return lines.join('\n');
}

/** Pushes the linked worktree's branch and opens or updates that repo's PR. Returns the PR's number, or null. */
function publishLinked(s, name, running) {
  const l = s.linked?.[name];
  if (!l) return null;
  const done = s.done.filter(d => d.repo === name);
  if (!done.length && !l.pr) return null;
  sh('git', ['-C', l.worktree, 'push', '-u', l.remote, l.branch], true);
  const file = join(DIR, `pr-${name}.md`);
  writeFileSync(file, linkedPrBody(s, name, running));
  let pr = JSON.parse(sh('gh', ['pr', 'list', '--repo', l.repo, '--head', l.branch, '--state', 'open', '--json', 'number,url', '--limit', '5']))[0] || null;
  // Its own title, from what is on it (the sprint's title describes this repo's PR, not that one).
  const title = `${NAME} sprint ${l.branch.replace(/^sprint\//, '')}: ${done.length === 1 ? done[0].title : `${done.length} fleet issues`}`;
  if (!pr) {
    const url = sh('gh', ['pr', 'create', '--repo', l.repo, '--base', l.base, '--head', l.branch, '--title', title, '--body-file', file]);
    pr = { number: Number(url.match(/\/pull\/(\d+)/)[1]), url };
  } else {
    sh('gh', ['pr', 'edit', String(pr.number), '--repo', l.repo, '--body-file', file, '--title', title]);
  }
  l.pr = pr.number;
  for (const d of done) d.pr = pr.number;
  writeState(s);
  return pr.number;
}

// ---------- issues ----------
// ---------- usage per issue on the board (#49) ----------
// Every finished issue's 5-hour usage goes into the board's "Usage %" number
// field, so the cost of each size is measured across sprints (the state file is
// deleted by `end`; the board stays). The field is made on first use.
// Read once per command: every read is a full board listing, and GitHub's GraphQL limit is shared
// by every script a sprint runs (one run of `next` used to list it twice).
let boardItemsRead = null;
function boardItems() {
  return boardItemsRead ??= JSON.parse(sh('gh', ['project', 'item-list', PROJECT, '--owner', OWNER, '--limit', '1000', '--format', 'json'])).items;
}
// [{ n, size, usage }] for the board's issues (the field keys are the lowercased field names).
// The averages move slowly, so `next` reads them from the last two hours' listing (claude-workflow#13);
// `fresh` (the `sizes` command) lists the board again.
function boardUsage(fresh = false) {
  const kept = readBoard().usage;
  if (!fresh && kept && Date.now() - kept.at < 2 * 3600e3) return kept.rows;
  const key = USAGE_FIELD.toLowerCase();
  const rows = boardItems().filter(i => i.content?.number).map(i => ({ n: i.content.number, size: i.size ?? null, usage: typeof i[key] === 'number' ? i[key] : null }));
  saveBoard({ usage: { at: Date.now(), rows }, items: Object.fromEntries(boardItems().filter(i => i.content?.number && i.id && (!i.content.repository || i.content.repository === REPO)).map(i => [i.content.number, i.id])) });
  return rows;
}
function setBoardUsage(n, value) {
  const board = readBoard();
  const note = () => { const u = readBoard().usage; if (u) saveBoard({ usage: { ...u, rows: u.rows.map(r => (r.n === n ? { ...r, usage: value } : r)) } }); };
  if (board.projectId && board.usageField && board.items[n]) {
    try { ghWrite(['project', 'item-edit', '--id', board.items[n], '--project-id', board.projectId, '--field-id', board.usageField, '--number', String(value)]); note(); return true; }
    catch { forgetBoard(); }
  }
  const fields = JSON.parse(sh('gh', ['project', 'field-list', PROJECT, '--owner', OWNER, '--format', 'json', '--limit', '50'])).fields;
  let field = fields.find(f => f.name === USAGE_FIELD);
  if (!field) field = JSON.parse(sh('gh', ['project', 'field-create', PROJECT, '--owner', OWNER, '--name', USAGE_FIELD, '--data-type', 'NUMBER', '--format', 'json']));
  const item = boardItems().find(i => i.content?.number === n);
  if (!item) return false;
  const projectId = sh('gh', ['project', 'view', PROJECT, '--owner', OWNER, '--format', 'json', '--jq', '.id']);
  sh('gh', ['project', 'item-edit', '--id', item.id, '--project-id', projectId, '--field-id', field.id, '--number', String(value)]);
  saveBoard({ projectId, usageField: field.id, items: { [n]: item.id } });
  note();
  return true;
}

const has = (issue, name) => issue.labels.some(l => l.name === name);
const rank = (issue, prefix, order) => { const i = order.findIndex(v => has(issue, `${prefix}${v}`)); return i < 0 ? order.length : i; };

const whoAmI = () => sh('gh', ['api', 'user', '--jq', '.login']);

// Every open issue with its parent and assignees, to answer "is this under someone else's work?"
function openTree() {
  const q = `query($after:String){ repository(owner:"${OWNER}", name:"${REPO_NAME}"){ isPrivate issues(states:OPEN, first:100, after:$after){
    pageInfo { hasNextPage endCursor } nodes { number author { login } parent { number } assignees(first:10){ nodes { login } }
      subIssuesSummary { total completed } issueDependenciesSummary { blockedBy } } } } }`;
  const tree = new Map();
  let after = null;
  do {
    const list = ['api', 'graphql', '-f', `query=${q}`];
    if (after) list.push('-f', `after=${after}`);
    const repo = JSON.parse(sh('gh', list)).data.repository, page = repo.issues;
    tree.isPrivate = repo.isPrivate;
    for (const n of page.nodes) tree.set(n.number, { author: n.author?.login ?? null, parent: n.parent?.number ?? null, assignees: n.assignees.nodes.map(a => a.login),
      openSubIssues: (n.subIssuesSummary?.total || 0) - (n.subIssuesSummary?.completed || 0), openBlockers: n.issueDependenciesSummary?.blockedBy || 0 });
    after = page.pageInfo.hasNextPage ? page.pageInfo.endCursor : null;
  } while (after);
  return tree;
}

// Why an issue somebody else opened in this public repo waits for the owner's yes, or null (the
// owner, 2026-12-24). It holds for a named issue too: only `approve` lets one through.
const approvedByOwner = (s, n) => (s?.outsideOk || []).some(a => a.n === n && !a.repo); // another repo's #n is not this one's
const heldBack = (n, tree, s) => outsideWhy({ author: tree.get(n)?.author, owner: OWNER, isPrivate: tree.isPrivate, approved: approvedByOwner(s, n) });

// What strangers have open (in a private repo, only Dependabot): { list: [{ n, kind, who, approved }], prsRead }.
// Numbers and logins only: a title is their text.
function outsideOpen(s, tree) {
  const list = [], add = (kind, n, author) => {
    if (outsideWhy({ author, owner: OWNER, isPrivate: tree.isPrivate })) list.push({ n, kind, who: author || '(deleted account)', approved: approvedByOwner(s, n) });
  };
  for (const n of tree.keys()) add('issue', n, tree.get(n).author);
  try {
    for (const p of JSON.parse(sh('gh', ['pr', 'list', '--repo', REPO, '--state', 'open', '--limit', '100', '--json', 'number,author'], true) || '[]')) add('PR', p.number, p.author?.login);
  } catch { return { list, prsRead: false }; }
  return { list, prsRead: true };
}

// The ones the owner has not said yes to.
function outsideLines(s, tree) {
  const { list, prsRead } = outsideOpen(s, tree);
  const found = list.filter(o => !o.approved).map(o => `${o.kind} #${o.n} by @${o.who}`);
  if (!prsRead) found.push('(open PRs could not be read)');
  return found.length ? [`OUTSIDE, not opened by the owner: ${found.join(' · ')}. Tell the owner about each one not told yet, and leave them all alone (no build, checkout, push, merge or close) until they say yes to that number; then \`sprint.mjs approve <n> --said "<their words>"\`.`] : [];
}

// Why an issue is someone else's or off limits, or null. An issue is off limits when it, or any
// issue above it, is assigned to someone else and not to me, or is on the avoid list.
function offLimits(n, tree, me, avoid, also = [], anyone = false) {
  const ours = new Set([me, ...also]);
  for (let at = n, depth = 0; at && depth < 10; at = tree.get(at)?.parent, depth++) {
    if (avoid.has(at)) return at === n ? 'on the avoid list' : `under #${at} (avoid list)`;
    const who = tree.get(at)?.assignees || [];
    if (!anyone && who.length && !who.some(w => ours.has(w))) return at === n ? `assigned to ${who.join(', ')}` : `under #${at}, assigned to ${who.join(', ')}`;
  }
  return null;
}

// The issue in hand asked again on GitHub (takenAway): null while it is still this sprint's.
function lostSince(n, s) {
  const i = JSON.parse(sh('gh', ['issue', 'view', String(n), '--repo', REPO, '--json', 'state,assignees']));
  return takenAway({ state: i.state, assignees: i.assignees.map(a => a.login), me: whoAmI(), also: s.takeFrom || [] });
}

// On a resume (`next`, `budget`): an issue in progress that was closed or taken since is
// dropped from the sprint, and Claude is told to leave it alone. Never blocks on gh failing.
function dropIfLost(s) {
  if (!s?.current || s.external) return;
  let why = null;
  try { why = lostSince(s.current.n, s); } catch { return; }
  if (!why) return;
  const n = s.current.n;
  s.skipped.push({ n, why: `${why} while the sprint was paused` });
  s.current = null;
  writeState(s);
  console.log(`TAKEN: #${n} is ${why} since this sprint began it. It is not this sprint's any more: do not build, commit or finish it. Work on it not yet committed goes to wip/issue-${n} (git switch -c, commit, switch back); a commit of it already on this branch and not pushed comes off (git branch wip/issue-${n}, then git reset --hard HEAD~1). It is now skipped; carry on with \`sprint.mjs next\`.`);
}

// Each open issue's board column (Todo, In Progress, In Review…). In Review: built and
// pushed, waiting for a merge; In Progress under someone else: they are on it now.
let boardStatusRead = null;
function boardStatus() {
  if (boardStatusRead) return boardStatusRead;
  const q = `query($after:String){ user(login:"${OWNER}"){ projectV2(number:${PROJECT}){ items(first:100, after:$after){
    pageInfo { hasNextPage endCursor } nodes { content { ... on Issue { number state } } fieldValueByName(name:"Status"){ ... on ProjectV2ItemFieldSingleSelectValue { name } } } } } } }`;
  const columns = new Map();
  try {
    let after = null;
    do {
      const list = ['api', 'graphql', '-f', `query=${q}`];
      if (after) list.push('-f', `after=${after}`);
      const items = JSON.parse(sh('gh', list)).data.user.projectV2.items;
      for (const item of items.nodes) if (item.content?.state === 'OPEN' && item.fieldValueByName?.name) columns.set(item.content.number, item.fieldValueByName.name);
      after = items.pageInfo.hasNextPage ? items.pageInfo.endCursor : null;
    } while (after);
  } catch { /* the board is a help here, not a must: without it, nothing is left out */ }
  return (boardStatusRead = columns);
}

// mine: issues already assigned to the person running the sprint. Otherwise also
// unassigned ones (never someone else's). mine with keep-going: theirs first, then,
// once those are done, unassigned ones (maintainer, 2026-11-13).
const mineThenOpen = s => Boolean(s?.mine && s?.keepGoing);
const greedyOn = s => Boolean(s?.keepGoing && s?.greedy !== false);
// { list, left }: what may be taken, best first, and why every other open issue was left.
function candidates(s, mine, tree, avoid) {
  const me = whoAmI();
  const greedy = greedyOn(s);
  // --label <name>: only issues that also carry it. Several --label
  // flags to gh are an AND.
  const only = s?.label ?? opt('label');
  // A greedy sprint looks at every open issue (claude-workflow#3), not only who:claude ones.
  const list = JSON.parse(sh('gh', ['issue', 'list', '--repo', REPO, '--state', 'open', ...(greedy ? [] : ['--label', 'who:claude']), ...(only ? ['--label', only] : []), '--limit', '400',
    '--json', 'number,title,labels,milestone,assignees']));
  const passed = new Set([...(s?.done || []).map(d => d.n), ...(s?.skipped || []).map(d => d.n), ...(s?.handedOff || []).map(d => d.n)]);
  const columns = boardStatus();
  const left = [];
  const out = [];
  for (const i of list) {
    if (passed.has(i.number)) continue;
    // Parents and blocked issues are left out as the board's Ready column leaves them (claude-workflow#19).
    const facts = tree.get(i.number) || {};
    if (heldBack(i.number, tree, s)) { left.push("opened by someone else (waits for the owner's yes)"); continue; }
    const issue = { labels: i.labels.map(l => l.name), assignees: i.assignees.map(a => a.login), openSubIssues: facts.openSubIssues || 0, openBlockers: facts.openBlockers || 0 };
    const t = takeable(issue, columns.get(i.number) ?? null, { me, also: s?.takeFrom || [], mine, keepGoing: Boolean(s?.keepGoing), greedy });
    if (t.tier === null) { left.push(t.why); continue; }
    // Yours and unassigned: never under someone else's parent. Greedy tiers: only the avoid list.
    const off = offLimits(i.number, tree, me, avoid, s?.takeFrom, t.tier >= 2);
    if (off) { left.push(off.replace(/^under #\d+, /, '')); continue; }
    out.push({ ...i, tier: t.tier, key: [t.tier, MILESTONES.indexOf(i.milestone?.title) < 0 ? MILESTONES.length : MILESTONES.indexOf(i.milestone?.title),
      rank(i, 'P', ['0', '1', '2', '3']), rank(i, 'size:', ['S', 'M', 'L']), i.number] });
  }
  out.sort((a, b) => { for (let k = 0; k < a.key.length; k++) if (a.key[k] !== b.key[k]) return a.key[k] - b.key[k]; return 0; });
  return { list: out, left };
}

// --issues 12,34,56: the issues the person named, in their order. A parent becomes its open
// sub-issues. Named issues skip the who:claude/status filters (the person asked for them, Claude
// still judges whether it can do one alone) but never one assigned to someone else.
const parseIssues = text => (text || '').split(/[\s,]+/).map(v => Number(v.replace('#', ''))).filter(Number.isInteger).filter(n => n > 0);

function expandNamed(numbers) {
  const out = [];
  for (const n of numbers) {
    const subs = JSON.parse(sh('gh', ['api', `repos/${REPO}/issues/${n}/sub_issues`, '--jq', '[.[] | select(.state == "open") | .number]']) || '[]');
    out.push(...(subs.length ? subs : [n]));
  }
  return [...new Set(out)];
}

function named(s, queue, tree, avoid) {
  const me = whoAmI();
  const passed = new Set([...(s?.done || []).map(d => d.n), ...(s?.skipped || []).map(d => d.n)]);
  const out = [];
  for (const n of queue.filter(n => !passed.has(n))) {
    if (!tree.has(n)) { console.log(`#${n} (named) is closed: left out`); continue; }
    const why = heldBack(n, tree, s) || offLimits(n, tree, me, avoid);
    if (why) { console.log(`#${n} (named) is ${why}: left out`); continue; }
    const i = JSON.parse(sh('gh', ['issue', 'view', String(n), '--repo', REPO, '--json', 'number,title,labels,milestone,assignees,state']));
    out.push({ ...i, named: true });
  }
  return out;
}

// Records an issue left for a watched session, once, for the PR's "on purpose" section.
function noteWatched(s, w) {
  const before = (s.leftForWatched || []).find(x => x.n === w.n) || {};
  s.leftForWatched = [...(s.leftForWatched || []).filter(x => x.n !== w.n), { ...before, ...Object.fromEntries(Object.entries(w).filter(([, v]) => v != null)) }];
}

// Answers that came after the permission hook stopped waiting (claude-workflow#8).
// Only from people with write access, and not from the sprint's own account
// (Claude can comment by then). An allow remembers the request, takes the issue
// off the skipped lists and its label off, so the picker offers it again.
function lateAnswers(s) {
  const waiting = (s.permissionAsks || []).filter(a => a.status === 'no-answer' && a.target);
  if (!waiting.length) return [];
  const me = whoAmI();
  const said = [];
  const byTarget = new Map();
  for (const a of waiting) {
    const k = a.target.join(' ');
    if (!byTarget.has(k)) {
      try {
        byTarget.set(k, JSON.parse(sh('gh', [a.target[0], 'view', a.target[1], '--repo', REPO, '--json', 'comments'], true)).comments
          .map(c => ({ login: c.author?.login, association: c.authorAssociation, at: c.createdAt, body: c.body })).filter(c => ANSWERERS.has(c.association)));
      } catch { byTarget.set(k, null); }
    }
    const comments = byTarget.get(k);
    if (!comments) continue;
    const got = readAnswer(comments, { id: a.id, askedAt: a.at, notLogin: me });
    if (!got) continue;
    Object.assign(a, { status: got.answer === 'allow' ? 'allowed-late' : 'denied', by: got.by, answeredAt: got.at });
    if (got.answer !== 'allow') { said.push(`${a.id} (#${a.issue}) was denied by @${got.by} after the wait: it stays skipped.`); continue; }
    s.approvals = [...(s.approvals || []), { key: a.key, id: a.id, by: got.by, at: got.at }];
    if (a.issue) {
      s.leftForWatched = (s.leftForWatched || []).filter(w => w.n !== a.issue);
      s.skipped = (s.skipped || []).filter(d => d.n !== a.issue);
      try { sh('gh', ['issue', 'edit', String(a.issue), '--repo', REPO, '--remove-label', WATCHED], true); } catch { /* the picker takes it anyway */ }
    }
    said.push(`LATE ALLOW: ${a.id} allowed by @${got.by}${a.issue ? `; #${a.issue} is back among the candidates` : ''}, and "${a.what}" will now pass without asking.`);
  }
  writeState(s);
  return said;
}

// The checkpoint's CI run, read on the next wake (claude-workflow#12): REST, read-only, and quiet when the
// repo has no CI. A failure is said on every `next` and `budget` until a commit lands after it.
function ciNews(s) {
  const c = s?.ciCheck;
  if (!c || s.external) return;
  let head, runs;
  try { head = sh('git', ['rev-parse', 'HEAD'], true); } catch { return; }
  if (head !== c.sha && c.told) { delete s.ciCheck; writeState(s); return; }
  try { runs = JSON.parse(sh('gh', ['api', `repos/${REPO}/commits/${c.sha}/check-runs?per_page=100`], true)).check_runs; } catch { return; }
  const r = ciResult(runs);
  if (r.state === 'none') { if (Date.now() - Date.parse(c.at) > 30 * 60000) { delete s.ciCheck; writeState(s); } return; }
  console.log(r.line);
  if (r.state === 'failed') { console.log(`Fix it before taking a new issue: on this branch, as its own commit ("CI: <what was wrong>"), then carry on. The PR is #${c.pr}.`); c.told = true; }
  if (r.state === 'passed') delete s.ciCheck;
  writeState(s);
}

// What GitHub has still to be told about a finished issue: the push, its PR line and its In Review move.
// `finish` records it before it starts, so a refusal half way loses nothing (claude-workflow#13).
function land(s, entry) {
  const { note, url, usage: used } = entry.owed;
  let at;
  if (entry.repo) {
    // That repo's branch and PR (#57); this repo's PR then lists it under "In <name>".
    const linked = s.linked[entry.repo];
    const pr = publishLinked(s, entry.repo, true);
    console.log(`pushed ${linked.branch} in ${entry.repo}; ${linked.repo}#${pr} updated`);
    try { const own = publish(s, true); if (own) console.log(`${REPO_NAME} PR #${own} now lists it`); } catch (e) { console.log(`(could not update this repo's PR: ${String(e.message).split('\n')[0]})`); }
    at = `${linked.repo}#${pr}`;
  } else if (s.external) {
    // The commit and its PR are the other repo's (already pushed there, under
    // that repo's own rule); here only the card moves, with the PR's address.
    at = url;
  } else {
    // Straight onto the PR and into In Review (maintainer, 2026-11-13), not at the checkpoint.
    const pr = publish(s, true);
    console.log(`pushed; PR #${pr} updated ("${RUNNING}": CI waits for the checkpoint)`);
    at = `PR #${pr}`;
  }
  if (entry.reviewed) console.log(`#${entry.n}: In Review already (an earlier finish got that far)`);
  else {
    const work = join(sh('git', ['rev-parse', '--show-toplevel']), '.claude', 'skills', `${PREFIX}-issues`, 'work.mjs');
    console.log(sh(process.execPath, [work, 'review', String(entry.n), '--note', `${note}; ${at}${used ? `; ${used}` : ''}`]));
    entry.reviewed = true;
  }
  delete entry.owed;
  writeState(s);
}

/** land(), with a refusal kept for later instead of thrown: true when GitHub has everything. */
function tryLand(s, entry) {
  try { land(s, entry); return true; }
  catch (e) {
    entry.owed.at = new Date().toISOString();
    writeState(s);
    console.log(`OWED: #${entry.n} is committed and recorded, but GitHub did not take the rest (${String(e.stderr || e.message).trim().split('\n')[0]}). The next \`next\`, \`finish\` or \`checkpoint\` picks it up where it stopped; carry on.`);
    return false;
  }
}

// Earlier finishes GitHub had refused, tried again; the first refusal stops it until the next step.
function settleOwed(s) {
  if (!s) return;
  for (const entry of owedReviews(s.done)) { if (!tryLand(s, entry)) break; console.log(`#${entry.n}: caught up on GitHub`); }
}

// The repo's own checks (config CHECKS, claude-workflow#11): what the issue's commit touched decides which run.
// Returns null when they passed, else what to say.
function failedCheck(s, n) {
  const all = config.CHECKS || [];
  if (!all.length) return null;
  const sha = sh('git', ['log', '-1', '--no-merges', '--format=%H']);
  if (s.checked === sha) return null;
  const files = sh('git', ['show', '--name-only', '--format=', sha]).split('\n').filter(Boolean);
  for (const c of checksFor(all, files)) {
    const began = Date.now();
    const r = spawnSync(c.run, { shell: true, cwd: repoRoot(), encoding: 'utf8', timeout: (c.minutes || 10) * 60000, maxBuffer: 64 << 20 });
    const name = c.name || c.run;
    if (r.status !== 0) {
      const said = `${r.stdout || ''}${r.stderr || ''}`.trim().slice(-3000);
      return `#${n}: the check "${name}" ${r.error?.code === 'ETIMEDOUT' ? `did not end in ${c.minutes || 10} min` : 'failed'}, so it is not finished (config.mjs CHECKS):\n${said}\nFix only what failed and put it in the issue's own commit (nothing is pushed yet), then finish again. If the failure is not this issue's: --unchecked "<why>", which goes into the In Review note.`;
    }
    console.log(`check "${name}": passed (${Math.round((Date.now() - began) / 1000)} s)`);
  }
  s.checked = sha;
  writeState(s);
  return null;
}

// ---------- commands ----------
const s = readState();
// While a sprint is on, the machine keeps working with its screens off (keep-awake.mjs).
if (s && !s.ended) ensureKeepAwake(STATE);

// Where a session's wall-clock time went (claude-workflow#2): every gap of
// --min minutes (5) or more in this project's Claude Code transcripts from the
// last --hours (12), with what it waited on, then the gh calls that were slow.
// Tool names, command heads and times only; paste the output on the issue.
if (action === 'stalls') {
  const hours = Number(opt('hours')) || 12, minMinutes = Number(opt('min')) || 5;
  const since = Date.now() - hours * 3600e3;
  const projects = join(process.env.CLAUDE_CONFIG_DIR || join(homedir(), '.claude'), 'projects');
  const slug = sh('git', ['rev-parse', '--show-toplevel']).replace(/[^A-Za-z0-9]/g, '-').toLowerCase();
  let dir = null;
  try { dir = readdirSync(projects).find(d => d.toLowerCase() === slug); } catch {}
  if (!dir) { console.log(`no transcripts for this checkout under ${projects} (looked for ${slug})`); process.exit(1); }
  const files = readdirSync(join(projects, dir)).filter(f => f.endsWith('.jsonl'))
    .map(f => ({ f, at: statSync(join(projects, dir, f)).mtimeMs })).filter(x => x.at >= since).sort((a, b) => a.at - b.at);
  if (!files.length) console.log(`no session in the last ${hours} h`);
  for (const { f } of files) {
    const entries = await transcriptSince(join(projects, dir, f), since);
    const steps = entries.filter(e => e.type === 'user' || e.type === 'assistant');
    if (steps.length < 2) continue;
    const spanMin = (Date.parse(steps.at(-1).timestamp) - Date.parse(steps[0].timestamp)) / 60000;
    const stalls = findStalls(entries, { minMinutes });
    console.log(`== session ${f.slice(0, 8)}: ${steps.length} steps, ${new Date(steps[0].timestamp).toLocaleString()} to ${new Date(steps.at(-1).timestamp).toLocaleTimeString()}`);
    for (const g of stalls) console.log(`${new Date(g.at).toLocaleTimeString()}  ${String(g.minutes).padStart(4)} min  ${g.cause.padEnd(5)}  ${g.what}`);
    for (const l of stallSummary(stalls, Math.round(spanMin))) console.log(l);
  }
  const GH_LOG = join(DIR, 'gh-slow.log');
  let slow = [];
  try { slow = readFileSync(GH_LOG, 'utf8').split('\n').filter(l => l && Date.parse(l.split(' ')[0]) >= since); } catch {}
  console.log(slow.length ? `== gh calls over 5 s (${slow.length}):\n${slow.slice(-40).join('\n')}` : '== no gh call over 5 s logged');
  process.exit(0);
}

if (action === 'budget') {
  if (flag('hook')) {
    // PostToolUse hook: quiet and quick unless a sprint is running and it is time to stop.
    // A sprint that died without `end` must not leave the small compaction window behind.
    if (!s) { try { readFileSync(RESTORE); restoreCompactWindow(); } catch {} process.exit(0); }
    // A permission question still open on the PR, and this is the request it asked about: it was answered in
    // the terminal. The waiting hook reads this and closes the question (claude-workflow#32).
    if ((s.permissionAsks || []).some(a => a.status === 'waiting') && !process.stdin.isTTY) {
      try {
        const ran = JSON.parse(readFileSync(0, 'utf8'));
        const root = sh('git', ['-C', fileURLToPath(new URL('.', import.meta.url)), 'rev-parse', '--show-toplevel'], true);
        for (const id of ranInTerminal(s.permissionAsks, requestKey(ran.tool_name, ran.tool_input || {}, root))) writeFileSync(join(DIR, ranFile(id)), '');
      } catch { /* the question then waits its time out, as before */ }
    }
    if (s.windDown && !s.windDown.told) {
      // Said once, the moment Claude next uses a tool; `next` and `begin` hold the line after that.
      s.windDown.told = new Date().toISOString();
      writeState(s);
      const what = s.current
        ? `WIND DOWN (asked by the person): start no new issue. Finish #${s.current.n} properly (its checks, commit, sprint.mjs finish), then checkpoint (SKILL.md, "Checkpoint").`
        : 'WIND DOWN (asked by the person): start no new issue. Nothing is in progress, so checkpoint now (SKILL.md, "Checkpoint").';
      process.stdout.write(JSON.stringify({ hookSpecificOutput: { hookEventName: 'PostToolUse', additionalContext: `[${PREFIX}-sprint] ${what}` } }));
      process.exit(0);
    }
    if (s.bodyOwed && s.pr && !s.external && bodyDue(s.bodyAt)) {
      try { writeBody(s, s.pr, !s.pausedAt); } catch { s.bodyAt = new Date().toISOString(); writeState(s); } // the next finish writes it
    }
    const u = await usage(120);
    const j = judged(u, s);
    if (j.verdict === 'GO') process.exit(0);
    const last = s.lastWarned || {};
    const again = j.verdict === 'STOP' ? 2 : 15; // minutes between reminders
    if (last.verdict === j.verdict && Date.now() - Date.parse(last.at) < again * 60000) process.exit(0);
    s.lastWarned = { verdict: j.verdict, at: new Date().toISOString() };
    record(s, u, `hook ${j.verdict}`);
    writeState(s);
    const what = j.verdict === 'STOP'
      ? `STOP: checkpoint NOW (${PREFIX}-sprint SKILL.md, "Checkpoint"): unfinished work to a wip/ branch, merge main, sprint.mjs checkpoint, issue notes. Start nothing else.`
      : j.verdict === 'SMALL'
        ? 'SMALL: carry on with the current issue; a new one only if it is size:S.'
      : j.verdict === 'WRAP'
        ? 'WRAP: start no new issue. Finish the current one only if it is a step or two away, otherwise checkpoint now.'
        : 'UNKNOWN: usage cannot be read. Finish the current issue, then checkpoint.';
    process.stdout.write(JSON.stringify({ hookSpecificOutput: { hookEventName: 'PostToolUse', additionalContext: `[${PREFIX}-sprint] ${what} (${j.line}${shared(u) ? `; ${shared(u)}` : ''})` } }));
    process.exit(0);
  }
  const u = await usage(30);
  const j = judged(u, s);
  if (s) { record(s, u, 'budget'); writeState(s); }
  dropIfLost(s);
  ciNews(s);
  await cacheNews(s);
  console.log(j.line);
  if (s && shared(u)) console.log(shared(u));
  if (j.verdict !== 'GO' && j.verdict !== 'SMALL' && j.resumeInSeconds !== null) {
    console.log(`the ${j.binding} limit resets in ${Math.round(j.resumeInSeconds / 60)} min (resumeInSeconds=${j.resumeInSeconds})`);
    const delay = Math.max(60, Math.min(CACHE_WAIT, j.resumeInSeconds));
    if (s && !s.loop) console.log(NO_LOOP);
    else if (s) console.log(`WAKE: run \`sprint.mjs wake ${delay}\`, then ScheduleWakeup delaySeconds=${delay} (the PR then names the next wake-up)`);
  }
  // A keep-going wake that only reads the budget still sees the Inbox (PTrainr, 2026-11-16).
  console.log(inboxLine('Do the Inbox pass before taking an issue (unless STOP).'));
  process.exit(0);
}

// ---------- the status line (statusLine in .claude/settings.json) ----------
// Claude Code runs this on every refresh with a JSON description of the session
// on stdin, including rate_limits.five_hour / seven_day { used_percentage,
// resets_at }. It saves those for usage() and prints one short line. Quick and
// quiet: anything missing just prints less.
if (action === 'statusline') {
  let input = '';
  for await (const chunk of process.stdin) input += chunk;
  let limits = null;
  let model = null;
  try { const parsed = JSON.parse(input); limits = parsed.rate_limits || null; model = parsed.model || null; } catch {}
  if (model && (model.id || model.display_name)) {
    try {
      mkdirSync(DIR, { recursive: true });
      writeFileSync(MODEL, JSON.stringify({ at: Date.now(), id: model.id || null, name: model.display_name || null }));
    } catch {}
  }
  const pct = v => (typeof v === 'number' && Number.isFinite(v) ? Math.round(v) : null);
  const when = v => (v == null ? null : typeof v === 'number' ? new Date(v < 1e12 ? v * 1000 : v).toISOString() : String(v));
  const session = pct(limits?.five_hour?.used_percentage), weekly = pct(limits?.seven_day?.used_percentage);
  if (session !== null || weekly !== null) {
    try {
      mkdirSync(DIR, { recursive: true });
      writeFileSync(STATUS, JSON.stringify({ at: Date.now(), source: 'status line', session, sessionResets: when(limits?.five_hour?.resets_at), weekly, weeklyResets: when(limits?.seven_day?.resets_at) }));
    } catch {}
  }
  const parts = [];
  if (session !== null) parts.push(`5h ${session}%`);
  if (weekly !== null) parts.push(`week ${weekly}%`);
  if (s) parts.push(`sprint${s.current ? ` #${s.current.n}` : ''} · ${s.done.length} done${atWork() ? ` · ${atWork()} other${atWork() === 1 ? '' : 's'} working` : ''}`);
  // Both PRs when a linked repo has one (#57): "PR #51 + ai-job-search #3".
  if (s?.pr || Object.values(s?.linked || {}).some(l => l.pr)) {
    parts.push([s.pr ? `PR #${s.pr}` : '', ...Object.entries(s.linked || {}).filter(([, l]) => l.pr).map(([name, l]) => `${name} #${l.pr}`)].filter(Boolean).join(' + '));
  }
  process.stdout.write(parts.join(' · ') || NAME);
  process.exit(0);
}

// ---------- the compaction window: only during a sprint ----------
// start sets autoCompactWindow in this machine's .claude/settings.local.json (gitignored, read live
// by Claude Code); end puts back what was there. RESTORE survives the sprint's state expiring, and
// the PostToolUse hook restores it if a sprint died without `end`.
function localSettings() { return join(sh('git', ['rev-parse', '--show-toplevel']), '.claude', 'settings.local.json'); }

function setCompactWindow(tokens) {
  const file = localSettings();
  let settings = {};
  try { settings = JSON.parse(readFileSync(file, 'utf8')); } catch (e) { if (e.code !== 'ENOENT') throw new Error(`${file} is not valid JSON; not touching it`); }
  let restore = null;
  try { restore = JSON.parse(readFileSync(RESTORE, 'utf8')); } catch {}
  if (!restore) {
    restore = { file, had: 'autoCompactWindow' in settings, value: settings.autoCompactWindow ?? null };
    mkdirSync(DIR, { recursive: true });
    writeFileSync(RESTORE, JSON.stringify(restore));
  }
  settings.autoCompactWindow = tokens;
  writeFileSync(file, `${JSON.stringify(settings, null, 2)}\n`);
}

function restoreCompactWindow() {
  let restore;
  try { restore = JSON.parse(readFileSync(RESTORE, 'utf8')); } catch { return false; }
  try {
    const settings = JSON.parse(readFileSync(restore.file, 'utf8'));
    if (restore.had) settings.autoCompactWindow = restore.value; else delete settings.autoCompactWindow;
    writeFileSync(restore.file, `${JSON.stringify(settings, null, 2)}\n`);
  } catch {}
  rmSync(RESTORE, { force: true });
  return true;
}

if (action === 'compact-window') {
  const v = args[1];
  if (v === 'off') { console.log(restoreCompactWindow() ? 'auto-compact window put back as it was' : 'nothing to put back'); process.exit(0); }
  const tokens = Number(v);
  if (!(tokens >= 100000 && tokens <= 1000000)) { console.log('usage: sprint.mjs compact-window <100000-1000000> | off'); process.exit(1); }
  setCompactWindow(tokens);
  console.log(`auto-compact at ~${tokens / 1000}k tokens until the sprint ends`);
  process.exit(0);
}

// ---------- compaction (hooks; both silent unless a sprint is on) ----------
// PreCompact: what the hook prints is added to the summary's instructions (never exit 2: that
// would block the compaction and the context would overflow instead).
if (action === 'precompact') {
  if (!s) process.exit(0);
  s.compactions = [...(s.compactions || []), new Date().toISOString()].slice(-50);
  writeState(s);
  console.log([
    `A /${PREFIX}-sprint is running. In the summary, keep exactly:`,
    `- the sprint: branch ${s.branch}; issues done ${s.done.map(d => `#${d.n}`).join(' ') || 'none'}; skipped ${s.skipped.map(d => `#${d.n}`).join(' ') || 'none'}${s.queue?.length ? `; named first ${s.queue.map(n => `#${n}`).join(' ')}${s.only ? ' (only these)' : ''}` : ''}${s.mine ? '; --mine' : ''}${s.takeFrom?.length ? `; also taking ${s.takeFrom.join(', ')}'s issues` : ''}${s.keepGoing ? '; keep going' : ''}${s.loop ? '; under /loop (it waits out resets)' : '; not under /loop (it ends at the limit, no ScheduleWakeup)'}`,
    `- the issue in progress${s.current ? ` (#${s.current.n})` : ''}: which of its boxes are done, every file changed and why, what was tried and failed, the checks still to run, and the next step`,
    '- any decision or instruction the person gave during the sprint, word for word',
    'Drop: tool output and file contents from issues already committed, and budget readings (sprint.mjs status has them).',
  ].join('\n'));
  process.exit(0);
}

// SessionStart with source "compact": put the sprint back in front of Claude.
if (action === 'aftercompact') {
  if (!s) process.exit(0);
  const context = [
    `[${PREFIX}-sprint] The conversation was just compacted in the middle of a sprint on ${s.branch}. Before anything else:`,
    `1. Re-read .claude/skills/${PREFIX}-sprint/SKILL.md (the loop, the checkpoint, what the sprint may and may not do).`,
    `2. Run \`node .claude/skills/${PREFIX}-sprint/sprint.mjs status\` and \`sprint.mjs budget\`, then \`git status\` and \`git diff --stat\` to see the work in progress.`,
    s.current ? `3. Issue #${s.current.n} is in progress: \`node .claude/skills/${PREFIX}-issues/work.mjs read ${s.current.n}\` (its ticked boxes say what landed), then carry on from the summary's next step.` : '3. No issue is in progress: carry on with `sprint.mjs next`.',
  ].join('\n');
  process.stdout.write(JSON.stringify({ hookSpecificOutput: { hookEventName: 'SessionStart', additionalContext: context } }));
  process.exit(0);
}

// `lines [--model <id>]`: the lines `start` would choose now, and why. Changes nothing.
if (action === 'sizes') {
  // The measured cost of each size, from the board's "Usage %" (#49), and issues whose label looks wrong.
  const rows = boardUsage(true);
  const averages = sizeAverages(rows);
  const measured = rows.filter(r => r.usage !== null).length;
  if (!measured) { console.log(`No issue has a ${USAGE_FIELD} yet: \`finish\` sets it for each issue a sprint finishes.`); process.exit(0); }
  console.log(`${measured} issue${measured === 1 ? '' : 's'} measured (${USAGE_FIELD}: the 5-hour window an issue used):`);
  for (const size of ['XS', 'S', 'M', 'L', 'XL']) {
    const a = averages[size];
    if (a) console.log(`  size:${size}  ${a.avg}% on average over ${a.n}${a.n >= MEASURED_AFTER ? '' : ` (next uses it from ${MEASURED_AFTER})`}`);
  }
  const odd = misSized(rows, averages);
  for (const o of odd) console.log(`  #${o.n} is size:${o.size} but used ${o.usage}%, nearer size:${o.looks}'s average`);
  if (!odd.length) console.log('  no size label looks wrong yet (needs two sizes with 3+ measured each)');
  process.exit(0);
}

if (action === 'lines') {
  const d = defaultLines(opt('model') ? { id: opt('model'), name: null } : sessionModel());
  console.log(`5-hour: size:L up to ${largeSessionAt()}%, small issues only from ${d.smallAt}%, no new issue from ${d.newAt}%, checkpoint at ${d.stopAt}% · weekly: size:L under ${LARGE_WEEKLY_UNDER}%, no new issue from ${DEFAULT_WEEKLY_NEW_AT}%, checkpoint at ${DEFAULT_WEEKLY_STOP_AT}%: ${d.why}`);
  process.exit(0);
}

// Brings origin/main into the sprint branch; a conflict is undone and named, never left half merged.
function mergeMain(branch) {
  try { sh('git', ['merge', '--no-edit', 'origin/main'], true); return; }
  catch (e) {
    let files = [];
    try { files = sh('git', ['diff', '--name-only', '--diff-filter=U'], true).split('\n').filter(Boolean); } catch { /* no merge got that far */ }
    const side = k => { try { return sh('git', ['show', `:${k}:${LOCK_FILE}`], true); } catch { return null; } };
    const ours = side(2), theirs = side(3);
    const plan = conflictPlan(files, { ours, theirs, prefix: PREFIX,
      synced: [ours, theirs].flatMap(t => { try { return Object.keys(JSON.parse(t).files || {}); } catch { return []; } }) });
    if (plan.take) {
      // Both sides synced the library; the newer sync's lock is the right one (claude-workflow#16).
      try {
        sh('git', ['checkout', `--${plan.take}`, '--', LOCK_FILE], true);
        sh('git', ['add', LOCK_FILE], true);
        sh('git', ['commit', '--no-edit'], true);
        console.log(`${branch}: origin/main merged; only ${LOCK_FILE} conflicted, and the newer one (${plan.take === 'ours' ? 'this branch\'s' : 'main\'s'}) was kept`);
        return;
      } catch { plan.say = `merging origin/main conflicts in ${LOCK_FILE}. The merge was undone; nothing changed. Run git merge origin/main, keep the newer lock, commit, then start again.`; }
    }
    try { sh('git', ['merge', '--abort'], true); } catch { /* it never started */ }
    console.log(`${branch}: ${files.length ? plan.say : `git merge origin/main failed (${String(e.stderr || e.message).trim().split('\n')[0]}); nothing was merged.`}`);
    process.exit(2);
  }
}

// The person's open sprint PR to carry on (claude-workflow#14), or null.
function findOpenSprint() {
  try {
    const mine = JSON.parse(sh('gh', ['pr', 'list', '--repo', REPO, '--author', '@me', '--state', 'open', '--json', 'number,headRefName,body,updatedAt', '--limit', '30']));
    return resumableSprint(mine);
  } catch (e) { console.log(`(could not look for an open sprint PR: ${String(e.message).split('\n')[0]}; starting a new sprint)`); return null; }
}

if (action === 'start') {
  if (s) {
    console.log(`A sprint is already on: ${s.branch}, started ${s.startedAt}. Carry on with it, or run "end" first.`);
    // A new command is the person starting work again (claude-workflow#33).
    if (s.windDown) { delete s.windDown; writeState(s); console.log('The wind-down is over: this command starts work again. (If this was a ScheduleWakeup firing and not a message the person typed, run `wind-down` to put it back.)'); }
    // Each command decides it afresh: a paused /loop sprint picked up by a plain command stops looping, and the other way about.
    if (Boolean(s.loop) !== flag('loop')) {
      s.loop = flag('loop');
      delete s.nextWake;
      writeState(s);
      console.log(s.loop ? 'It now waits out resets (--loop).' : 'It no longer loops: this command did not start with /loop, so it ends at the limit or when nothing is left. (If this was a ScheduleWakeup firing and not a message the person typed, run `start --loop` to put it back.)');
    }
    process.exit(1);
  }
  const dirty = sh('git', ['status', '--porcelain']);
  if (dirty) { console.log(`The working tree has changes; a sprint starts clean so its PR holds only its own work:\n${dirty}`); process.exit(2); }
  // The lines: a named flag wins; the rest follow the session's model (#82).
  const chosen = defaultLines(sessionModel());
  const newAt = Number(opt('new-at') ?? chosen.newAt), stopAt = Number(opt('stop-at') ?? chosen.stopAt);
  const smallAt = Math.min(Number(opt('small-at') ?? chosen.smallAt), newAt);
  // Started during the holiday offer: the lines it goes back to when that ends, a named flag still winning.
  const afterBoost = chosen.afterBoost && { smallAt: Number(opt('small-at') ?? chosen.afterBoost.smallAt), newAt: Number(opt('new-at') ?? chosen.afterBoost.newAt), stopAt: Number(opt('stop-at') ?? chosen.afterBoost.stopAt) };
  const weeklyNewAt = Number(opt('weekly-new-at') ?? DEFAULT_WEEKLY_NEW_AT), weeklyStopAt = Number(opt('weekly-stop-at') ?? DEFAULT_WEEKLY_STOP_AT);
  if (!(smallAt > 0 && newAt > 0 && stopAt > newAt && stopAt <= 100)) { console.log('need 0 < --small-at <= --new-at < --stop-at <= 100'); process.exit(1); }
  if (!(weeklyNewAt > 0 && weeklyStopAt > weeklyNewAt && weeklyStopAt <= 100)) { console.log('need 0 < --weekly-new-at < --weekly-stop-at <= 100'); process.exit(1); }
  const named = ['small-at', 'new-at', 'stop-at', 'weekly-new-at', 'weekly-stop-at'].filter(k => opt(k) != null);
  console.log(`lines: 5-hour: small issues only from ${smallAt}%, no new issue from ${newAt}%, checkpoint at ${stopAt}% · weekly: size:L under ${LARGE_WEEKLY_UNDER}%, no new issue from ${weeklyNewAt}%, checkpoint at ${weeklyStopAt}% (${named.length === 5 ? 'all named' : `${chosen.why}${named.length ? `; --${named.join(', --')} named` : ''}`})`);
  const u = await usage(30);
  const j = judged(u, { smallAt, newAt, stopAt, weeklyNewAt, weeklyStopAt });
  console.log(j.line);
  if (shared(u)) console.log(shared(u));
  if (j.verdict !== 'GO' && j.verdict !== 'SMALL') { console.log('Not enough room to start a sprint now.'); process.exit(3); }
  let branch, resumed = null;
  // --external <path>: the issues' work lands in ANOTHER repo's checkout (the
  // showcase site, TC6IDM.github.io: its own rules, its own fable/* branch and
  // PR). This repo's branch is left exactly where it is and gets no commits;
  // the sprint still does the queue, the budget, the board and the notes.
  const external = opt('external') ? resolve(opt('external')) : null;
  if (external) {
    try { sh('git', ['-C', external, 'rev-parse', '--show-toplevel']); }
    catch { console.log(`--external ${external} is not a git checkout`); process.exit(1); }
    branch = sh('git', ['branch', '--show-current']);
  } else if (flag('here')) {
    sh('git', ['fetch', 'origin', 'main']);
    // --here: carry on an earlier sprint's branch and its open PR (the person
    // chose it), with main brought in first. Only a sprint/ branch.
    branch = sh('git', ['branch', '--show-current']);
    if (!branch.startsWith('sprint/')) { console.log(`--here needs a sprint/ branch; this is ${branch || 'no branch'}`); process.exit(1); }
    mergeMain(branch);
    if (!flag('new')) {
      try {
        const open = JSON.parse(sh('gh', ['pr', 'list', '--repo', REPO, '--head', branch, '--state', 'open', '--json', 'number,headRefName,body,updatedAt', '--limit', '5']));
        resumed = resumableSprint(open);
      } catch { console.log('(could not read the branch\'s PR; starting a fresh record on it)'); }
    }
  } else if (!flag('new') && (resumed = findOpenSprint())) {
    // The PR is the sprint (claude-workflow#14, #15): the person's latest open sprint PR is carried on, ended or not.
    branch = resumed.headRefName;
    sh('git', ['fetch', 'origin', branch]);
    if (branchExists('.', branch)) {
      sh('git', ['switch', branch]);
      try { sh('git', ['merge', '--ff-only', `origin/${branch}`], true); }
      catch { console.log(`(the local ${branch} has commits origin lacks, or the other way about; left as it is)`); }
    } else sh('git', ['switch', '-c', branch, '--track', `origin/${branch}`]);
    sh('git', ['fetch', 'origin', 'main']);
    mergeMain(branch);
  } else {
    sh('git', ['fetch', 'origin', 'main']);
    const stamp = new Date().toISOString().slice(0, 16).replace('T', '-').replace(':', '');
    branch = `sprint/${stamp}`;
    sh('git', ['switch', '-c', branch, 'origin/main']);
  }
  // Cards a merge closed since the last tidy leave the board before the sprint adds its own.
  try { sh(process.execPath, [join(sh('git', ['rev-parse', '--show-toplevel']), '.claude', 'skills', `${PREFIX}-issues`, 'work.mjs'), 'tidy'], true); }
  catch { console.log('(work.mjs tidy failed; the board may still show done cards)'); }
  const queue = expandNamed(parseIssues(opt('issues')));
  if (flag('only') && !queue.length) { console.log('--only needs --issues'); process.exit(1); }
  const avoid = parseIssues(opt('avoid'));
  let state = { startedAt: new Date().toISOString(), branch, smallAt, newAt, stopAt, ...(afterBoost ? { afterBoost } : {}), weeklyNewAt, weeklyStopAt, keepGoing: flag('keep-going'), loop: flag('loop'), greedy: !flag('no-greedy'), mine: flag('mine'), label: opt('label') || null, external, queue, only: flag('only'), avoid, done: [], skipped: [], current: null, readings: [] };
  record(state, u, 'start');
  if (resumed) {
    state = resumeState(resumed.record, state, resumed.number);
    console.log(`carrying on the sprint of PR #${resumed.number} (started ${new Date(state.startedAt).toLocaleString()}): ${state.done.length} done, ${state.skipped.length} passed over, ${(state.questions || []).length} questions; start --new for a fresh sprint and PR`);
  }
  writeState(state);
  // The linked repos' worktrees (#57); an --external sprint works one other checkout by hand instead.
  if (!external) { try { for (const line of linkRepos(state)) console.log(`linked ${line}`); } catch (e) { console.log(`(linking the other repos failed: ${e.message}; sprint.mjs link retries)`); } }
  // Only when asked: --autocompact [tokens] (default 200000). Without it compaction is untouched.
  if (flag('autocompact')) {
    const given = Number(opt('autocompact'));
    const tokens = Number.isFinite(given) && given > 0 ? given : 200000;
    if (!(tokens >= 100000 && tokens <= 1000000)) console.log('--autocompact takes 100000 to 1000000 tokens; compaction stays at its usual point');
    else {
      // Claude Code reads the window once, when a session starts (2.1.322: the
      // session's launch options), so the settings file only reaches the next
      // session. This one changes with /autocompact, which only the person can type.
      try {
        setCompactWindow(tokens);
        console.log(`auto-compact at ~${tokens / 1000}k tokens for the next session until the sprint ends.`);
        console.log(`THIS session: ask the person to type  /autocompact ${tokens}  now (it applies at once and is saved in their settings; /autocompact auto puts it back after the sprint).`);
      }
      catch (e) { console.log(`could not set the auto-compact window (${e.message}); compaction stays at its usual point`); }
    }
  }
  console.log(`sprint on${resumed ? ' again' : ''}: ${external ? `work lands in ${external} (this repo stays on ${branch}, no commits here)` : `branch ${branch} from origin/main`}${queue.length ? `, first ${queue.map(n => `#${n}`).join(' ')}${state.only ? ' and nothing else' : ''}` : ''}${state.mine ? ', only issues assigned to you' : ''}${state.label ? `, only issues labelled ${state.label}` : ''}${state.keepGoing ? ', keep going (everything it can take)' : ''}${state.loop ? ', looping: waits out resets' : ', no loop: ends at the limit or when nothing is left'}`);
  console.log(inboxLine('Do the Inbox pass before the first issue.'));
  process.exit(0);
}

if (!s && action !== 'next') { console.log('No sprint is running (start one with: sprint.mjs start).'); process.exit(1); }

if (action === 'wind-down') {
  if (flag('undo')) { delete s.windDown; writeState(s); console.log('wind-down cancelled: the sprint carries on taking issues'); process.exit(0); }
  s.windDown = { at: new Date().toISOString() };
  writeState(s);
  console.log(`winding down: no new issue${s.current ? `; #${s.current.n} is finished and committed first` : ''}, then the checkpoint (push, PR, issue notes).`);
  if (s.loop) console.log('Started with /loop: after the checkpoint it keeps waking, starting nothing new, until the person says stop or end.');
  console.log('Claude hears it on its next step (the PostToolUse hook). `sprint.mjs wind-down --undo` carries on instead.');
  process.exit(0);
}

// This checkout's Claude Code transcripts' folder, or null.
function transcriptDir() {
  const projects = join(process.env.CLAUDE_CONFIG_DIR || join(homedir(), '.claude'), 'projects');
  const slug = sh('git', ['rev-parse', '--show-toplevel']).replace(/[^A-Za-z0-9]/g, '-').toLowerCase();
  try { const dir = readdirSync(projects).find(d => d.toLowerCase() === slug); return dir ? join(projects, dir) : null; } catch { return null; }
}

// Once after each wake: was the prompt cache still warm? From the newest transcript, this session's own
// (claude-workflow#34). A nicety: nothing here ever stops the sprint.
async function cacheNews(s) {
  if (!s?.loop || !s.nextWake || Date.parse(s.nextWake) > Date.now() || s.cacheSaid === s.nextWake) return;
  s.cacheSaid = s.nextWake;
  writeState(s);
  try {
    const dir = transcriptDir();
    if (!dir) return;
    const newest = readdirSync(dir).filter(f => f.endsWith('.jsonl')).map(f => ({ f, at: statSync(join(dir, f)).mtimeMs })).sort((a, b) => b.at - a.at)[0];
    if (!newest) return;
    const line = cacheLine(cacheReturn(await transcriptSince(join(dir, newest.f), Date.now() - 6 * 3600e3)));
    if (line) console.log(line);
  } catch { /* no transcript to read: say nothing */ }
}

// What to take next. `next` prints it, and so do `finish`, `skip` and `handoff` at their end, so
// the loop goes from one issue to the next without a turn of its own for `next` (each turn
// re-reads the whole conversation, the largest cost of a long sprint).
async function listNext(s) {
  await cacheNews(s);
  if (s?.windDown) {
    for (const line of windDownLines(s)) console.log(line);
    return;
  }
  dropIfLost(s);
  ciNews(s);
  settleOwed(s);
  const u = await usage(30);
  const j = judged(u, s);
  const mine = Boolean(s?.mine || flag('mine'));
  const queue = s ? s.queue || [] : expandNamed(parseIssues(opt('issues')));
  const only = s ? s.only : flag('only');
  const avoid = new Set(s ? s.avoid || [] : parseIssues(opt('avoid')));
  const tree = openTree();
  const first = named(s, queue, tree, avoid);
  const firstSet = new Set(first.map(i => i.number));
  // Late answers to the permission hook's questions (claude-workflow#8): an "allow P<n>"
  // after the wait puts the skipped issue back, and the same request then passes without asking.
  if (s && !s.external) for (const line of lateAnswers(s)) console.log(line);
  const found = only ? { list: [], left: [] } : candidates(s, mine, tree, avoid);
  const rest = found.list.filter(i => !firstSet.has(i.number));
  if (avoid.size) console.log(`avoiding ${[...avoid].map(n => `#${n}`).join(' ')} and everything under them`);
  const small = i => i.labels.some(l => l.name === 'size:S' || l.name === 'size:XS');
  const large = largeAllowed(u, s, false, Date.now(), atWork());
  const held = heldByOthers(others(), u.error ? null : u.session), left = j.room === null ? null : Math.max(0, j.room - held);
  const list = [...first, ...rest].filter(i => j.verdict !== 'SMALL' || small(i)).filter(i => large.ok || !isLarge(i.labels)).slice(0, Number(opt('limit') || 8));
  const cost = averageCost(s);
  console.log(j.line);
  if (shared(u)) console.log(shared(u));
  // Every pass of the loop starts with the Inbox (the owner, 2026-11-17): a
  // comment waiting there becomes issues before anything is chosen.
  const inbox = inboxLine('Log them first (inbox.mjs pending), then run next again.');
  console.log(inbox);
  for (const line of outsideLines(s, tree)) console.log(line);
  // Answers to the last checkpoint's questions: the comments under
  // that post on the sprint's PR are the maintainer's decisions. Act on each
  // (unskip and build, or record it on its issue) and say so in the next finish note.
  if (s && !s.external) {
    try {
      // The PR in hand, and any earlier one of this sprint that still holds an unanswered question (claude-workflow#10).
      const threads = answerPrs(s.questions, s.pr ?? openPr(s.branch)?.number ?? null);
      const seenBefore = s.answersSeen ?? null;
      for (const at of threads) {
        const comments = JSON.parse(sh('gh', ['pr', 'view', String(at), '--repo', REPO, '--json', 'comments'], true)).comments
          .map(c => ({ author: c.author?.login, association: c.authorAssociation, at: c.createdAt, body: c.body, url: c.url }));
        const answers = answersSince(comments, seenBefore);
        if (answers.length) {
          console.log(`ANSWERS on PR #${at} to the checkpoint's questions: act on them before choosing (unskip, build, or note them on the issue):`);
          for (const a of answers) console.log(`  ${a.author} (${new Date(a.at).toLocaleString()}): ${a.body.trim().replace(/\s+/g, ' ').slice(0, 600)}  ${a.url}`);
          s.answersSeen = [s.answersSeen, answers.at(-1).at].filter(Boolean).sort().at(-1);
          writeState(s);
        }
      }
    } catch { console.log('(the PR\'s comments could not be read; look for answers with work.mjs read <PR>)'); }
  }
  console.log([queue.length ? `named first: ${queue.map(n => `#${n}`).join(' ')}${only ? ' (only these)' : ''}` : '',
    only ? '' : greedyOn(s) ? 'then yours, unassigned ones, other developers\' who:claude ones, then Claude\'s part of the shared and the owner\'s issues (keep going; never one In Progress under someone else)'
      : mine ? (mineThenOpen(s) ? 'then issues assigned to you, then unassigned ones (never anyone else\'s)' : 'then only issues assigned to you') : 'then issues assigned to you and unassigned ones (never anyone else\'s)'].filter(Boolean).join('; '));
  if (j.used !== null) console.log(`room before checkpoint: ${j.room}%${held ? ` (${left}% once the other sprints' issues in hand are counted)` : ''} · an issue has cost ${cost ? `${cost}% on average this sprint` : `~${DEFAULT_ISSUE_COST}% (a guess until one is measured)`}`);
  // What each size costs, measured on the board across sprints (#49); a guess until MEASURED_AFTER of a size.
  let averages = {};
  try { averages = sizeAverages(boardUsage()); } catch { /* the board is a nicety here; the list still prints */ }
  const measured = Object.entries(averages).map(([k, v]) => `${k} ${v.avg}% (${v.n})`);
  if (measured.length) console.log(`measured per size on the board: ${measured.join(' · ')}; a size's own average counts from ${MEASURED_AFTER} issues`);
  const sizeLabel = i => i.labels.map(l => l.name).find(n => n.startsWith('size:'));
  const fits = i => { const e = expectedCost(sizeLabel(i), averages, cost); return { ...e, ok: j.used === null || e.cost <= left }; };
  if (j.verdict === 'GO') console.log(large.ok ? `${large.why}; work it in steps, wip/issue-N at each pause.` : `${large.why}: large issues are left out of this list.`);
  if (j.verdict === 'SMALL') console.log(`Past ${j.smallAt}% of the 5-hour window: size:S issues only.`);
  else if (j.verdict !== 'GO') console.log('Not GO: start no new issue.');
  for (const i of list) {
    const labels = i.labels.map(l => l.name).filter(n => /^(P\d|size:|platform:|type:)/.test(n)).join(' ');
    const f = fits(i);
    console.log(`#${i.number}  ${i.title}${i.named ? '  [named]' : ''}${i.tier >= 2 ? `  [${TIERS[i.tier]}]` : ''}\n        ${labels} · ${i.milestone?.title || 'no milestone'} · ~${f.cost}%${f.measured ? ' (measured)' : ''}${f.ok ? '' : ` · does not fit the ${left}% left`}`);
  }
  // Done only when nothing on the board can be worked on (the owner, 2026-11-22).
  if (!list.length) console.log(rest.length || first.length ? 'Nothing that fits the room left now.' : nothingLeft(found.left));
  // The PR's status line says "work done" at the checkpoint when nothing was left (not when only room ran out).
  if (s && !list.length && !rest.length && !first.length && j.verdict === 'GO') {
    s.nothingLeftAt = new Date().toISOString();
    // Looks in a row that found nothing new: the wait grows, it never ends by itself (claude-workflow#11).
    s.dry = inbox.startsWith('INBOX:') ? 0 : (s.dry || 0) + 1;
    writeState(s);
    if (!s.loop) console.log(NO_LOOP);
    else console.log(`WAKE: run \`sprint.mjs wake ${dryWake(s.dry)}\`, then ScheduleWakeup delaySeconds=${dryWake(s.dry)}${s.dry >= DRY_AFTER ? ` (nothing new in ${s.dry} looks in a row, so it waits longer)` : ''}`);
  } else if (s?.dry && list.length) { delete s.dry; writeState(s); }
}
if (action === 'next') {
  await listNext(s);
  process.exit(0);
}

// `handoff N --why "…"` (claude-workflow#3): Claude's part of a shared or owner's issue is
// done and the rest needs a person. Pushes what was committed for it (no Fixes line: it stays
// open), labels it so no sprint takes it again, comments, card to Awaiting decision or Todo.
if (action === 'handoff') {
  const n = Number(String(args[1] || '').replace('#', ''));
  const why = opt('why');
  if (!s || !Number.isInteger(n) || !why) { console.log('usage (during a sprint): sprint.mjs handoff <issue> --why "<what is built; what is left, for whom>"'); process.exit(1); }
  const dirty = sh('git', ['status', '--porcelain']);
  if (dirty) { console.log(`Uncommitted changes: commit what was built for #${n} as "<title> (#${n})" (or stash what should not land), then hand off.\n${dirty}`); process.exit(2); }
  let title = null;
  try { title = sh('gh', ['issue', 'view', String(n), '--repo', REPO, '--json', 'title', '--jq', '.title']); } catch {}
  const committed = new RegExp(`#${n}\\b`).test(sh('git', ['log', '-1', '--no-merges', '--format=%s']));
  s.handedOff = [...(s.handedOff || []).filter(h => h.n !== n), { n, title, why, at: new Date().toISOString(), committed }];
  // Someone else's issue: the sprint lets go of it again (begin had added its assignee).
  if (s.current?.n === n && s.current.owners?.length) { try { sh('gh', ['issue', 'edit', String(n), '--repo', REPO, '--remove-assignee', '@me'], true); } catch {} }
  if (s.current?.n === n) s.current = null;
  writeState(s);
  let pr = null;
  if (committed && !s.external) { pr = publish(s, true); console.log(`pushed; PR #${pr} lists #${n} under "Prepared, waiting on a person" (no Fixes)`); }
  const work = join(sh('git', ['rev-parse', '--show-toplevel']), '.claude', 'skills', `${PREFIX}-issues`, 'work.mjs');
  console.log(sh(process.execPath, [work, 'handoff', String(n), '--note', `${why}${pr ? `; what Claude built is on PR #${pr}, which leaves this issue open` : ''}`]));
  console.log('\nNext:');
  await listNext(s);
  process.exit(0);
}

// `link [name]`: give a running sprint the linked repos' worktrees (start does it
// for a new sprint; a sprint begun before #57 has none).
if (action === 'link') {
  if (s.external) { console.log('an --external sprint works its other checkout by hand; nothing to link'); process.exit(1); }
  for (const line of linkRepos(s, args[1])) console.log(line);
  process.exit(0);
}

// The linked repo an issue's code goes to (#57), from its labels.
const issueRepo = n => linkedRepoOf(JSON.parse(sh('gh', ['issue', 'view', String(n), '--repo', REPO, '--json', 'labels'])).labels);

if (action === 'begin' || action === 'finish' || action === 'skip') {
  const n = Number(args[1]);
  if (!Number.isInteger(n)) { console.log(`usage: sprint.mjs ${action} <issue>`); process.exit(1); }
  const where = action === 'skip' ? null : s.current?.n === n && 'repo' in s.current ? s.current.repo : issueRepo(n);
  if (where && !s.external && !s.linked?.[where]) {
    for (const line of linkRepos(s, where)) console.log(line);
    if (!s.linked?.[where]) { console.log(`#${n} goes to ${where}, which this sprint could not link: skip it (sprint.mjs skip ${n} --why "…").`); process.exit(7); }
  }
  const linked = where && !s.external ? s.linked[where] : null;
  if (action === 'finish') {
    // The issue's own commit must be in place: nothing left over, and the last
    // commit names it ("<title> (#N)"), so the PR gains exactly that one commit.
    // An external sprint asks the same two questions of the OTHER checkout, and
    // needs the PR that commit is on (--pr <url>): this script pushes nothing there.
    // A linked repo's issue asks them of its worktree, and this script pushes it (#57).
    const at = s.external ? ['-C', s.external] : linked ? ['-C', linked.worktree] : [];
    if (s.external && !opt('pr')) { console.log('an external sprint\'s finish needs --pr <url of the PR in the other repo>'); process.exit(1); }
    const dirty = sh('git', [...at, 'status', '--porcelain']);
    const subject = dirty ? '' : sh('git', [...at, 'log', '-1', '--no-merges', '--format=%s']); // a merge of main may sit on top
    const refused = finishRefusal({ n, dirty, subject, note: opt('note') });
    if (refused) { console.log(refused.why); process.exit(refused.code); }
    if (!s.external && !linked && !opt('unchecked')) {
      const failed = failedCheck(s, n);
      if (failed) { console.log(failed); process.exit(9); }
    }
    // Still this sprint's? Someone may have taken, built and merged it while the sprint was
    // paused; finishing would push a duplicate and reopen the closed issue (work.mjs review).
    let lost = null;
    try { lost = lostSince(n, s); } catch { /* gh unreadable: finish as before */ }
    if (lost) {
      s.skipped.push({ n, why: `${lost} before finish` });
      if (s.current?.n === n) s.current = null;
      writeState(s);
      console.log(`#${n} is ${lost} since this sprint began it: not finishing it (nothing pushed, the issue untouched). Its commit comes off this branch: git branch wip/issue-${n}, then git reset --hard HEAD~1. Then \`sprint.mjs next\`.`);
      process.exit(4);
    }
  }
  if (action === 'begin' && s.windDown) {
    console.log(`winding down since ${new Date(s.windDown.at).toLocaleTimeString()}: no new issue. Checkpoint instead.`);
    process.exit(5);
  }
  let beginTier = null, beginOwners = [];
  if (action === 'begin') {
    // Asked again at the moment of taking it: another developer may have taken it since `next`.
    const me = whoAmI();
    const tree = openTree();
    const held = tree.has(n) ? heldBack(n, tree, s) : null;
    if (held) {
      console.log(`#${n} was ${held}: not taking it. Tell the owner; only after their yes to #${n}: sprint.mjs approve ${n} --said "<their words>", then begin again.`);
      process.exit(4);
    }
    let off = null, notMine = false;
    const assignees = tree.get(n)?.assignees || [];
    if (tree.has(n) && greedyOn(s)) {
      // Keep going takes anything that isn't someone else's In Progress, waiting on a person, or avoided.
      const i = JSON.parse(sh('gh', ['issue', 'view', String(n), '--repo', REPO, '--json', 'labels,assignees']));
      const t = takeable({ labels: i.labels.map(l => l.name), assignees: i.assignees.map(a => a.login) }, boardStatus().get(n) ?? null,
        { me, also: s.takeFrom || [], mine: s.mine, keepGoing: true, greedy: true });
      off = offLimits(n, tree, me, new Set(s.avoid || []), s.takeFrom, true) || (t.tier === null ? t.why : null);
      beginTier = t.tier;
      beginOwners = i.assignees.map(a => a.login).filter(a => a !== me && !(s.takeFrom || []).includes(a));
    } else {
      // The tier only says how to work it (a decision: prepare, then handoff); the old rules decide.
      try {
        const i = JSON.parse(sh('gh', ['issue', 'view', String(n), '--repo', REPO, '--json', 'labels,assignees']));
        beginTier = takeable({ labels: i.labels.map(l => l.name), assignees: i.assignees.map(a => a.login) }, null, { me, also: s.takeFrom || [], mine: s.mine, keepGoing: Boolean(s.keepGoing), greedy: false }).tier;
      } catch { /* the hint is a help; the work goes on without it */ }
      off = tree.has(n) ? offLimits(n, tree, me, new Set(s.avoid || []), s.takeFrom) : null;
      // mine + keep-going may take an unassigned issue once the person's own are done.
      notMine = s.mine && !(s.queue || []).includes(n) && !assignees.includes(me) && !(mineThenOpen(s) && assignees.length === 0);
    }
    if (!tree.has(n) || off || notMine) {
      const why = !tree.has(n) ? 'closed' : off || 'not assigned to you (--mine)';
      s.skipped.push({ n, why });
      writeState(s);
      console.log(`#${n} is ${why}: not taking it. Pick the next one.`);
      process.exit(4);
    }
  }
  if (action === 'begin') { delete s.nothingLeftAt; delete s.dry; }
  if (action === 'begin' || action === 'finish') delete s.pausedAt;
  let beginTitle = null, beginBody = null, beginClarify = false, beginCost = null;
  const u = await usage(30);
  if (action === 'begin') {
    const b = judged(u, s);
    if (b.verdict === 'WRAP' || b.verdict === 'STOP') { console.log(`${b.line}\nNo new issue now: checkpoint instead.`); process.exit(6); }
    const viewed = JSON.parse(sh('gh', ['issue', 'view', String(n), '--repo', REPO, '--json', 'labels,title,body']));
    beginTitle = viewed.title || null;
    beginBody = viewed.body || '';
    const sizes = viewed.labels.map(l => l.name);
    beginClarify = needsClarify(sizes);
    // --asked: the person asked for this issue now (maintainer, 2026-11-14), so the
    // fresh-window rule gives way; keep-going and the weekly room still hold.
    if (isLarge(sizes)) { const large = largeAllowed(u, s, flag('asked'), Date.now(), atWork()); if (!large.ok) { console.log(`${b.line}\n#${n}: ${large.why}.`); process.exit(6); } }
    const size = sizes.find(x => x.startsWith('size:'));
    let averages = {};
    try { averages = sizeAverages(boardUsage()); } catch { /* a guess then */ }
    beginCost = expectedCost(size, averages, averageCost(s)).cost;
    // Room the other sprints' issues in hand still need is not free (claude-workflow#36).
    const held = heldByOthers(others(), u.error ? null : u.session);
    if (held && b.room !== null && beginCost > b.room - held && !flag('asked')) {
      console.log(`${b.line}\n${shared(u)}\n#${n} takes about ${beginCost}%, and ${Math.max(0, b.room - held)}% is free. Pick a smaller one. None fits: checkpoint, and look again when a sprint finishes its issue or the window resets.`);
      process.exit(6);
    }
    if (b.verdict === 'SMALL') {
      if (size !== 'size:S' && size !== 'size:XS') { console.log(`${b.line}\n#${n} is ${size || 'unsized'}: past ${b.smallAt}% of the 5-hour window only size:S issues start. Pick a small one or checkpoint.`); process.exit(6); }
    }
  }
  record(s, u, `${action} #${n}`);
  const used = u.error ? null : u.session;
  if (action === 'begin') s.current = { n, title: beginTitle, tier: beginTier, owners: beginOwners, at: new Date().toISOString(), sessionAtStart: used, weeklyAtStart: u.weekly ?? null, cost: beginCost, repo: linked ? where : null, clarify: beginClarify };
  if (action === 'begin' && linked) {
    console.log(`#${n} is ${where} work: build it in ${linked.worktree} (branch ${linked.branch}), under that repo's CLAUDE.md, never in ${linked.checkout}.`);
    console.log(`Commit there as "<title> (${REPO}#${n})" with git -C "${linked.worktree}"; finish pushes it and opens or updates ${linked.repo}'s PR.`);
  }
  // Working again after a checkpoint: the PR says so at once, not at the next finish.
  // And its body names the issue now being built (claude-workflow#1): one pr edit, no push.
  if (action === 'begin' && !s.external) {
    try {
      const pr = openPr(s.branch);
      if (pr) {
        sprintLabel(pr, RUNNING);
        // Right after a finish the body was just written: the hook writes the new line a little later (claude-workflow#13).
        if (bodyDue(s.bodyAt)) writeBody(s, pr.number, true, { was: pr.body });
        else s.bodyOwed = true;
        writeState(s);
      }
    } catch { /* the label and the line are for people watching; never block the work on them */ }
  }
  // Claimed on GitHub (claude-workflow#3): assigned, card In Progress, a comment, so another
  // machine's sprint sees it is taken and leaves it alone.
  if (action === 'begin') {
    const work = join(sh('git', ['rev-parse', '--show-toplevel']), '.claude', 'skills', `${PREFIX}-issues`, 'work.mjs');
    try { sh(process.execPath, [work, 'start', String(n), ...(approvedByOwner(s, n) ? ['--approved'] : [])], true); console.log(`#${n} claimed: assigned to you, card In Progress`); }
    catch (e) { console.log(`(could not claim #${n} on GitHub: ${String(e.message).split('\n')[0]}; carry on)`); }
    if (beginTier === 2 && beginOwners.length) {
      try { sh('gh', ['issue', 'comment', String(n), '--repo', REPO, '--body', `Taken over by a keep-going sprint: nothing of its own or unassigned was left on the board. ${beginOwners.map(o => `@${o}`).join(' ')}, it stays assigned to you as well; if you are already on it, take the sprint's assignee off and it lets go at its next step.`], true); } catch {}
    }
    if (beginTier >= 3) console.log(`#${n} is ${TIERS[beginTier]}: build only what needs no person (mock-ups as an artifact linked on the issue, drafts, research, code that doesn't wait on the decision), commit it as "<title> (#${n})" if there is any, then \`sprint.mjs handoff ${n} --why "<what is built; what is left, for whom>"\`. Nothing to prepare: hand off at once, naming the real-world step.`);
  }
  if (action === 'finish') {
    const start = s.current?.n === n ? s.current : null;
    const took = issueUsage(start, u);
    const cost = took.session;
    // Into the In Review note, and onto the board where `next` and `sizes` read it back (#49).
    const usageLine = usageNote(took);
    if (cost !== null) { try { setBoardUsage(n, cost); } catch { console.log(`(could not set ${USAGE_FIELD} on the board for #${n})`); } }
    // --needs-live: built and checked as far as tests and fixtures can (unit,
    // e2e fixtures), but nobody has run it on a real application site yet.
    let title = null;
    try { title = sh('gh', ['issue', 'view', String(n), '--repo', REPO, '--json', 'title', '--jq', '.title']); } catch { /* the PR line goes without it */ }
    const again = s.done.find(d => d.n === n && (d.repo || null) === (linked ? where : null));
    s.done = withDone(s.done, { n, title, at: new Date().toISOString(), cost, weeklyCost: took.weekly, ...((flag('needs-live') || flag('needs-device')) && { device: true }), ...(linked && { repo: where }) });
    const entry = s.done.find(d => d.n === n && (d.repo || null) === (linked ? where : null));
    Object.assign(s, withoutWaiting(s, n));
    if (again) console.log(`#${n} was finished before (that run stopped half way): its line is replaced, not repeated${again.reviewed ? ', and its In Review note is not posted twice' : ''}`);
    entry.owed = { note: `${opt('note')}${opt('unchecked') ? `; checks not passed: ${opt('unchecked')}` : ''}`, url: opt('pr') || null, usage: usageLine };
    // A recurring mistake becomes a rule while it is fresh (claude-workflow#11).
    if (opt('rule')) {
      s.rules = [...(s.rules || []).filter(r => r.rule !== opt('rule')), { n, rule: opt('rule') }];
      console.log(`rule noted on the PR. Write it where the next sprint reads it (the repo's SKILL.repo.md or CLAUDE.md), in the next commit.`);
    }
    s.current = null;
    writeState(s);
    console.log(`#${n} done${cost !== null ? `, cost ${cost}% of the 5-hour window` : ''}`);
    // The owed check on a device stays findable after the merge closes the issue (claude-workflow#6).
    const [deviceLabel, color, about] = config.DEVICE_LABEL || [];
    if (entry.device && deviceLabel) {
      try {
        sh('gh', ['label', 'create', deviceLabel, '--repo', REPO, '--color', color || 'fbca04', '--description', about || NEEDS_LIVE_TEXT, '--force'], true);
        ghWrite(['api', '--method', 'POST', `repos/${REPO}/issues/${n}/labels`, '-f', `labels[]=${deviceLabel}`]);
        console.log(`labelled ${deviceLabel}: work.mjs device-pass ${n} --note "…" once someone has tried it`);
      } catch (e) { console.log(`(could not label #${n} ${deviceLabel}: ${String(e.message).split('\n')[0]})`); }
    }
    tryLand(s, entry);
  }
  if (action === 'skip' && flag('watched')) {
    // The permission hook got no answer (or a no): the label and the PR say it was skipped
    // on purpose; a later "allow P<n>" puts it back (lateAnswers, at `next`).
    let title = null;
    try {
      sh('gh', ['label', 'create', WATCHED, '--repo', REPO, '--color', WATCHED_LABEL[0], '--description', WATCHED_LABEL[1], '--force'], true);
      sh('gh', ['issue', 'edit', String(n), '--repo', REPO, '--add-label', WATCHED], true);
      title = sh('gh', ['issue', 'view', String(n), '--repo', REPO, '--json', 'title', '--jq', '.title'], true);
    } catch { console.log(`(could not label #${n} ${WATCHED}; add the label by hand)`); }
    noteWatched(s, { n, title, why: opt('why') || null });
    if (s.current?.n === n) s.current = null;
    console.log(`#${n} left for a watched session: labelled ${WATCHED}; the PR lists it as skipped on purpose. Put back any edit made for it (git restore, or park it on wip/issue-${n}) before the next issue.`);
  } else if (action === 'skip') {
    s.skipped.push({ n, why: opt('why') || 'no reason given' });
    if (s.current?.n === n) s.current = null;
    // Its card leaves In Progress (begin put it there): back to Ready, or Todo.
    if (!s.external) {
      const work = join(sh('git', ['rev-parse', '--show-toplevel']), '.claude', 'skills', `${PREFIX}-issues`, 'work.mjs');
      try { sh(process.execPath, [work, 'ready', String(n), '--release'], true); } catch { console.log(`(could not move #${n}'s card off In Progress; do it by hand)`); }
    }
  }
  writeState(s);
  if (action === 'begin') {
    console.log(judged(u, s).line);
    console.log(inboxLine('Log them now, before building this issue (an Inbox pass is between issues, never inside one).'));
    // The issue itself, so building starts without a separate `gh issue view`.
    if (s.current?.clarify) console.log(`CLARIFY: #${n} is a size:M or larger. Before building, list what it leaves open, answer from the repo what the repo answers, ask the rest (sprint.mjs ask), and post the list: sprint.mjs clarify ${n} --file <json> (SKILL.md, "Clarify").`);
    if (beginBody !== null) console.log(`\n#${n} ${beginTitle ?? ''}\n${beginBody.trim() || '(no description)'}`);
  } else {
    console.log('\nNext:');
    await listNext(s);
  }
  process.exit(0);
}

if (action === 'approve') {
  const s = readState();
  if (!s) { console.log('no sprint running'); process.exit(1); }
  const numbers = parseIssues(process.argv[3]), said = (opt('said') || '').trim();
  if (!numbers.length || !said) { console.log('usage: sprint.mjs approve 12[,34] --said "<the owner\'s own words, from this conversation>"'); process.exit(1); }
  const merge = flag('merge') ? (opt('merge') || '').toLowerCase() : '';
  // Another repo's PR (its number may be the sprint's own here): kept with the repo's name, and only for a merge.
  const named = flag('repo') ? opt('repo') || '' : null;
  if (named !== null && (!/^[\w.-]+\/[\w.-]+$/.test(named) || !flag('merge'))) {
    console.log('--repo takes <owner/name>, together with --merge. Nothing was recorded.');
    process.exit(1);
  }
  const other = named && named.toLowerCase() !== REPO.toLowerCase() ? named : '';
  if (flag('merge') && (!/^[0-9a-f]{40}$/.test(merge) || numbers.length !== 1)) {
    console.log('--merge takes the full 40-character commit that was reviewed, for one PR. Nothing was recorded.');
    process.exit(1);
  }
  // The sprint's own PR (the owner, 2026-12-28): nobody but Claude has read it, so the checks have to have passed.
  const own = Boolean(merge) && !other && numbers[0] === Number(s.pr);
  if (own) {
    let why;
    try {
      const head = sh('gh', ['api', `repos/${REPO}/pulls/${s.pr}`, '--jq', '.head.sha'], true).trim();
      why = ownMergeBlock(merge, head, JSON.parse(sh('gh', ['api', `repos/${REPO}/commits/${merge}/check-runs?per_page=100`], true)).check_runs);
    } catch (e) { why = `GitHub could not be asked (${String(e.message).split('\n')[0]})`; }
    if (why) { console.log(`PR #${s.pr} is the sprint's own, and can't be merged yet: ${why}. Nothing was recorded.`); process.exit(1); }
  }
  s.outsideOk = [...(s.outsideOk || []).filter(a => !numbers.includes(a.n) || (a.repo || '').toLowerCase() !== other.toLowerCase()), ...numbers.map(n => ({ n, said: said.slice(0, 200), at: new Date().toISOString(), ...(merge ? { merge } : {}), ...(own ? { own } : {}), ...(other ? { repo: other } : {}) }))];
  writeState(s);
  console.log(`the owner said yes to ${numbers.map(n => `${other}#${n}`).join(' ')} ("${said.slice(0, 200)}"): this sprint may ${other ? '' : `work on ${numbers.length === 1 ? 'it' : 'them'}`}${merge ? `${other ? '' : ', and '}merge it at ${merge.slice(0, 7)}` : ''}`);
  process.exit(0);
}

if (action === 'unskip' || action === 'take-from') {
  const s = readState();
  if (!s) { console.log('no sprint running'); process.exit(1); }
  if (action === 'unskip') {
    const back = new Set(parseIssues(process.argv[3]));
    s.skipped = s.skipped.filter(d => !back.has(d.n));
    console.log(`back among the candidates: ${[...back].map(n => `#${n}`).join(' ') || 'none'}`);
  } else {
    const logins = (process.argv[3] || '').split(',').map(v => v.trim()).filter(v => /^[A-Za-z0-9-]+$/.test(v));
    s.takeFrom = flag('undo') ? (s.takeFrom || []).filter(l => !logins.includes(l)) : [...new Set([...(s.takeFrom || []), ...logins])];
    console.log(`also taking issues assigned to: ${s.takeFrom.join(', ') || 'nobody else'}`);
  }
  writeState(s);
  process.exit(0);
}

if (action === 'status') {
  console.log(`branch ${s.branch}, started ${new Date(s.startedAt).toLocaleString()}, keep going: ${s.keepGoing ? 'yes' : 'no'}, loop: ${s.loop ? 'yes' : 'no'}`);
  console.log(`done: ${s.done.map(d => `#${d.n}`).join(' ') || 'none'} · skipped: ${s.skipped.map(d => `#${d.n}`).join(' ') || 'none'} · now: ${s.current ? `#${s.current.n}` : 'nothing'}`);
  const r = s.readings.at(-1);
  if (sharedLine(others())) console.log(sharedLine(others()));
  if (r) console.log(`last reading: 5-hour ${r.session}%, weekly ${r.weekly}% (${r.step})`);
  if (s.handedOff?.length) console.log(`handed off (Claude's part done): ${s.handedOff.map(h => `#${h.n}`).join(' ')}`);
  if (s.keepGoing) console.log(`greedy: ${greedyOn(s) ? 'yes (other developers\' issues and Claude\'s part of shared ones, once nothing else is left)' : 'no (--no-greedy)'}`);
  if (s.pr) console.log(`PR #${s.pr}`);
  for (const [name, l] of Object.entries(s.linked || {})) console.log(`linked ${name}: ${l.worktree} on ${l.branch}${l.pr ? `, PR ${l.repo}#${l.pr}` : ', no PR yet'} · done there: ${s.done.filter(d => d.repo === name).map(d => `#${d.n}`).join(' ') || 'none'}`);
  for (const q of openQuestions(numberQuestions(s.questions || []))) console.log(`open question ${q.n}${q.issue ? ` (#${q.issue})` : ''}${q.posted ? ' (posted, no answer yet)' : ''}: ${q.text}`);
  if (s.windDown) console.log(`winding down since ${new Date(s.windDown.at).toLocaleTimeString()}: no new issue`);
  if (s.compactions?.length) console.log(`compacted ${s.compactions.length}× this sprint, last ${new Date(s.compactions.at(-1)).toLocaleTimeString()}`);
  process.exit(0);
}

// Questions wait for the checkpoint (maintainer, 2026-11-13): a sprint never
// stops to ask; it notes the question here and carries on. `status` lists them.
if (action === 'ask') {
  const valued = new Set(['--options', '--recommend', '--link', '--issue']);
  const text = args.slice(1).filter((a, i, all) => !valued.has(a) && !valued.has(all[i - 1])).join(' ').trim();
  if (!text) { console.log('usage: sprint.mjs ask "<question, with the issue number>" [--options "A | B"] [--recommend B] [--link <url>] [--issue N]'); process.exit(1); }
  const options = opt('options') ? opt('options').split('|').map(o => o.trim()).filter(Boolean) : [];
  const q = { at: new Date().toISOString(), issue: Number(opt('issue')) || s.current?.n || null, text };
  if (Number(opt('issue'))) q.issueGiven = true; // the decision belongs to that issue: its closing settles it
  if (options.length) q.options = options;
  if (opt('recommend')) q.recommend = opt('recommend');
  if (opt('link')) q.link = opt('link');
  s.questions = numberQuestions([...(s.questions || []), q]);
  writeState(s);
  console.log(`noted as question ${q.n} (${openQuestions(s.questions).length} open; every checkpoint posts all of them until answered). Carry on: take the default or skip the issue.`);
  process.exit(0);
}

// `clarify N --file <json>` (claude-workflow#17): the assumptions an M or L issue is built on, as one
// comment in one format, so the reviewer sees what was assumed and from where.
if (action === 'clarify') {
  const n = Number(String(args[1] || '').replace('#', ''));
  const from = opt('file');
  if (!Number.isInteger(n) || !n || !from) { console.log('usage: sprint.mjs clarify <issue> --file <json: [{ "assumption", "answer", "source" } or { "assumption", "question": <number from ask>, "default" }]>'); process.exit(1); }
  let body;
  try { body = clarifyComment(JSON.parse(readFileSync(from, 'utf8')), ATTRIBUTION); }
  catch (e) { console.log(`${from}: ${e.message}`); process.exit(1); }
  const file = join(DIR, 'clarify.md');
  writeFileSync(file, body);
  console.log(`assumptions posted on #${n}: ${sh('gh', ['issue', 'comment', String(n), '--repo', REPO, '--body-file', file])}`);
  if (s.current?.n === n) { s.current.clarify = false; writeState(s); }
  process.exit(0);
}

// `settle N` (claude-workflow#7): a question decided somewhere other than under a
// decisions post. Settled questions are never asked again.
if (action === 'settle') {
  if (!s) { console.log('no sprint running'); process.exit(1); }
  const numbers = parseIssues(args[1]);
  numberQuestions(s.questions || []);
  const hit = (s.questions || []).filter(q => numbers.includes(q.n));
  if (!hit.length) { console.log(`usage: sprint.mjs settle <N[,N]> [--why "…"] (open: ${openQuestions(s.questions || []).map(q => q.n).join(', ') || 'none'})`); process.exit(1); }
  for (const q of hit) q.settled = { at: new Date().toISOString(), why: opt('why') || null };
  writeState(s);
  console.log(`settled: ${hit.map(q => q.n).join(', ')}; open now: ${openQuestions(s.questions).map(q => q.n).join(', ') || 'none'}`);
  process.exit(0);
}

if (action === 'summary') {
  // What the PR body says now (publish() writes it; this only prints it).
  console.log(prBody(s, s.pr ?? null, !flag('final')));
  process.exit(0);
}

// `refresh`: the running PR's body rewritten from the state, nothing pushed (the
// permission hook calls it so the top line says the sprint waits on an answer).
if (action === 'refresh') {
  const at = s && !s.external ? s.pr ?? openPr(s.branch)?.number : null;
  if (!at) process.exit(0);
  try { writeBody(s, at, true); } catch { /* the next publish says it */ }
  process.exit(0);
}

// `wake <seconds>`: the paused sprint's next wake-up (the owner, 2026-11-23: the PR says
// when the next wake-up is, like the 55-minute wakes that keep the cache warm). Run before
// every ScheduleWakeup; a paused PR's top line is rewritten to name it.
if (action === 'wake') {
  if (!s) { console.log('no sprint running'); process.exit(1); }
  if (!s.loop) { console.log(NO_LOOP); process.exit(1); }
  const seconds = Number(args[1]);
  if (!(seconds > 0)) { console.log('usage: sprint.mjs wake <seconds> (the delaySeconds about to go to ScheduleWakeup)'); process.exit(1); }
  // Never past the prompt cache's hour (claude-workflow#34): a longer wait is a chain of these.
  const wait = Math.min(CACHE_WAIT, Math.round(seconds));
  if (wait < seconds) console.log(`${seconds} s would let the prompt cache go cold: ScheduleWakeup delaySeconds=${wait} instead, and again at that wake`);
  s.nextWake = wakeAt({ wakeIn: String(wait) });
  s.activeAt = new Date().toISOString();
  writeState(s);
  const at = s.pausedAt && !s.external ? s.pr ?? openPr(s.branch)?.number : null;
  if (at) {
    try { writeBody(s, at, false); console.log(`next wake-up ${new Date(s.nextWake).toLocaleTimeString()}; PR #${at}'s top line says so`); }
    catch { console.log(`next wake-up ${new Date(s.nextWake).toLocaleTimeString()} (PR #${at} could not be updated)`); }
  } else console.log(`next wake-up ${new Date(s.nextWake).toLocaleTimeString()}`);
  process.exit(0);
}

// The checkpoint's PR step: --title "<what the issues add up to>" and
// --intro-file <markdown> (Claude's description, kept above the generated part),
// then the body is rewritten with the latest usage and the running label comes off (CI runs once).
if (action === 'checkpoint') {
  if (opt('title')) s.title = opt('title');
  if (opt('intro-file') && !s.external) s.intro = { pr: openPr(s.branch)?.number ?? null, text: readFileSync(opt('intro-file'), 'utf8') };
  // When the paused sprint wakes next, for the PR's last line (claude-workflow#4); none given, none said.
  s.nextWake = s.loop ? wakeAt({ wakeIn: opt('wake-in'), nextWake: opt('next-wake') }) : null;
  if (!s.loop) console.log(NO_LOOP);
  else if ((opt('wake-in') || opt('next-wake')) && !s.nextWake) console.log('could not read --wake-in / --next-wake; the PR names no wake');
  const u = await usage(30);
  record(s, u, 'checkpoint');
  const jc = judged(u, s);
  // The PR's top line says why it stopped (the owner, 2026-11-23): the limit, a wind-down, nothing left.
  s.status = { reason: stopReason({ given: opt('reason'), verdict: jc.verdict, windDown: s.windDown, nothingLeftAt: s.nothingLeftAt }), at: new Date().toISOString() };
  s.pausedAt = s.status.at;
  writeState(s);
  if (s.external) console.log(`external sprint: nothing to push here; the work and its PR are in ${s.external} (done ${s.done.map(d => `#${d.n}`).join(' ') || 'none'})`);
  else {
    // Each linked repo first (#57): its own main merged in, then its PR, so this PR's body can name it.
    for (const [name, l] of Object.entries(s.linked || {})) {
      if (!l.pr && !s.done.some(d => d.repo === name)) continue;
      try {
        sh('git', ['-C', l.worktree, 'fetch', l.remote, l.base], true);
        sh('git', ['-C', l.worktree, 'merge', '--no-edit', `${l.remote}/${l.base}`], true);
      } catch {
        try { sh('git', ['-C', l.worktree, 'merge', '--abort'], true); } catch { /* nothing to abort */ }
        console.log(`${name}: merging ${l.remote}/${l.base} needs judgment; aborted, ask about it (sprint.mjs ask)`);
      }
      try { const p = publishLinked(s, name, false); console.log(p ? `${name}: ${l.repo}#${p} checkpointed` : `${name}: nothing finished there`); }
      catch (e) { console.log(`${name}: could not update its PR (${String(e.message).split('\n')[0]})`); }
    }
    for (const entry of (s.done || []).filter(d => d.owed)) tryLand(s, entry); // what an earlier finish could not tell GitHub
    const pr = publish(s, false);
    if (pr) { s.ciCheck = { pr, sha: sh('git', ['rev-parse', 'HEAD']), at: new Date().toISOString() }; writeState(s); }
    const ciLine = { started: `"${RUNNING}" off and "${CHECKPOINT}" on, so CI runs once`, same: 'nothing new since the last checkpoint, so CI does not run again', refused: `but "${RUNNING}" could not be taken off, so CI has not started: take it off by hand` }[ci];
    console.log(pr ? `PR #${pr} checkpointed: title, body and usage updated, ${ciLine}` : 'nothing finished: no PR');
    // Every open question goes onto the PR as one comment, the ones asked before and
    // not answered included (claude-workflow#7); the sprint reads the answers when it resumes (`next`).
    const at = pr ?? openPr(s.branch)?.number;
    let answered = new Set();
    for (const thread of answerPrs(s.questions, at ?? null)) {
      try {
        const comments = JSON.parse(sh('gh', ['pr', 'view', String(thread), '--repo', REPO, '--json', 'comments'], true)).comments
          .map(c => ({ association: c.authorAssociation, body: c.body }));
        answered = new Set([...answered, ...answeredTexts(comments)]);
      } catch { console.log(`decisions: PR #${thread}'s comments could not be read; questions answered there may be asked again`); }
    }
    // What strangers have open is asked about at every checkpoint, one question each (the owner, 2026-12-24).
    try {
      const outside = outsideOpen(s, openTree());
      s.questions = outsideQuestions(s.questions || [], outside);
      if (outside.list.length) console.log(`OUTSIDE, say this in the checkpoint message too: ${outside.list.map(o => `${o.kind} #${o.n} by @${o.who} (${o.approved ? 'the owner said yes to it: say where it stands, and ask for the merge if it is ready' : 'waits for the owner: ask what to do with it'})`).join(' · ')}`);
      if (!outside.prsRead) console.log('OUTSIDE: the open PRs could not be read; look for ones from other people by hand');
    } catch { console.log('OUTSIDE: the open issues and PRs could not be read; look for ones from other people by hand'); }
    for (const q of numberQuestions(s.questions || [])) {
      if (!q.answered && answered.has(String(q.text).trim())) q.answered = true;
      // Its issue closed: decided by the work itself, when the question is about that issue (claude-workflow#10).
      if (!q.answered && !q.settled && closedSettles(q)) {
        try { if (sh('gh', ['issue', 'view', String(q.issue), '--repo', REPO, '--json', 'state', '--jq', '.state'], true) === 'CLOSED') q.settled = { at: new Date().toISOString(), why: `#${q.issue} closed` }; } catch { /* asked again: better than lost */ }
      }
    }
    writeState(s);
    const asks = decisionsComment(s.questions, ATTRIBUTION, answered);
    if (asks && at) {
      const file = join(DIR, 'decisions.md');
      writeFileSync(file, asks);
      try {
        const url = sh('gh', ['pr', 'comment', String(at), '--repo', REPO, '--body-file', file]);
        const open = openQuestions(s.questions, answered);
        const now = new Date().toISOString();
        for (const q of open) { q.posted = true; q.postedOn = at; q.firstPosted = q.firstPosted || now; }
        s.answersSeen = now;
        writeState(s);
        console.log(`decisions: ${open.length} open question${open.length === 1 ? '' : 's'} posted on PR #${at}, every one not yet answered (${url})`);
      } catch (e) { console.log(`decisions: could not comment on PR #${at} (${String(e.message).split('\n')[0]}); post them by hand`); }
    } else if (asks) console.log('decisions: no PR to post them on; ask them in the summary');
  }
  console.log(jc.line);
  console.log(inboxLine('Do the Inbox pass now, before the pause.'));
  // A wait longer than the prompt cache's hour: the first message after it
  // re-writes the whole context at full price, so a smaller context then costs
  // far less. Only the person can run /compact (maintainer, 2026-11-13).
  if (jc.verdict !== 'GO' && jc.verdict !== 'SMALL' && jc.resumeInSeconds > 3600) {
    console.log(`pause message: the reset is ${Math.round(jc.resumeInSeconds / 3600 * 10) / 10} h away, so say "a good moment to type /compact" (Claude cannot run it)`);
  }
  process.exit(0);
}

if (action === 'end') {
  // The PR's last line says the sprint ended and no wake follows (claude-workflow#4).
  // Only the body changes: nothing is pushed, and a merged or closed PR is left alone.
  const open = !s.external && s.pr ? openPr(s.branch) : null;
  if (open) {
    s.ended = true;
    s.status = { reason: 'ended', at: new Date().toISOString() };
    delete s.nextWake;
    try {
      writeBody(s, open.number, false, { was: open.body });
      console.log(`PR #${open.number}: says the sprint ended`);
    } catch (e) { console.log(`PR #${open.number}: could not say the sprint ended (${String(e.message).split('\n')[0]})`); }
  }
  // A linked worktree goes once it is clean (its branch and commits stay); one with work left in it stays.
  for (const [name, l] of Object.entries(s.linked || {})) {
    try { sh('git', ['-C', l.checkout, 'worktree', 'remove', l.worktree], true); console.log(`${name}: worktree ${l.worktree} removed (branch ${l.branch} kept)`); }
    catch { console.log(`${name}: worktree ${l.worktree} kept: it still has uncommitted work`); }
  }
  rmSync(STATE, { force: true });
  if (restoreCompactWindow()) console.log('auto-compact window put back as it was');
  console.log(`sprint ${s.branch} forgotten (done ${s.done.length}, skipped ${s.skipped.length})`);
  process.exit(0);
}

console.log('usage: sprint.mjs start|budget [--hook]|next|sizes|link [repo]|begin N|finish N --note "…"|checkpoint|ask "…"|clarify N --file <json>|skip N --why "…"|wind-down [--undo]|status|summary|stalls [--hours 12] [--min 5]|handoff N --why "…"|end');
process.exit(1);
