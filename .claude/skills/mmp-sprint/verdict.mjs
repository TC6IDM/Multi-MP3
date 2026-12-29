// The sprint's verdicts without GitHub or the usage endpoint: the lines, GO/SMALL/WRAP/STOP/UNKNOWN,
// when a size:L issue may start, the average cost, and what `finish` refuses. sprint.mjs imports
// these; .claude/tests/sprint.test.mjs tests them.

import { createReadStream } from 'node:fs';
import { createInterface } from 'node:readline';

export const STALE_HOURS = 14;              // a sprint left behind by a crash stops counting this long after its last step
export const LOOP_STALE_HOURS = 8 * 24;     // a /loop sprint may wait out a weekly reset (maintainer, 2026-11-13)
// The 5-hour window's lines.
export const DEFAULT_SMALL_AT = 80;         // only size:S issues start at or above this % (maintainer, 2026-11-13)
export const DEFAULT_NEW_AT = 94;           // no new issue at or above this %
export const DEFAULT_STOP_AT = 96;          // checkpoint now at or above this % (every finished issue is already pushed, so it costs under 1%)
// The weekly limit's own lines (the owner, 2026-11-25): its reset is a day or more
// away, so size:S and size:M issues keep starting until the week is 98% full;
// size:L stops at LARGE_WEEKLY_UNDER (92%), below.
export const DEFAULT_WEEKLY_NEW_AT = 98;    // no new issue at or above this % of the week
export const DEFAULT_WEEKLY_STOP_AT = 99;   // checkpoint now at or above this % of the week
// On Fable a keep-going sprint's 55-minute wakes alone cost about 2% of the
// 5-hour window an hour (the owner, 2026-11-16, #82), so the lines sit lower
// there. Any other model keeps the three above.
export const FABLE_LINES = { smallAt: 70, newAt: 82, stopAt: 88 };
// A size:L issue rarely fits one 5-hour window, so it starts only in a keep-going
// sprint (which waits out a reset and carries on) and only with a fresh window:
// the 5-hour figure at most this (maintainer, 2026-11-13), the weekly under
// LARGE_WEEKLY_UNDER (maintainer, 2026-11-14: was at most 70%).
export const LARGE_SESSION_AT = 20;
export const LARGE_WEEKLY_UNDER = 92;
export const DEFAULT_ISSUE_COST = 12;       // % of the 5-hour window an issue is guessed to take until one is measured

// Anthropic's holiday offer: from December 21, 2026 at 11am PT to January 3, 2027 at 4pm PT usage counts half
// as much toward both limits (support.claude.com/en/articles/19096155; "we may end or change it early": then
// move `until`). One percent holds about twice the work, so issues start later in the 5-hour window, by size
// (the owner, 2026-12-22): size:L until 70%, size:M until 92%, size:S until 98%. The week keeps its lines.
// Over by itself at `until`, also for a sprint already running (judge's `afterBoost`).
export const BOOST = {
  from: Date.parse('2026-12-21T19:00:00Z'), until: Date.parse('2027-01-04T00:00:00Z'),
  lines: { smallAt: 92, newAt: 98, stopAt: 99 },
  fableLines: { smallAt: 85, newAt: 91, stopAt: 94 },   // half the room FABLE_LINES leave
  largeSessionAt: 70,
};
export const boosted = (now = Date.now()) => now >= BOOST.from && now < BOOST.until;
/** The 5-hour figure up to which a size:L issue may start. */
export const largeSessionAt = (now = Date.now()) => (boosted(now) ? BOOST.largeSessionAt : LARGE_SESSION_AT);

/** The 5-hour lines for a model: { smallAt, newAt, stopAt, why }, and during the offer `afterBoost`, the lines once it is over. */
export function defaultLines(model, now = Date.now()) {
  const usual = usualLines(model);
  if (!boosted(now)) return usual;
  const { why, ...afterBoost } = usual;
  const lines = model && /fable/i.test(`${model.id} ${model.name}`) ? BOOST.fableLines : BOOST.lines;
  return { ...lines, afterBoost, why: `${why}; usage counts half until ${new Date(BOOST.until).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })}, so issues start later in the window` };
}

function usualLines(model) {
  const name = model ? [model.id, model.name].filter(Boolean).join(' / ') : null;
  if (model && /fable/i.test(`${model.id} ${model.name}`)) return { ...FABLE_LINES, why: `the session's model is ${name}, where the waiting wakes cost more, so the lines sit lower` };
  return { smallAt: DEFAULT_SMALL_AT, newAt: DEFAULT_NEW_AT, stopAt: DEFAULT_STOP_AT, why: name ? `the session's model is ${name}` : 'the model of the session is not known (the status line has not reported it in the last 30 minutes), so the usual lines' };
}

export const until = iso => {
  if (!iso) return '?';
  const m = Math.max(0, Math.round((Date.parse(iso) - Date.now()) / 60000));
  const at = new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  return `${at}, in ${m >= 60 ? `${Math.floor(m / 60)}h${String(m % 60).padStart(2, '0')}` : `${m}m`}`;
};

// Every other sprint at work on this computer spends the same limits (the owner, 2026-12-25, claude-workflow#36):
// between two looks the figure rises once for each of them, and each may be in the middle of an issue. So the lines
// come down by this much for each one, on top of whatever they were (a named line too), and go back up when it stops.
// While usage counts half (BOOST) an issue takes half as much, so half of it is enough.
export const PER_OTHER = { smallAt: 8, newAt: 4, stopAt: 2 };
export function sharedLines({ smallAt, newAt, stopAt, weeklyNewAt, weeklyStopAt }, others = 0, now = Date.now()) {
  const by = Math.min(others, 6) * (boosted(now) ? 0.5 : 1), week = others >= 2 ? 1 : 0;
  return { smallAt: smallAt - PER_OTHER.smallAt * by, newAt: newAt - PER_OTHER.newAt * by, stopAt: stopAt - PER_OTHER.stopAt * by, weeklyNewAt: weeklyNewAt - week, weeklyStopAt: weeklyStopAt - week };
}

// newAt, stopAt and smallAt are the 5-hour window's lines; weeklyNewAt and
// weeklyStopAt the week's (a sprint started before they existed gets the defaults).
// `room` is how far the nearer checkpoint line is.
// `afterBoost` holds the lines a sprint started during the holiday offer goes back to when it ends.
// `others`: how many other sprints are at work on this computer (others.mjs).
export function judge(u, s, now = Date.now(), others = 0) {
  if (s?.afterBoost && !boosted(now)) s = { ...s, ...s.afterBoost };
  const { smallAt, newAt, stopAt, weeklyNewAt, weeklyStopAt } = sharedLines({
    smallAt: Math.min(s?.smallAt ?? DEFAULT_SMALL_AT, s?.newAt ?? DEFAULT_NEW_AT), newAt: s?.newAt ?? DEFAULT_NEW_AT, stopAt: s?.stopAt ?? DEFAULT_STOP_AT,
    weeklyNewAt: s?.weeklyNewAt ?? DEFAULT_WEEKLY_NEW_AT, weeklyStopAt: s?.weeklyStopAt ?? DEFAULT_WEEKLY_STOP_AT }, others, now);
  if (u.error) return { verdict: 'UNKNOWN', smallAt, newAt, stopAt, weeklyNewAt, weeklyStopAt, used: null, room: null, line: `UNKNOWN: ${u.error}. Finish the current issue, then checkpoint.` };
  const session = u.session ?? 0, weekly = u.weekly ?? 0;
  const used = Math.max(session, weekly);
  const verdict = session >= stopAt || weekly >= weeklyStopAt ? 'STOP'
    : session >= newAt || weekly >= weeklyNewAt ? 'WRAP'
    : session >= smallAt ? 'SMALL' : 'GO';
  const room = Math.max(0, Math.min(stopAt - session, weeklyStopAt - weekly));
  // The limit that set the verdict (or, with neither past a line, the fuller one) is the one to wait out.
  const weeklyHit = weekly >= weeklyNewAt, sessionHit = session >= newAt;
  const binding = weeklyHit !== sessionHit ? (weeklyHit ? 'weekly' : '5-hour') : (weekly > session ? 'weekly' : '5-hour');
  const resets = binding === 'weekly' ? u.weeklyResets : u.sessionResets;
  const line = `${verdict}: 5-hour ${u.session ?? '?'}% (resets ${until(u.sessionResets)}) · weekly ${u.weekly ?? '?'}% (resets ${until(u.weeklyResets)}) · 5-hour: ${smallAt < newAt ? `small issues only from ${smallAt}%, ` : ''}no new issue from ${newAt}%, checkpoint at ${stopAt}% · weekly: size:L under ${LARGE_WEEKLY_UNDER}%, no new issue from ${weeklyNewAt}%, checkpoint at ${weeklyStopAt}%${u.stale ? ` (stale: ${u.stale})` : ''}`;
  const resumeInSeconds = resets ? Math.max(0, Math.round((Date.parse(resets) - Date.now()) / 1000) + 120) : null;
  return { verdict, smallAt, newAt, stopAt, weeklyNewAt, weeklyStopAt, used, room, binding, resumeInSeconds, line };
}

export const isLarge = labels => labels.some(l => (l.name ?? l) === 'size:L' || (l.name ?? l) === 'size:XL');
export function largeAllowed(u, s, asked = false, now = Date.now(), others = 0) {
  if (!s?.keepGoing) return { ok: false, why: 'size:L only in a keep-going sprint' };
  if (u.error || typeof u.session !== 'number' || typeof u.weekly !== 'number') return { ok: false, why: 'size:L needs a usage reading' };
  const at = Math.floor(largeSessionAt(now) / (others + 1)); // four large ones at once would fill the window
  if (u.session > at && !asked) return { ok: false, why: `size:L starts only with the 5-hour window at most ${at}% used, now ${u.session}%` };
  if (u.weekly >= LARGE_WEEKLY_UNDER) return { ok: false, why: `size:L needs weekly room (under ${LARGE_WEEKLY_UNDER}%, now ${u.weekly}%)` };
  return { ok: true, why: `size:L may start: the 5-hour window is at ${u.session}% (at most ${at}%) in a keep-going sprint` };
}

export function averageCost(s) {
  const costs = (s?.done || []).map(d => d.cost).filter(c => typeof c === 'number' && c > 0);
  return costs.length ? Math.round(costs.reduce((a, b) => a + b, 0) / costs.length) : null;
}

// Why `finish N` refuses, or null: the tree must be clean and the last (non-merge)
// commit must name #N, so the PR gains exactly that issue's commit; and a note is needed.
export function finishRefusal({ n, dirty, subject, note }) {
  if (dirty) return { code: 2, why: `Commit #${n} first (one commit per issue); the tree still has changes:\n${dirty}` };
  if (!new RegExp(`#${n}\\b`).test(subject)) return { code: 2, why: `The last commit ("${subject}") does not name #${n}. Commit the issue as "<title> (#${n})" first.` };
  if (!note) return { code: 1, why: 'finish needs --note "<what changed, where>" for the issue\'s In Review comment' };
  return null;
}

// Why the issue in hand is no longer this sprint's, or null. `begin` checks once, but a
// sprint paused at a checkpoint resumes hours later, and meanwhile someone may have taken
// the issue, built it and merged it: carrying on builds it twice and `finish` reopens it.
// So `finish`, `next` and `budget` ask again: closed, or assigned only to other people.
export function takenAway({ state, assignees = [], me, also = [] }) {
  if (state && state !== 'OPEN') return 'closed';
  const ours = new Set([me, ...also]);
  if (assignees.length && !assignees.some(a => ours.has(a))) return `assigned to ${assignees.join(', ')}`;
  return null;
}

// ---------- usage per issue (#49) ----------
// The board keeps what each finished issue took ("Usage %": the 5-hour window it
// used), so the sizes' costs are measured across sprints instead of guessed.
export const USAGE_FIELD = 'Usage %';
export const MEASURED_AFTER = 5;               // a size's own average is used once this many are measured
export const SIZE_FACTOR = { XS: 0.5, S: 1, M: 2, L: 4, XL: 8 }; // the guess, relative to an S

/**
 * What an issue used, from the reading at `begin` to now: { session, weekly } in
 * points of each limit. A figure that went down (its limit reset meanwhile) or
 * wasn't read is null.
 */
export function issueUsage(start, u) {
  if (!start || !u || u.error) return { session: null, weekly: null };
  const delta = (now, then) => (typeof now === 'number' && typeof then === 'number' && now >= then ? now - then : null);
  return { session: delta(u.session, start.sessionAtStart), weekly: delta(u.weekly, start.weeklyAtStart) };
}

/** "used about 4% of the 5-hour window, 1% of the week", or null when neither was measured. */
export function usageNote({ session, weekly }) {
  const parts = [session !== null && `${session}% of the 5-hour window`, weekly !== null && `${weekly}% of the week`].filter(Boolean);
  return parts.length ? `used about ${parts.join(', ')}` : null;
}

const sizeOf = s => String(s ?? '').replace(/^size:/, '').toUpperCase() || null;

/** Per size, from board rows [{ size, usage }]: { S: { n, avg }, … } (only measured rows count). */
export function sizeAverages(rows) {
  const by = {};
  for (const r of rows || []) {
    const size = sizeOf(r.size);
    if (!size || typeof r.usage !== 'number' || !Number.isFinite(r.usage)) continue;
    (by[size] ||= []).push(r.usage);
  }
  return Object.fromEntries(Object.entries(by).map(([k, v]) => [k, { n: v.length, avg: Math.round((v.reduce((a, b) => a + b, 0) / v.length) * 10) / 10 }]));
}

/**
 * The expected cost of an issue of `size`: its measured average once MEASURED_AFTER
 * are on the board, else a guess (this sprint's average, else DEFAULT_ISSUE_COST, for an S,
 * scaled by SIZE_FACTOR). { cost, measured, n }.
 */
export function expectedCost(size, averages, sprintAverage = null) {
  const key = sizeOf(size) || 'S';
  const m = averages?.[key];
  if (m && m.n >= MEASURED_AFTER) return { cost: m.avg, measured: true, n: m.n };
  const base = sprintAverage ?? DEFAULT_ISSUE_COST;
  return { cost: Math.round(base * (SIZE_FACTOR[key] ?? 1)), measured: false, n: m?.n ?? 0 };
}

/**
 * Issues whose measured usage sits nearer another size's average than their own
 * label's (only sizes with at least `min` measured count). [{ n, size, usage, looks }].
 */
export function misSized(rows, averages, min = 3) {
  const known = Object.entries(averages || {}).filter(([, v]) => v.n >= min);
  if (known.length < 2) return [];
  const out = [];
  for (const r of rows || []) {
    const size = sizeOf(r.size);
    if (!size || typeof r.usage !== 'number') continue;
    const nearest = known.reduce((best, [k, v]) => (Math.abs(v.avg - r.usage) < Math.abs(best[1].avg - r.usage) ? [k, v] : best));
    if (nearest[0] !== size && known.some(([k]) => k === size)) out.push({ n: r.n, size, usage: r.usage, looks: nearest[0] });
  }
  return out;
}

// ---------- the checkpoint's decision questions ----------

/** When a limit resets, short: "8:00 PM" on the same day, "Sun 9:00 AM" on another; null without a time. */
export function resetLabel(iso, now = new Date(), timeZone) {
  if (!iso) return null;
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return null;
  const day = d => d.toLocaleDateString('en-US', { timeZone });
  const time = at.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit', timeZone });
  return day(at) === day(now) ? time : `${at.toLocaleDateString('en-US', { weekday: 'short', timeZone })} ${time}`;
}

/** "5-hour 77% (resets 8:00 PM), weekly 39% (resets Sun 9:00 AM)" for one reading. */
export function readingLine(r, now = new Date(), timeZone) {
  const pct = v => (v ?? '?') + '%';
  const when = iso => { const l = resetLabel(iso, now, timeZone); return l ? ` (resets ${l})` : ''; };
  return `5-hour ${pct(r.session)}${when(r.sessionResets)}, weekly ${pct(r.weekly)}${when(r.weeklyResets)}`;
}

/**
 * The PR's Usage section: the reading at the start, each checkpoint's, then the
 * latest one (left out when it is that last checkpoint's). [] with no readings.
 */
export function usageLines(readings = [], resets = 0, timeZone) {
  const first = readings[0], last = readings.at(-1);
  if (!first || !last) return [];
  const at = r => new Date(r.at).toLocaleString(undefined, timeZone ? { timeZone } : undefined);
  const line = (label, r) => `- ${label} (${at(r)}): ${readingLine(r, new Date(r.at), timeZone)}`;
  const checkpoints = readings.filter(r => r !== first && r.step === 'checkpoint');
  const lines = ['## Usage', line('At the start', first), ...checkpoints.map((r, i) => line(`Checkpoint ${i + 1}`, r))];
  if (last !== first && last !== checkpoints.at(-1)) lines.push(line('Latest reading', last));
  if (resets) lines.push(`- The 5-hour window reset ${resets}× during the sprint`);
  return lines;
}

/** The hidden mark on the checkpoint's questions comment, so a resumed sprint finds it. */
export const DECISIONS_MARK = '<!-- sprint-decisions -->';

// ---------- open decisions (claude-workflow#7) ----------
// The owner, 2026-11-23: every "Decisions waiting" post carries ALL the open
// decisions, not only the newest; one asked once and left unanswered must not
// get buried. A question stays open until someone with write access answers it
// under any post that listed it, or the sprint settles it (`settle N`, or its
// issue closed). Numbers are the question's own and stay the same in every post.

/** Who may answer: the PR's comment author association. */
export const ANSWERERS = new Set(['OWNER', 'MEMBER', 'COLLABORATOR']);

/** Gives every question a stable number (1, 2, 3… in the order asked), keeping ones it has. */
export function numberQuestions(questions = []) {
  let next = Math.max(0, ...questions.map(q => q.n || 0)) + 1;
  for (const q of questions) if (!q.n) q.n = next++;
  return questions;
}

const POST_ITEM = /^(\d{1,3})\. (?:\*\*#\d+:\*\* )?(.+)$/;
/** A decisions post's questions: Map(number as printed in that post → question text). */
export function postedQuestions(body) {
  const map = new Map();
  for (const line of String(body || '').split('\n')) {
    const m = line.match(POST_ITEM);
    if (m) map.set(Number(m[1]), m[2].trim());
  }
  return map;
}

// What may follow a range or a list of numbers for it to be an answer: a letter, or words that take the
// recommended option. "1-2 days" is not one.
const TAKES = String.raw`\s*[,:.)-]*\s*(?:$|all\b|each\b|both\b|are\b|is\b|pick|take|go\b|yes\b|ok\b|okay\b|agree|use\b|with\b|recommend|the\s+recommend|as\s+recommend|default|[A-Ha-h]\b)`;

/**
 * The numbers a reply answers, among those its post listed: "1 B", "1.B", "2. A 3. C", "2 keep main",
 * and several at once (claude-workflow#10): "1 through 12 pick the recommended", "1-4 A", "1,2,3 yes",
 * "all of them: the recommended option".
 */
export function answeredNumbers(body, listed) {
  const found = new Set();
  const text = String(body || '');
  const add = n => { if (listed.has(n)) found.add(n); };
  const N = String.raw`(?<![#\w.])(\d{1,3})`, DASH = String.raw`\s*(?:-|–|—|\.\.\.?|…|to|through|thru)\s*`;
  // A list whose items are numbers or ranges; every number named must be one the post asked.
  const item = String.raw`\d{1,3}(?:${DASH}\d{1,3})?`;
  const runs = new RegExp(String.raw`(?<![#\w.])(${item}(?:\s*(?:,\s*(?:and\s+|…\s*,\s*|\.\.\.\s*,\s*)?|and\s+|&\s*)${item})*)${TAKES}`, 'gim');
  for (const m of text.matchAll(runs)) {
    const list = m[1].replace(/,\s*(?:…|\.\.\.)\s*,/g, '-');
    const parts = [...list.matchAll(new RegExp(`${N}(?:${DASH}(\\d{1,3}))?`, 'gi'))].map(p => [Number(p[1]), p[2] ? Number(p[2]) : Number(p[1])]);
    if (parts.length === 1 && parts[0][0] === parts[0][1]) continue;          // one number alone: the rule below
    if (!parts.every(([a, b]) => a <= b && listed.has(a) && listed.has(b))) continue;
    for (const [a, b] of parts) for (let n = a; n <= b; n++) add(n);
  }
  // "All of them: the recommended option", either way round, or "all" on its own.
  if (/^\s*(?:yes[,\s]+)?all(?:\s+of\s+(?:them|these|the\s+above))?\s*[.!]?\s*$/im.test(text)
    || /\b(?:all|every(?:thing|\s+one)?|each)\b[^\n.,;]*\brecommend/i.test(text) || /\brecommend\w*[^\n.,;]*\b(?:for|on|to)\s+(?:all|every(?:thing|\s+one)?|each)\b/i.test(text)) {
    if (!found.size) for (const n of listed.keys()) found.add(n);
  }
  for (const m of String(body || '').matchAll(/(?:^|[\s,;(])(\d{1,3})\s*[.):-]?\s*[A-Za-z]/gm)) if (listed.has(Number(m[1]))) found.add(Number(m[1]));
  // A post with one question: any reply from someone who may answer is its answer.
  if (!found.size && listed.size === 1 && String(body || '').trim()) found.add([...listed.keys()][0]);
  return found;
}

/**
 * The texts of the questions answered anywhere in the PR's comments: each reply
 * from someone who may answer counts for the post above it (numbers as that post
 * printed them, so posts from before stable numbers still count).
 */
export function answeredTexts(comments = [], answerers = ANSWERERS) {
  const done = new Set();
  let listed = null;
  for (const c of comments) {
    if (!answerers.has(c.association)) continue;
    const body = String(c.body || '');
    if (body.includes(DECISIONS_MARK)) { listed = postedQuestions(body); continue; }
    if (!listed) continue;
    for (const n of answeredNumbers(body, listed)) done.add(listed.get(n));
  }
  return done;
}

/**
 * True when a question's issue being closed decides it: the question was filed under that issue on
 * purpose (`ask --issue N`), or names it. One only asked while that issue was in hand is about
 * something else, and stays open (claude-workflow#10).
 */
export function closedSettles(q) {
  return Boolean(q?.issue) && (q.issueGiven === true || new RegExp(`#${q.issue}(?!\\d)`).test(String(q.text || '')));
}

/**
 * The questions with one for each issue or PR a stranger has open and the owner has not said yes to. Asked
 * once (an answer, "leave it" included, holds) and settled when it is approved, merged or closed. The login
 * is in backticks: this goes on the PR, and a bare @name there would notify them.
 */
export function outsideQuestions(questions, { list = [], prsRead = true } = {}, at = new Date().toISOString()) {
  const waiting = list.filter(o => !o.approved), key = o => `${o.kind} ${o.n}`;
  const open = new Set(waiting.map(key));
  const kept = questions.map(q => (q.outside && !q.settled && !open.has(q.outside) && (prsRead || !q.outside.startsWith('PR'))
    ? { ...q, settled: { at, why: 'approved, merged or closed' } } : q));
  const asked = new Set(kept.filter(q => !q.settled).map(q => q.outside).filter(Boolean));
  return [...kept, ...waiting.filter(o => !asked.has(key(o))).map(o => ({ at, issue: null, outside: key(o),
    text: `${o.kind} #${o.n}, opened by \`${o.who}\` and not by you: what should happen with it?`,
    options: ['Look at it in full and report back; nothing is merged without another yes', 'Leave it for now', 'Close it'], recommend: 'A' }))];
}

/** The PRs whose threads may hold answers: the one in hand, then older ones that carry an open question. */
export function answerPrs(questions = [], current = null) {
  return [...new Set([current, ...questions.filter(q => !q.settled && !q.answered).map(q => q.postedOn)].filter(Boolean))];
}

/** The questions still open: not settled, and not answered in the thread. */
export function openQuestions(questions = [], answered = new Set()) {
  return questions.filter(q => !q.settled && !q.answered && !answered.has(String(q.text).trim()));
}

const shortDate = iso => new Date(iso).toLocaleString([], { weekday: 'short', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });

/**
 * The one PR comment a checkpoint posts: EVERY open question (new ones and ones
 * asked before and not yet answered) with its own number, its options, the
 * recommended one and any artifact link. null when nothing is open.
 */
export function decisionsComment(questions, attribution = '', answered = new Set()) {
  const open = openQuestions(numberQuestions(questions || []), answered);
  if (!open.length) return null;
  const again = open.filter(q => q.posted).length;
  const lines = [DECISIONS_MARK, '## Decisions waiting',
    `Every open decision is here${again ? `, including ${again} asked before and not answered yet` : ''}. Answer under this comment (a number and a letter is enough, e.g. "${open[0].n} B"); the sprint reads the answers when it resumes.`, ''];
  open.forEach(q => {
    lines.push(`${q.n}. ${q.issue ? `**#${q.issue}:** ` : ''}${q.text}`);
    if (q.posted) lines.push(`   - _Asked before${q.firstPosted || q.at ? ` (first ${shortDate(q.firstPosted || q.at)})` : ''}, still open._`);
    (q.options || []).forEach((o, k) => {
      const letter = String.fromCharCode(65 + k);
      const recommended = q.recommend && (q.recommend === o || q.recommend.toUpperCase() === letter);
      lines.push(`   - ${letter}. ${o}${recommended ? ' **(recommended)**' : ''}`);
    });
    if (q.recommend && !(q.options || []).some((o, k) => q.recommend === o || q.recommend.toUpperCase() === String.fromCharCode(65 + k))) lines.push(`   - Recommended: ${q.recommend}`);
    if (q.link) lines.push(`   - Mock-ups: ${q.link}`);
  });
  if (attribution) lines.push('', attribution);
  return lines.join('\n');
}

// What the permission hook posts itself, under the owner's own login (claude-workflow#32): the question,
// and the line that says how it ended.
const HOOK_POST = /^\s*(?:<!-- sprint-permission\b|(?:⏱ No answer to|✅|⛔) P\d+\b)/u;

/**
 * The comments after the last questions post: [{ author, at, body, url }]. Empty
 * when no post was made, or nobody has answered since. `seen` skips ones shown already.
 */
export function answersSince(comments, seen = null, answerers = ANSWERERS) {
  // Printed as decisions to act on, so only from people with write access: on a public repo anybody
  // can comment here, or copy the marker below.
  const list = (comments || []).filter(c => answerers.has(c.association));
  let last = -1;
  list.forEach((c, i) => { if (String(c.body || '').includes(DECISIONS_MARK)) last = i; });
  if (last < 0) return [];
  return list.slice(last + 1).filter(c => !String(c.body || '').includes(DECISIONS_MARK) && !HOOK_POST.test(c.body || '') && (!seen || c.at > seen));
}

// ---------- the PR's "Now working on" line (claude-workflow#1) ----------
const clock = iso => new Date(iso).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit', timeZoneName: 'short' });
const span = ms => { const m = Math.max(0, Math.round(ms / 60000)); return m >= 60 ? `${Math.floor(m / 60)} h ${String(m % 60).padStart(2, '0')} min` : `${m} min`; };

// Why a sprint stopped, for the PR's top line (claude-workflow#9; the owner, 2026-11-23: "the top of
// a PR will always show status"). Set by checkpoint (inferred, or --reason) and end.
export const STOP_REASONS = {
  limit: '⏸ Usage limit reached, checkpointed',
  'wind-down': '⏹ Wound down on request, checkpointed',
  'nothing-left': '✅ Work done: nothing left this sprint can take, checkpointed',
  ended: '⏹ Sprint ended',
  checkpoint: '⏸ Checkpointed',
};

/** Why a checkpoint stopped: the person's --reason, else the budget, a wind-down, or nothing left. */
export function stopReason({ given, verdict, windDown, nothingLeftAt }) {
  if (given && STOP_REASONS[given]) return given;
  if (verdict === 'WRAP' || verdict === 'STOP') return 'limit';
  if (windDown) return 'wind-down';
  if (nothingLeftAt) return 'nothing-left';
  return 'checkpoint';
}

/**
 * The line at the top of the sprint's PR, always there: while it runs, the issue
 * being built and since when (or that it waits on a permission answer on the PR,
 * or is between issues); once stopped, why and when, and what is left to look at.
 */
export function nowLine(s, running, now = Date.now()) {
  if (!s) return null;
  if (running) {
    const c = s.current;
    if (c?.waitingOn) return `**Now:** ⏳ waiting on a permission answer on this PR (${c.waitingOn.id}, asked ${clock(c.waitingOn.at)}) for #${c.n}${c.title ? ` ${c.title}` : ''}. Reply \`allow\` or \`deny\` under it.`;
    if (c) return `**Now working on:** #${c.n}${c.title ? ` ${c.title}` : ''}${c.repo ? ` (in ${c.repo})` : ''} · since ${clock(c.at)} (${span(now - Date.parse(c.at))} at the last update)`;
    const last = s.done?.at(-1)?.at;
    return `**Now:** between issues${last ? ` (last one finished ${clock(last)})` : ''}`;
  }
  const reason = s.ended ? 'ended' : s.status?.reason || 'checkpoint';
  const at = s.status?.at;
  // Both times (the owner, 2026-11-23): the next wake-up (every 50 minutes, to keep the
  // prompt cache warm, or 30 with nothing left; set by checkpoint --wake-in and by
  // `sprint.mjs wake`), and, stopped by a limit, the check-up at its reset, when work resumes.
  const next = s.ended ? '' : s.nextWake ? `next wake-up ${resetLabel(s.nextWake, new Date(now))}${s.windDown ? ', starting nothing new' : ''}` : 'no wake-up scheduled';
  let resets = '';
  const r = s.readings?.at(-1);
  if (reason === 'limit' && r) {
    const weekly = (r.weekly ?? -1) > (r.session ?? -1);
    const iso = weekly ? r.weeklyResets : r.sessionResets;
    const when = resetLabel(iso, new Date(now));
    if (when) resets = `${weekly ? 'weekly limit' : '5-hour limit'} resets ${when}${s.nextWake && !s.windDown ? ': the check-up then resumes work' : ''}`;
  }
  const done = (s.done || []).filter(d => !d.repo).length;
  const waiting = (s.handedOff || []).length;
  const decisions = (s.questions || []).filter(q => !q.settled && !q.answered).length;
  const dry = reason === 'nothing-left' && (s.dry || 0) >= DRY_AFTER ? `nothing new in the last ${s.dry} checks, so it looks less often` : '';
  // When it last did anything, beside the next wake-up: the gap between two wakes is not the wait (claude-workflow#34).
  const active = next && s.nextWake && s.activeAt ? `last active ${clock(s.activeAt)}` : '';
  const tail = [active, next, dry, resets, `${done} done`, waiting ? `${waiting} waiting on a person` : '', decisions ? `${decisions} decision${decisions === 1 ? '' : 's'} open (see the latest "Decisions waiting" comment)` : ''].filter(Boolean).join(' · ');
  return `**Status:** ${STOP_REASONS[reason]}${at ? ` ${clock(at)}` : ''} · ${tail}`;
}

// ---------- when a paused sprint wakes (claude-workflow#4) ----------
/**
 * The time of the next wake from checkpoint's --wake-in <seconds> or
 * --next-wake <time>, as an ISO string, or null when neither is given or it
 * cannot be read (the PR then says nothing about a wake rather than a wrong one).
 */
export function wakeAt({ wakeIn, nextWake } = {}, now = Date.now()) {
  if (wakeIn != null && wakeIn !== '') {
    const seconds = Number(wakeIn);
    return Number.isFinite(seconds) && seconds > 0 ? new Date(now + seconds * 1000).toISOString() : null;
  }
  if (nextWake) {
    const at = Date.parse(nextWake);
    return Number.isFinite(at) ? new Date(at).toISOString() : null;
  }
  return null;
}

/** The last line of a sprint PR that is not running: ended, paused until a known wake, or checkpointed. */
export function pauseLine(s) {
  if (s?.ended) return '_The sprint has ended: no wake follows. Whatever is left is listed above; a new sprint picks it up._';
  if (s?.nextWake) return `_The sprint is paused: next wake about ${clock(s.nextWake)} (${new Date(s.nextWake).toLocaleDateString([], { weekday: 'short', month: 'short', day: 'numeric' })}). Then it reads the answers under its questions and the Inbox, and carries on._`;
  return '_The sprint has checkpointed: CI runs once on this state. Nothing more arrives until someone starts it again._';
}

// ---------- finish, run again after it died half way ----------
/**
 * The done list with `entry` in it once. A `finish` that hung or died after it
 * wrote the state (on a stalled gh call, say) and is run again replaces its own
 * line instead of adding a second one, and keeps the cost the first run measured
 * (the rerun no longer knows when the issue began) and what it had already done.
 */
export function withDone(done, entry) {
  const list = done || [];
  const i = list.findIndex(d => d.n === entry.n && (d.repo || null) === (entry.repo || null));
  if (i < 0) return [...list, entry];
  const before = list[i];
  const merged = { ...before, ...entry };
  for (const k of ['cost', 'weeklyCost', 'title', 'pr', 'reviewed']) if (entry[k] == null && before[k] != null) merged[k] = before[k];
  return list.map((d, k) => (k === i ? merged : d));
}

/**
 * The passed-over and handed-off lists without issue `n`, for `finish`. An issue
 * skipped or handed off earlier in the sprint, answered and then finished, was still
 * listed on the PR as waiting on a person.
 */
export function withoutWaiting(s, n) {
  const rest = list => (list || []).filter(d => d.n !== n);
  return { skipped: rest(s.skipped), handedOff: rest(s.handedOff) };
}

// ---------- stalls: where a session's wall-clock time went ----------
// Reads Claude Code's own transcript lines (the JSONL under ~/.claude/projects)
// and finds every gap of `minMinutes` or more between one step and the next,
// with what it was waiting on. It reports tool names, the first words of a
// command and times: never a file's contents, a message or a tool's output.
const head = (text, n = 70) => String(text || '').replace(/\s+/g, ' ').trim().slice(0, n);
const blocks = e => (Array.isArray(e.message?.content) ? e.message.content : []);
const textOf = e => (typeof e.message?.content === 'string' ? e.message.content : blocks(e).filter(b => b.type === 'text').map(b => b.text).join(' '));

/**
 * One transcript's entries since `since` (ms), oldest first, read a line at a time: a long
 * session's file outgrows the longest string node can hold (512 MB), so it is never read whole.
 * What tools returned is dropped here, pictures above all: only times and calls are needed.
 */
export async function transcriptSince(path, since) {
  const entries = [];
  for await (const line of createInterface({ input: createReadStream(path, 'utf8'), crlfDelay: Infinity })) {
    if (!line.includes('"timestamp"')) continue;
    let e;
    try { e = JSON.parse(line); } catch { continue; }
    if (!(Date.parse(e.timestamp) >= since)) continue;
    delete e.toolUseResult;
    for (const b of blocks(e)) if (b.type === 'tool_result') delete b.content;
    entries.push(e);
  }
  return entries.sort((a, b) => Date.parse(a.timestamp) - Date.parse(b.timestamp));
}

/**
 * Whether the prompt cache was still warm after the last pause of `minMinutes` or more (claude-workflow#34):
 * { at, minutes, read, written, before, cold, what }, or null when there was none. Cold means the request after
 * the pause wrote most of the earlier context again. Reads the token counts Claude Code writes with each reply.
 */
export function cacheReturn(entries, { minMinutes = 20 } = {}) {
  const seen = new Set();
  let prev = null, found = null;
  for (const e of entries) {
    const u = e.message?.usage;
    if (e.type !== 'assistant' || !u || e.isSidechain) continue;
    const at = Date.parse(e.timestamp);
    if (seen.has(e.message.id)) { if (prev) prev.at = at; continue; }
    seen.add(e.message.id);
    const read = u.cache_read_input_tokens || 0, written = u.cache_creation_input_tokens || 0;
    if (prev && prev.size && at - prev.at >= minMinutes * 60000) found = { from: prev.at, at, minutes: Math.round((at - prev.at) / 6000) / 10, read, written, before: prev.size, cold: written > prev.size / 2 };
    prev = { at, size: read + written + (u.input_tokens || 0) };
  }
  if (!found) return null;
  const stall = findStalls(entries, { minMinutes }).filter(g => Date.parse(g.at) <= found.at).at(-1);
  return { ...found, what: stall?.what || '' };
}

/** That, as the line `next` and `budget` print after a wake. */
export function cacheLine(c) {
  if (!c) return null;
  const k = n => `${Math.round(n / 1000)}k`;
  return c.cold
    ? `CACHE COLD: ${c.minutes} min without a request, so ${k(c.written)} tokens were written again (${k(c.read)} read from cache).${c.what ? ` Waited on: ${c.what}.` : ''} Say so to the person, and fix what made the wait longer than ${CACHE_WAIT / 60} minutes.`
    : `cache warm: ${c.minutes} min since the last request, ${k(c.read)} tokens read from cache, ${k(c.written)} written`;
}

/** One tool call as a short label: `Bash: node sprint.mjs finish 723 --note "…` */
export function toolLabel(b) {
  const i = b.input || {};
  const bg = i.run_in_background ? ' (in the background)' : '';
  if (b.name === 'Bash' || b.name === 'PowerShell') return `${b.name}: ${head(i.command)}${bg}`;
  if (b.name === 'ScheduleWakeup') return `ScheduleWakeup ${i.stop ? 'stop' : `${i.delaySeconds} s`}`;
  if (b.name === 'Agent' || b.name === 'Task') return `${b.name}: ${head(i.description, 50)}${bg}`;
  if (b.name === 'REPL') return `REPL: ${head(i.description, 50)}`;
  if (b.name === 'Monitor') return `Monitor${i.timeout ? ` (${i.timeout} ms)` : ''}`;
  if (i.file_path) return `${b.name}: ${String(i.file_path).split(/[\/]/).pop()}`;
  return b.name;
}

/** What one transcript line is, for the gap finder. */
export function stepKind(e) {
  if (e.type === 'assistant') {
    const tools = blocks(e).filter(b => b.type === 'tool_use');
    return tools.length ? { kind: 'tool', tools } : { kind: 'reply' };
  }
  if (e.type !== 'user') return { kind: 'other' };
  if (blocks(e).some(b => b.type === 'tool_result')) return { kind: 'result' };
  const text = textOf(e);
  if (/<task-notification>/.test(text)) return { kind: 'prompt', from: 'a background task finishing' };
  if (/<command-name>|<<autonomous-loop/.test(text)) return { kind: 'prompt', from: 'the loop prompt (a ScheduleWakeup firing, or a typed /command)' };
  if (e.isMeta) return { kind: 'prompt', from: 'Claude Code itself' };
  return { kind: 'prompt', from: 'a message from the person' };
}

/**
 * [{ at, minutes, cause, what }] for each gap of at least `minMinutes`.
 * cause: 'tool' (a tool call took that long), 'model' (Claude's reply did:
 * a slow or retried stream), 'idle' (the turn had ended: nothing ran until a
 * wake, a notification or the person), 'other'.
 */
export function findStalls(entries, { minMinutes = 5 } = {}) {
  const steps = (entries || []).filter(e => e && e.timestamp && !e.isSidechain && (e.type === 'user' || e.type === 'assistant'))
    .sort((a, b) => Date.parse(a.timestamp) - Date.parse(b.timestamp));
  const out = [];
  let turn = [];   // the tool calls since the last prompt, to say what an idle turn left running
  let inner = [];  // and the calls a script made
  let prev = null;
  for (const step of steps) {
    const k = stepKind(step);
    // A script's own calls are logged as virtual lines when it ends: as steps they would hide its wait.
    if (step.isVirtual) { if (k.kind === 'tool') inner.push(...k.tools); continue; }
    const gap = prev ? describeGap(prev, step, k, turn, inner, minMinutes) : null;
    if (gap) out.push(gap);
    // After the gap: a wake prompt closes the turn it is about.
    if (k.kind === 'prompt') { turn = []; inner = []; }
    if (k.kind === 'tool') turn.push(...k.tools);
    prev = step;
  }
  return out;
}

function describeGap(prev, step, k, turn, inner, minMinutes) {
  const minutes = (Date.parse(step.timestamp) - Date.parse(prev.timestamp)) / 60000;
  if (minutes < minMinutes) return null;
  const p = stepKind(prev);
  let cause = 'other', what;
  // A result after a result: of the calls sent together, a slower one was still running.
  const running = p.kind === 'tool' ? p.tools : p.kind === 'result' ? turn.slice(-1) : [];
  if (running.length && k.kind === 'result') {
    cause = 'tool'; what = running.map(toolLabel).join(' + ');
    // Poll only waits: name the script it waits for.
    const script = what === 'Poll' && [...turn].reverse().find(b => b.name === 'REPL');
    if (script) what = `Poll, for ${toolLabel(script)}`;
  }
  else if ((p.kind === 'result' || p.kind === 'prompt') && (k.kind === 'tool' || k.kind === 'reply')) { cause = 'model'; what = "Claude's reply (a slow or retried response, or long thinking)"; }
  else if ((p.kind === 'reply' || p.kind === 'tool') && k.kind === 'prompt') {
    cause = 'idle';
    const all = [...turn, ...inner];
    const wake = [...all].reverse().find(b => b.name === 'ScheduleWakeup');
    const left = all.filter(b => b.input?.run_in_background).map(toolLabel);
    what = `the turn ended${wake ? ` with ${toolLabel(wake)}` : ' with no wake scheduled'}${left.length ? `, leaving ${left.join(' + ')}` : ''}; woken by ${k.from}`;
  } else what = `${p.kind} → ${k.kind}`;
  return { at: prev.timestamp, minutes: Math.round(minutes), cause, what };
}

/** Minutes per cause, and the five longest gaps, as printable lines. */
export function stallSummary(stalls, sessionMinutes = null) {
  const by = {};
  for (const g of stalls) by[g.cause] = (by[g.cause] || 0) + g.minutes;
  const names = { idle: 'idle, the turn had ended', tool: 'waiting on a tool', model: "waiting on Claude's reply", other: 'other' };
  const lines = [];
  if (sessionMinutes != null) lines.push(`session span: ${span(sessionMinutes * 60000)}`);
  for (const [cause, m] of Object.entries(by).sort((a, b) => b[1] - a[1])) lines.push(`${names[cause] || cause}: ${span(m * 60000)}`);
  const top = [...stalls].sort((a, b) => b.minutes - a.minutes).slice(0, 5);
  if (top.length) lines.push('longest:', ...top.map(g => `  ${g.minutes} min at ${clock(g.at)}: ${g.what}`));
  return lines;
}

// ---------- what a sprint may take (claude-workflow#3) ----------
// The owner, 2026-11-22: a keep-going sprint keeps going, and is done only when
// nothing on the board can be worked on: everything Claude can build is built,
// and what is left waits on a decision or a real-world step only a person can
// take. So past its own and the unassigned issues it takes other developers'
// who:claude issues, then Claude's part of the shared ones (mock-ups, drafts,
// research, code that doesn't wait on the decision), then the preparation for
// the owner's own (a checklist, a filled-in draft). It hands those back with
// `handoff`, which puts HANDED_OFF on them so no later sprint does them again.
// Never an issue someone else has In Progress: they are on it now.
export const HANDED_OFF = 'status:claude-part-done';

// An issue skipped because a permission question went unanswered (claude-workflow#8).
// The owner, 2026-11-23: a sprint stalled for hours on a "may Claude edit .claude/…?"
// prompt. The permission hook (.claude/hooks/permission.mjs) now asks it on the PR
// and waits; with no answer the sprint skips the issue (`skip N --watched`), which
// labels it and lists it on the PR as skipped on purpose. The label does not keep
// later sprints off it: each asks again, and a late "allow P<n>" puts it back.
export const WATCHED = 'needs:watched-session';
export const WATCHED_LABEL = ['5319e7', 'A sprint asked permission for it on the PR and got no answer; skipped on purpose'];

/** The PR section for issues skipped on purpose for want of a permission answer; [] when there are none. */
export function watchedLines(list = []) {
  if (!list.length) return [];
  return ['', '## Left for a watched session (on purpose)',
    `These needed permission for something Claude Code always asks about (a change to \`.claude/\` or \`CLAUDE.md\`, for example). The sprint asked on this PR and nobody answered in time, or the answer was no, so it skipped them deliberately (label \`${WATCHED}\`) instead of waiting. Nothing is wrong with them: reply \`allow P<n>\` under the question and the sprint's next pass puts the issue back, or do it while someone is at the computer.`,
    ...list.map(w => `- #${w.n}${w.title ? ` ${w.title}` : ''}${w.why ? `: ${w.why}` : ''}`)];
}

export const TIERS = [
  'yours',
  'unassigned',
  "another developer's (keep going: nothing of yours or unassigned was left)",
  "Claude's part of a shared issue or a decision: build what needs no person, then handoff",
  "the owner's: prepare what Claude can (a checklist, a draft, the research), then handoff",
];

/**
 * { tier } when this sprint may take the issue (lower tiers first), or
 * { tier: null, why }. issue: { labels: [names], assignees: [logins], openSubIssues, openBlockers };
 * status: its board column. greedy: a keep-going sprint not started --no-greedy.
 */
export function takeable({ labels = [], assignees = [], openSubIssues = 0, openBlockers = 0 }, status, { me, also = [], mine = false, keepGoing = false, greedy = false } = {}) {
  const has = l => labels.includes(l);
  if (has('type:epic') || has('inbox')) return { tier: null, why: 'a parent or the Inbox' };
  // The same rule as the board's Ready column (ready-rules.mjs isReady, claude-workflow#19): an
  // issue with open sub-issues is a parent (its sub-issues are the work), and one blocked by an
  // open issue waits for it, whatever its labels say.
  if (openSubIssues > 0) return { tier: null, why: 'a parent (its open sub-issues are the work)' };
  if (openBlockers > 0) return { tier: null, why: 'blocked by an open issue' };
  const waiting = labels.find(l => l.startsWith('status:'));
  if (waiting) return { tier: null, why: `waiting on a person (${waiting})` };
  if (status === 'In Review') return { tier: null, why: 'in review' };
  if (status === 'Done') return { tier: null, why: 'done' };
  const ours = new Set([me, ...also]);
  const own = assignees.some(a => ours.has(a));
  const others = assignees.length > 0 && !own;
  if (status === 'In Progress' && !own) return { tier: null, why: `in progress${assignees.length ? ` under ${assignees.join(', ')}` : ''}` };
  const wide = Boolean(keepGoing && greedy);
  const who = labels.find(l => l.startsWith('who:'))?.slice(4) || null;
  const decision = has('type:decision');
  // A who:claude decision is Claude's to prepare in any sprint: the options, the mock-ups and the
  // question; the person's pick is the only part that waits, so it is handed back, never skipped.
  if (who === 'claude' && decision && (own || !others)) return !mine || keepGoing || own ? { tier: 3 } : { tier: null, why: 'unassigned (--mine)' };
  if (who === 'claude' && !decision) {
    if (own) return { tier: 0 };
    if (!others) return !mine || keepGoing ? { tier: 1 } : { tier: null, why: 'unassigned (--mine)' };
    return wide ? { tier: 2 } : { tier: null, why: `assigned to ${assignees.join(', ')}` };
  }
  if (!wide) return { tier: null, why: decision ? 'a decision' : `who:${who || 'nobody'}` };
  if (who === 'you' || who === 'lawyer') return { tier: 4 };
  return { tier: 3 };
}

/** "NOTHING LEFT: …" with why each open issue was left, counted: the sprint's done line. */
export function nothingLeft(reasons) {
  const counts = {};
  for (const why of reasons) { const k = why.replace(/ under .*/, '').replace(/^assigned to .*/, 'assigned to someone else'); counts[k] = (counts[k] || 0) + 1; }
  const parts = Object.entries(counts).sort((a, b) => b[1] - a[1]).map(([k, n]) => `${n} ${k}`);
  return `NOTHING LEFT on the board that this sprint can work on${parts.length ? `: ${parts.join(' · ')}` : ''}.`;
}


// ---------- the sprint's record in its PR (claude-workflow#14) ----------
// The PR is the sprint: started again after a checkpoint, on this machine or
// another, with the state file lost or expired, `start` carries on the same
// sprint from what its PR's body holds. The record is a hidden comment at the
// end of the body sprint.mjs already owns, rewritten with it every time.

/** What a sprint keeps across a restart; the flags (queue, lines, keep-going…) are the new start's. */
export const RECORD_KEYS = ['startedAt', 'title', 'intro', 'done', 'skipped', 'handedOff', 'leftForWatched', 'questions', 'answersSeen', 'approvals', 'outsideOk', 'permissionAsks', 'resets', 'compactions', 'rules', 'pr', 'ended'];
const RECORD_RE = /<!-- sprint-record ([A-Za-z0-9+/=]+) -->/;

/** The readings worth keeping: the first, each checkpoint and the last (the usage section's lines). */
export function keptReadings(readings = []) {
  const first = readings[0], last = readings.at(-1);
  return [...new Set([first, ...readings.filter(r => r !== first && r.step === 'checkpoint'), last])].filter(Boolean);
}

/** The hidden block for the PR body. */
export function sprintRecord(s) {
  const r = {};
  for (const k of RECORD_KEYS) if (s?.[k] != null) r[k] = s[k];
  r.readings = keptReadings(s?.readings);
  // Only what a restart needs: gh pr create refuses a body over 65,536 characters, and a long
  // sprint's second PR could not be opened (0.42.1). What an earlier, merged PR held is merged.
  if (r.done) r.done = r.done.filter(d => d.repo || d.pr == null || d.pr === r.pr);
  // A whole request is long: only the newest unanswered ones keep theirs, for a late allow. Without
  // it nothing matches, and the request is asked again.
  if (r.permissionAsks) {
    const open = new Set(r.permissionAsks.filter(a => a.status === 'no-answer').slice(-5).map(a => a.id));
    r.permissionAsks = r.permissionAsks.map(({ key, ...a }) => (key != null && open.has(a.id) ? { ...a, key } : a));
  }
  return `<!-- sprint-record ${Buffer.from(JSON.stringify(r), 'utf8').toString('base64')} -->`;
}

/** The record in a PR body, or null (none, or unreadable). */
export function readRecord(body) {
  const m = String(body || '').match(RECORD_RE);
  if (!m) return null;
  try { const r = JSON.parse(Buffer.from(m[1], 'base64').toString('utf8')); return r && typeof r === 'object' ? r : null; } catch { return null; }
}

/**
 * Of the person's open PRs ({number, headRefName, body, updatedAt}), the sprint
 * to carry on: an open sprint/ PR whatever its record says (unended first,
 * then ended, then one with no record; the latest of each)
 * (claude-workflow#15). An ended sprint whose PR is still open is carried on, not
 * started again beside it; a PR from before records (no block) is carried on too,
 * with a fresh record. Only start --new makes a second sprint PR.
 */
export function resumableSprint(prs = []) {
  return prs
    .filter(p => String(p.headRefName || '').startsWith('sprint/'))
    .map(p => ({ ...p, record: readRecord(p.body) }))
    // A running or paused sprint first, then an ended one, then one with no record; the latest of each.
    .map(p => ({ ...p, rank: !p.record ? 2 : p.record.ended ? 1 : 0 }))
    .sort((a, b) => a.rank - b.rank || String(b.updatedAt || '').localeCompare(String(a.updatedAt || '')))
    .map(({ rank, ...p }) => p)[0] || null;
}

/** A new start's state with the record put back: its history, the new flags, its readings after the old. */
export function resumeState(record, fresh, pr) {
  const s = { ...fresh };
  for (const k of RECORD_KEYS) if (record?.[k] != null) s[k] = record[k];
  delete s.ended;
  s.pr = pr ?? record?.pr ?? null;
  s.done = (s.done || []).map(d => (d.pr == null && !d.repo ? { ...d, pr: s.pr } : d));
  s.skipped = s.skipped || [];
  s.readings = [...keptReadings(record?.readings), ...(fresh.readings || [])];
  s.resumedAt = fresh.startedAt;
  return s;
}

// ---------- the checkpoint's CI result (claude-workflow#12) ----------
const RED = new Set(['failure', 'timed_out', 'action_required', 'startup_failure']);

/**
 * What the PR's check runs say, from GitHub's check-runs list: { state, line }. state: 'none' (CI is off or
 * has not started), 'pending', 'failed' or 'passed'. A job run again counts by its latest run. line is null
 * when there is nothing to say.
 */
export function ciResult(runs = []) {
  const latest = new Map();
  for (const r of runs) { const was = latest.get(r.name); if (!was || String(r.started_at || '') >= String(was.started_at || '')) latest.set(r.name, r); }
  // A skipped check says nothing (a running sprint's pushes skip CI on purpose).
  const all = [...latest.values()].filter(r => r.conclusion !== 'skipped');
  if (!all.length) return { state: 'none', line: null };
  const red = all.filter(r => r.status === 'completed' && RED.has(r.conclusion));
  if (red.length) return { state: 'failed', line: red.map(r => `CI FAILED: ${r.name}${r.html_url ? ` ${r.html_url}` : ''}`).join('\n') };
  const waiting = all.filter(r => r.status !== 'completed').length;
  if (waiting) return { state: 'pending', line: `CI: ${waiting} of ${all.length} check(s) still running; leave it, the next wake reads the result` };
  const passed = all.filter(r => r.conclusion === 'success').length;
  return { state: 'passed', line: `CI: ${passed} check(s) passed${passed < all.length ? `, ${all.length - passed} cancelled or neutral` : ''}` };
}

/**
 * Why the sprint's own PR can't be merged at `commit` yet, or null. Stricter than ciResult: no checks at all, or
 * one that was cancelled, has shown nothing.
 */
export function ownMergeBlock(commit, head, runs = []) {
  if (commit !== head) return `its newest commit is ${String(head).slice(0, 7) || 'unknown'}, not ${commit.slice(0, 7)}`;
  const r = ciResult(runs);
  if (r.state === 'none') return 'no check has run on that commit';
  if (r.state !== 'passed') return r.line;
  // Each job by its newest run, as ciResult counts them
  const newest = new Map();
  for (const c of runs) { const was = newest.get(c.name); if (!was || String(c.started_at || '') >= String(was.started_at || '')) newest.set(c.name, c); }
  const odd = [...newest.values()].filter(c => !['success', 'neutral', 'skipped'].includes(c.conclusion));
  return odd.length ? `${odd.map(c => `${c.name} was ${c.conclusion}`).join(', ')}` : null;
}

// ---------- fewer writes to GitHub (claude-workflow#13) ----------
export const BODY_EVERY_MS = 3 * 60000;

/** True when the running PR's body may be written again; sooner, it waits for the hook or the next step. */
export const bodyDue = (lastAt, now = Date.now()) => !lastAt || now - Date.parse(lastAt) >= BODY_EVERY_MS;

/** The label changes a PR needs for `on` to be there and `off` not: no write for what is already so. */
export const labelChanges = (have = [], on, off) => ({ add: !have.includes(on), remove: have.includes(off) });

/** True when a PR body on GitHub already says this (line endings and outer space aside). */
export const sameBody = (a, b) => String(a ?? '').replace(/\r\n/g, '\n').trim() === String(b ?? '').replace(/\r\n/g, '\n').trim();

/** Finished issues whose PR line or In Review move GitHub has not taken yet, unless tried within a minute. */
export const owedReviews = (done = [], now = Date.now()) => done.filter(d => d.owed && now - Date.parse(d.owed.at || 0) >= 60000);

// ---------- checks that can fail (claude-workflow#11) ----------
/** The checks (config CHECKS: [{ paths, run, name }]) a change to `files` must pass: those whose paths match one. */
export function checksFor(checks = [], files = []) {
  return checks.filter(c => !c.paths || files.some(f => new RegExp(c.paths).test(f)));
}

/**
 * The longest wait between two wakes, in seconds (the owner, 2026-12-24: the prompt cache is always kept warm).
 * The cache lasts an hour from the last request; a 55-minute wait came back after 55.9, so 50 leaves room for a late wake.
 */
export const CACHE_WAIT = 3000;

/**
 * How long a /loop sprint with nothing left waits: half an hour, and 50 minutes once DRY_AFTER wakes in
 * a row found nothing new (the prompt cache lasts an hour). It never ends by itself.
 */
export const DRY_AFTER = 4;
export const dryWake = dry => (dry >= DRY_AFTER ? CACHE_WAIT : 1800);

/** Seconds between the wakes of a wound-down /loop sprint: they only keep the prompt cache (an hour) warm. */
export const WOUND_DOWN_WAKE = CACHE_WAIT;

/**
 * What `next` says once the person asked to wind down: finish, checkpoint, and then, under /loop only,
 * keep waking with nothing new started (claude-workflow#33). [lines]
 */
export function windDownLines({ windDown, current = null, loop = false, pausedAt = null } = {}, clockOf = iso => new Date(iso).toLocaleTimeString()) {
  if (!windDown) return [];
  const asked = `asked ${clockOf(windDown.at)}`;
  if (current) return [`WIND DOWN: ${asked}. Start no new issue; finish #${current.n}, then checkpoint.`];
  if (!pausedAt || !(Date.parse(pausedAt) >= Date.parse(windDown.at))) return [`WIND DOWN: ${asked}. Start no new issue; checkpoint now${loop ? ` (--wake-in ${WOUND_DOWN_WAKE}), then keep waking` : ''}.`];
  if (!loop) return [`WOUND DOWN: ${asked}, and checkpointed. Run \`sprint.mjs end\`.`];
  return [
    `WOUND DOWN: ${asked}, and checkpointed. Nothing new until the person says so (a new sprint command, or \`wind-down --undo\` on their word).`,
    `WAKE: run \`sprint.mjs wake ${WOUND_DOWN_WAKE}\`, then ScheduleWakeup delaySeconds=${WOUND_DOWN_WAKE} (it keeps the prompt cache warm; only "stop" or "end", or closing the session, ends it)`,
  ];
}

// ---------- the clarify pass (claude-workflow#17) ----------
export const CLARIFY_MARK = '<!-- sprint-clarify -->';

/**
 * The "Assumptions before building" comment, from [{ assumption, answer, source }] for what the repo answers
 * and [{ assumption, question, default }] for what was asked (question: its number). Throws on a row that says
 * neither, so nothing is assumed in silence.
 */
export function clarifyComment(rows, attribution = '') {
  if (!Array.isArray(rows) || !rows.length) throw new Error('no assumptions: give a list of { assumption, answer, source } or { assumption, question, default }');
  const cell = v => String(v ?? '').replace(/\|/g, '\\|').replace(/\s*\n\s*/g, ' ').trim();
  const lines = [CLARIFY_MARK, '## Assumptions before building', '', '| What the issue leaves open | Built as | Why |', '|---|---|---|'];
  for (const r of rows) {
    if (!r?.assumption) throw new Error('a row has no assumption');
    if (r.answer && r.source) lines.push(`| ${cell(r.assumption)} | ${cell(r.answer)} | ${cell(r.source)} |`);
    else if (r.question && r.default) lines.push(`| ${cell(r.assumption)} | ${cell(r.default)} (for now) | Asked as decision ${cell(r.question)} on the sprint's PR |`);
    else throw new Error(`"${cell(r.assumption)}" needs an answer with its source, or a question number with the default built meanwhile`);
  }
  lines.push('', 'Say here if one of these is wrong.');
  if (attribution) lines.push('', attribution);
  return lines.join('\n');
}

/** True when an issue of these labels gets a clarify pass before it is built. */
export const needsClarify = labels => labels.some(l => ['size:M', 'size:L', 'size:XL'].includes(l.name ?? l));

// ---------- a conflict with main (claude-workflow#16) ----------
export const LOCK_FILE = '.claude/workflow.lock.json';

/** Which side's lock is newer: 'ours', 'theirs', or null when one cannot be read or they are the same version. */
export function newerLock(ours, theirs) {
  const version = text => { try { return JSON.parse(text).version.split('.').map(Number); } catch { return null; } };
  const a = version(ours), b = version(theirs);
  if (!a || !b) return null;
  for (let i = 0; i < 3; i++) if ((a[i] || 0) !== (b[i] || 0)) return (a[i] || 0) > (b[i] || 0) ? 'ours' : 'theirs';
  return null;
}

/**
 * What to do about a merge that conflicts in `files`: { take } when only the sync's lock does and one side is
 * newer (that side is right), else { say }: the message for the person.
 */
export function conflictPlan(files, { ours, theirs, synced = [], prefix = '' } = {}) {
  if (files.length === 1 && files[0] === LOCK_FILE) { const take = newerLock(ours, theirs); if (take) return { take }; }
  const generated = files.length > 0 && files.every(f => f === LOCK_FILE || synced.includes(f));
  return { say: `merging origin/main conflicts in ${files.join(', ') || 'files git did not name'}. The merge was undone; nothing changed. ${generated
    ? `These are all written by claude-workflow's sync: run git merge origin/main, take main's side of each (git checkout --theirs -- <file>), commit, then run the ${prefix ? `${prefix}-workflow-sync skill's check` : 'sync\'s check'}.`
    : 'Resolve it by hand (git merge origin/main), then start again.'}` };
}
