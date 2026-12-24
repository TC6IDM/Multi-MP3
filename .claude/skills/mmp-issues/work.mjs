// Start and finish work on a issue of this repo (config.mjs NAME), the same way every time.
//
//   node .claude/skills/<prefix>-issues/work.mjs start 65 [--to <login>]
//     Assigns the issue to the person (default: whoever this machine's gh is signed in as),
//     moves its board card to In Progress, and comments who started it.
//     In a public repo it refuses an issue the owner did not open (exit 4) until --approved, which
//     is only for after the owner's own yes to that issue.
//   node .claude/skills/<prefix>-issues/work.mjs read 65 [--outside]
//     The issue (or PR) and its comments. In a public repo, what people without write access wrote is
//     withheld: only who and where. --outside shows it, fenced, for after the owner's yes to it.
//   node .claude/skills/<prefix>-issues/work.mjs review 65 --note "What changed, where; PR #N"
//     The work is finished and pushed, waiting for its PR to merge: comments the note,
//     keeps the issue open and moves the card to In Review. The merge closes it (the PR
//     says `Fixes #65`) and the board's "Item closed" workflow moves it to Done.
//   node .claude/skills/<prefix>-issues/work.mjs done 65 --note "What changed, where"
//     For work with no PR to wait for (accounts, decisions, research), or to close by hand:
//     comments the note, closes the issue as completed, moves the card to Done,
//     and closes the parent too when this was its last open sub-issue.
//   node .claude/skills/<prefix>-issues/work.mjs handoff 65 --note "What Claude built; what is left, for whom"
//     Claude's part of a shared or owner's issue is done and the rest needs a person (a decision,
//     a real-world step): comments the note, labels it status:claude-part-done so no sprint takes
//     it again until that label comes off, keeps it open and moves the card to the column the
//     board's rules give it: Awaiting decision for a prepared decision, otherwise Todo.
//   node .claude/skills/<prefix>-issues/work.mjs tidy
//     Moves the card of every closed issue that is not on Done to Done, and closes every
//     open parent whose sub-issues are all closed (a merge closes sub-issues, never their
//     parent). Run it after opening a PR and after a merge.
//     First it closes what no merge ever will: an issue In Review for a day or more that no open PR
//     names and whose own PRs are merged (a decision built elsewhere, research).
//     Also assigns sub-issues from their parent (assign-down, below).
//     Then the Ready column (ready, below), and the board's "Blocked on" field (blocked-sheet.mjs:
//     only the cards whose value changed; BLOCKED.field = false in config.mjs switches it off).
//   node .claude/skills/<prefix>-issues/work.mjs ready
//     Moves every card a keep-going sprint can work on (open, not a parent or the Inbox, no
//     status: label, no open blocked-by link, whoever's it is) to Ready, every card whose next
//     step is a person's decision (status:needs-decision, or a type:decision Claude prepared) to
//     Awaiting decision, and a card that stopped qualifying back to Todo. Uses the Status
//     options "Ready" and "Awaiting decision" the board has (added by hand once); none: says so.
//     A decision someone answered ("Decided …" from the owner or a collaborator) loses its
//     waiting label (status:needs-decision / status:claude-part-done) and goes to Ready.
//     An open parent whose sub-issues are all In Review (or closed) moves to In Review.
//   node .claude/skills/<prefix>-issues/work.mjs ready 65
//     Only that issue, with no pass over the board: to Ready when a sprint can take it. A new
//     issue goes there at once (create-issues.mjs runs it), not at the next tidy. --release: a
//     sprint skipped it, so an In Progress card goes back to Ready (or Todo) too.
//   node .claude/skills/<prefix>-issues/work.mjs assign-down [65]
//     Whoever a parent is assigned to owns its sub-issues: every open issue nobody is assigned to
//     gets the assignees of the nearest assigned parent above it, at any depth (only under #65 if
//     given). Never replaces an assignee. `start` on a parent and `tidy` run it too.
//   node .claude/skills/<prefix>-issues/work.mjs device-pass 65 --note "iPhone 15, iOS 26: all three steps"
//     Someone tried it on a real device (or the live site): the "not yet checked" label (config.mjs
//     DEVICE_LABEL, put on by `sprint.mjs finish --needs-device`) comes off, DEVICE_CHECKED_LABEL
//     goes on, and the note is a comment. A closed issue stays closed.
//   node .claude/skills/<prefix>-issues/work.mjs device-fail 65 --note "what happened, on what"
//     It did not work there: a bug issue is made that names #65, and #65 keeps its label.
//   Add --dry to print what would happen without changing anything.
import { gh as ghRun, ghRateLimited } from './gh.mjs';
import { readBoard, saveBoard, forgetBoard } from './board-cache.mjs';
import * as config from './config.mjs';

import { REPO, REPO_NAME, OWNER, PROJECT } from './config.mjs';
import { READY, AWAITING, readyMoves, isDecided, answeredLabels, parentReviewMoves, isReady, awaitsDecision, columnFor, outsideWhy, readThread, finishedReviews } from './ready-rules.mjs';
const pause = ms => Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms);
const args = process.argv.slice(2);
const [action, numberArg] = args;
const opt = name => { const i = args.indexOf(`--${name}`); return i >= 0 ? args[i + 1] : undefined; };
const dry = args.includes('--dry');
const number = Number(numberArg);
const gh = (list, options) => ghRun(list, options);
const ghJson = list => JSON.parse(gh(list));
const run = (what, list, options) => { console.log(`${dry ? '[dry] ' : ''}${what}`); if (!dry) gh(list, options); };

// Whoever a parent is assigned to also owns its sub-issues: every open issue with nobody assigned
// gets the assignees of the nearest assigned issue above it (any depth). Never replaces or removes
// an assignee. `under` limits it to one parent's tree.
function assignDown(under) {
  const q = `query($after:String){ repository(owner:"${OWNER}", name:"${REPO_NAME}"){ issues(states:OPEN, first:100, after:$after){
    pageInfo { hasNextPage endCursor } nodes { number parent { number } assignees(first:10){ nodes { login } } } } } }`;
  const tree = new Map();
  let after = null;
  do {
    const list = ['api', 'graphql', '-f', `query=${q}`];
    if (after) list.push('-f', `after=${after}`);
    const page = ghJson(list).data.repository.issues;
    for (const n of page.nodes) tree.set(n.number, { parent: n.parent?.number ?? null, assignees: n.assignees.nodes.map(a => a.login) });
    after = page.pageInfo.hasNextPage ? page.pageInfo.endCursor : null;
  } while (after);
  let changed = 0;
  for (const [n, it] of tree) {
    if (it.assignees.length) continue;
    let from = null, inside = under === undefined;
    for (let at = it.parent, depth = 0; at && depth < 10; at = tree.get(at)?.parent, depth++) {
      if (at === under) inside = true;
      if (!from && tree.get(at)?.assignees.length) from = at;
    }
    if (!from || !inside) continue;
    const who = tree.get(from).assignees;
    run(`#${n}: assign ${who.join(', ')} (from #${from})`, ['issue', 'edit', String(n), '--repo', REPO, ...who.flatMap(w => ['--add-assignee', w])]);
    if (!dry) it.assignees = [...who];
    changed += 1;
  }
  console.log(changed ? `${changed} sub-issue(s) assigned from their parent` : 'every sub-issue of an assigned parent is already assigned');
}

// Finished issues no merge will close (finishedReviews in ready-rules.mjs): closed here, before the
// cards move to Done and the parents are looked at.
function closeFinished() {
  const q = `query($o:String!,$n:Int!,$after:String){ user(login:$o){ projectV2(number:$n){
    items(first:100, after:$after){ pageInfo { hasNextPage endCursor }
      nodes { isArchived fieldValueByName(name:"Status"){ ... on ProjectV2ItemFieldSingleSelectValue { name } }
        content { ... on Issue { number state labels(first:30){ nodes { name } } subIssuesSummary { total completed }
          comments(last:20){ nodes { body authorAssociation createdAt } } } } } } } } }`;
  let after = null;
  const items = [];
  do {
    const list = ['api', 'graphql', '-f', `query=${q}`, '-f', `o=${OWNER}`, '-F', `n=${PROJECT}`];
    if (after) list.push('-f', `after=${after}`);
    const page = ghJson(list).data.user.projectV2.items;
    for (const { isArchived, fieldValueByName, content: c } of page.nodes) {
      if (isArchived || !c?.number || fieldValueByName?.name !== 'In Review') continue;
      items.push({ n: c.number, state: c.state, status: 'In Review', labels: c.labels.nodes.map(l => l.name),
        openSubIssues: (c.subIssuesSummary?.total || 0) - (c.subIssuesSummary?.completed || 0), comments: c.comments.nodes });
    }
    after = page.pageInfo.hasNextPage ? page.pageInfo.endCursor : null;
  } while (after);
  if (!items.length) return;
  const openPrText = ghJson(['pr', 'list', '--repo', REPO, '--state', 'open', '--limit', '200', '--json', 'title,body']).map(p => `${p.title}\n${p.body}`).join('\n');
  const states = new Map();
  const prState = pr => {
    if (!states.has(pr)) { try { states.set(pr, ghJson(['pr', 'view', String(pr), '--repo', REPO, '--json', 'state']).state); } catch { states.set(pr, null); } }
    return states.get(pr);
  };
  for (const n of finishedReviews(items, { openPrText, prState })) {
    run(`close #${n} (in review, nothing left to merge)`, ['issue', 'close', String(n), '--repo', REPO, '--reason', 'completed', '--comment', '**Done.** In review for a day with nothing left to merge, so it closes by itself. Reopen it if something is missing.']);
  }
}

// The board's Ready and Awaiting decision columns (#1372 in PTrainr, ready-rules.mjs): every
// card a keep-going sprint can work on goes to Ready, every card waiting on a person's decision
// to Awaiting decision, and back to Todo once neither holds.
// The Status field needs a "Ready" option, added once by hand in the project's settings
// (rewriting the field's options through the API can clear every card's Status).
function readyPass() {
  const q = `query($o:String!,$n:Int!,$after:String){ user(login:$o){ projectV2(number:$n){ id
    field(name:"Status"){ ... on ProjectV2SingleSelectField { id options { id name } } }
    items(first:100, after:$after){ pageInfo { hasNextPage endCursor }
      nodes { id isArchived fieldValueByName(name:"Status"){ ... on ProjectV2ItemFieldSingleSelectValue { name } }
        content { ... on Issue { number state author { login } repository { isPrivate } labels(first:30){ nodes { name } } subIssuesSummary { total completed } issueDependenciesSummary { blockedBy }
          subIssues(first:50){ nodes { number state } } comments(last:20){ nodes { body authorAssociation } } } } } } } } }`;
  let after = null, project;
  const items = [];
  do {
    const list = ['api', 'graphql', '-f', `query=${q}`, '-f', `o=${OWNER}`, '-F', `n=${PROJECT}`];
    if (after) list.push('-f', `after=${after}`);
    project = ghJson(list).data.user.projectV2;
    for (const item of project.items.nodes) {
      const c = item.content;
      if (item.isArchived || !c?.number) continue;
      items.push({ id: item.id, n: c.number, state: c.state, status: item.fieldValueByName?.name ?? null, outside: Boolean(outsideWhy({ author: c.author?.login, owner: OWNER, isPrivate: c.repository?.isPrivate })),
        labels: c.labels.nodes.map(l => l.name), openSubIssues: (c.subIssuesSummary?.total || 0) - (c.subIssuesSummary?.completed || 0), openBlockers: c.issueDependenciesSummary?.blockedBy || 0,
        subIssues: (c.subIssues?.nodes || []).map(s => ({ n: s.number, state: s.state })), decided: isDecided(c.comments?.nodes || []) });
    }
    after = project.items.pageInfo.hasNextPage ? project.items.pageInfo.endCursor : null;
  } while (after);
  const options = new Map(project.field.options.map(o => [o.name, o.id]));
  // Parents whose work is all In Review go there too (the owner, 2026-12-06).
  const byNumber = new Map(items.map(i => [i.n, i]));
  if (options.has('In Review')) {
    for (const m of parentReviewMoves(items, n => byNumber.get(n)?.status ?? null)) {
      run(`#${m.n}: ${m.from} -> In Review (every sub-issue is In Review or closed)`, ['project', 'item-edit', '--id', m.id, '--project-id', project.id, '--field-id', project.field.id, '--single-select-option-id', options.get('In Review')]);
      if (!dry) { byNumber.get(m.n).status = 'In Review'; pause(250); }
    }
  }
  // Answered decisions are ready to work on: their waiting label comes off.
  for (const item of items) {
    const drop = answeredLabels(item);
    if (!drop.length) continue;
    run(`#${item.n}: decided, so ${drop.join(' and ')} off`, ['issue', 'edit', String(item.n), '--repo', REPO, ...drop.flatMap(l => ['--remove-label', l])]);
    item.labels = item.labels.filter(l => !drop.includes(l));
  }
  if (!options.has(READY) && !options.has(AWAITING)) { console.log(`Ready column: the Status field has no "${READY}" or "${AWAITING}" option yet; add them in the project's settings to use them`); return; }
  const moves = readyMoves(items, [READY, AWAITING].filter(c => options.has(c)));
  for (const m of moves) {
    run(`#${m.n}: ${m.from} -> ${m.to}`, ['project', 'item-edit', '--id', m.id, '--project-id', project.id, '--field-id', project.field.id, '--single-select-option-id', options.get(m.to)]);
    if (!dry) pause(250); // many edits at once trip GitHub's secondary rate limit
  }
  const now = i => moves.find(m => m.id === i.id)?.to ?? i.status;
  console.log(`Ready column: ${moves.length ? `${moves.length} card(s) moved, ` : ''}${items.filter(i => now(i) === READY).length} ready for a sprint, ${items.filter(i => now(i) === AWAITING).length} awaiting a decision`);
}

if (action === 'ready' && !Number.isInteger(number)) {
  readyPass();
  process.exit(0);
}

if (action === 'read' && Number.isInteger(number)) {
  const thread = ghJson(['api', `repos/${REPO}/issues/${number}`]);
  const comments = ghJson(['api', '--paginate', '--slurp', `repos/${REPO}/issues/${number}/comments?per_page=100`]).flat();
  let isPrivate = false;
  try { isPrivate = ghJson(['repo', 'view', REPO, '--json', 'isPrivate']).isPrivate; } catch { /* unknown counts as public */ }
  console.log(readThread({ issue: thread, comments, owner: OWNER, isPrivate, outside: args.includes('--outside') }));
  process.exit(0);
}

if (action === 'assign-down') {
  assignDown(Number.isInteger(number) ? number : undefined);
  process.exit(0);
}

if (action === 'tidy') {
  assignDown();
  try { closeFinished(); } catch (e) { console.log(`(finished issues were not closed: ${String(e.message).split('\n')[0]})`); }
  const q = `query($o:String!,$n:Int!,$after:String){ user(login:$o){ projectV2(number:$n){ id
    field(name:"Status"){ ... on ProjectV2SingleSelectField { id options { id name } } }
    items(first:100, after:$after){ pageInfo { hasNextPage endCursor }
      nodes { id content { ... on Issue { number state } } fieldValueByName(name:"Status"){ ... on ProjectV2ItemFieldSingleSelectValue { name } } } } } } }`;
  let after = null, moved = 0, project;
  do {
    const list = ['api', 'graphql', '-f', `query=${q}`, '-f', `o=${OWNER}`, '-F', `n=${PROJECT}`];
    if (after) list.push('-f', `after=${after}`);
    project = ghJson(list).data.user.projectV2;
    const done = project.field.options.find(o => o.name === 'Done');
    for (const item of project.items.nodes) {
      const status = item.fieldValueByName?.name;
      if (item.content?.state !== 'CLOSED' || status === 'Done') continue;
      run(`#${item.content.number}: ${status || 'no status'} -> Done`, ['project', 'item-edit', '--id', item.id, '--project-id', project.id, '--field-id', project.field.id, '--single-select-option-id', done.id], { repeatable: true });
      moved += 1;
    }
    after = project.items.pageInfo.hasNextPage ? project.items.pageInfo.endCursor : null;
  } while (after);
  console.log(moved ? `${moved} card(s) moved to Done` : 'every closed issue is already on Done');
  // Parents whose every sub-issue is closed.
  const pq = `query($o:String!,$r:String!,$after:String){ repository(owner:$o,name:$r){ issues(states:OPEN, first:100, after:$after){
    pageInfo { hasNextPage endCursor } nodes { number subIssuesSummary { total completed } } } } }`;
  let pAfter = null, closedParents = 0;
  do {
    const list = ['api', 'graphql', '-f', `query=${pq}`, '-f', `o=${OWNER}`, '-f', `r=${REPO_NAME}`];
    if (pAfter) list.push('-f', `after=${pAfter}`);
    const page = ghJson(list).data.repository.issues;
    for (const p of page.nodes) {
      const s = p.subIssuesSummary;
      if (!s.total || s.completed < s.total) continue;
      run(`close parent #${p.number} (all ${s.total} sub-issues closed)`, ['issue', 'close', String(p.number), '--repo', REPO, '--reason', 'completed', '--comment', 'All sub-issues are done.']);
      closedParents += 1;
    }
    pAfter = page.pageInfo.hasNextPage ? page.pageInfo.endCursor : null;
  } while (pAfter);
  if (closedParents) console.log(`${closedParents} parent(s) closed; run tidy again to move their cards to Done`);
  archiveFinishedFamilies();
  try { readyPass(); } catch (e) { console.log(`(the Ready column was not updated: ${String(e.message).split('\n')[0]})`); }
  // The board's "Blocked on" field, only the cards whose value changed (claude-workflow#27).
  try { const b = await import('./blocked-sheet.mjs'); console.log(b.syncField(b.readRows(), { dry })); }
  catch (e) { console.log(`(the Blocked on field was not updated: ${String(e.message).split('\n')[0]})`); }
  process.exit(0);
}

// Done work leaves the board's views (maintainer, 2026-11-12: "we don't need to
// see them in the overview"): every closed issue is archived, whether it stands
// alone, sits under a parent still open, ends a finished family, or was closed
// with sub-issues still open (maintainer, 2026-11-13: #296 stayed in Now's Done
// column while #300 and #301 were open; those keep their own cards). A parent's progress bar still counts its archived
// sub-issues (GitHub keeps that on the issue). Archived, not deleted: the
// project's "Archived items" puts a card back.
function archiveFinishedFamilies() {
  const q = `query($o:String!,$n:Int!,$after:String){ user(login:$o){ projectV2(number:$n){
    items(first:100, after:$after){ pageInfo { hasNextPage endCursor }
      nodes { id isArchived content { ... on Issue { number state } } } } } } }`;
  const finished = issue => issue.state === 'CLOSED';
  let after = null, archived = 0;
  do {
    const list = ['api', 'graphql', '-f', `query=${q}`, '-f', `o=${OWNER}`, '-F', `n=${PROJECT}`];
    if (after) list.push('-f', `after=${after}`);
    const items = ghJson(list).data.user.projectV2.items;
    for (const item of items.nodes) {
      const issue = item.content;
      if (item.isArchived || !issue?.number || !finished(issue)) continue;
      run(`#${issue.number}: archived (done)`, ['project', 'item-archive', PROJECT, '--owner', OWNER, '--id', item.id], { repeatable: true });
      archived += 1;
    }
    after = items.pageInfo.hasNextPage ? items.pageInfo.endCursor : null;
  } while (after);
  console.log(archived ? `${archived} done card(s) archived` : 'nothing done left on the board');
}

// Every action handled below the issue lookup (claude-workflow#5: handoff was missing,
// so every sprint handoff stopped here with the usage line).
export const ISSUE_ACTIONS = ['start', 'review', 'done', 'handoff', 'ready', 'device-pass', 'device-fail'];
if (!ISSUE_ACTIONS.includes(action) || !Number.isInteger(number)) {
  console.error('usage: work.mjs read <issue> [--outside] | start <issue> [--to <login>] | review <issue> --note "…" | done <issue> --note "…" | handoff <issue> --note "…" | device-pass <issue> --note "…" | device-fail <issue> --note "…" | tidy | ready | assign-down [issue]  [--dry]');
  process.exit(1);
}

const issue = ghJson(['issue', 'view', String(number), '--repo', REPO, '--json', 'number,title,state,url,assignees']);
console.log(`#${issue.number} ${issue.title} (${issue.state})`);

// The issue's card on the board, and the Status field.
function setStatus(name) {
  // The ids from an earlier move, when there are any: one write instead of a read and a write (claude-workflow#13).
  const board = dry ? { items: {} } : readBoard();
  if (board.projectId && board.items[number] && board.status?.options?.[name]) {
    try {
      run(`board: ${name}`, ['project', 'item-edit', '--id', board.items[number], '--project-id', board.projectId, '--field-id', board.status.id, '--single-select-option-id', board.status.options[name]], { repeatable: true });
      return true;
    } catch (e) {
      if (ghRateLimited(`${e.stderr || ''} ${e.message}`)) throw e;
      forgetBoard(); // the card was archived, or taken off the board and added again: look it up
    }
  }
  const q = `query($o:String!,$n:Int!,$r:String!,$i:Int!){
    user(login:$o){ projectV2(number:$n){ id field(name:"Status"){ ... on ProjectV2SingleSelectField { id options { id name } } } } }
    repository(owner:$o,name:$r){ issue(number:$i){ projectItems(first:10, includeArchived:true){ nodes { id isArchived project { number } } } } } }`;
  const d = ghJson(['api', 'graphql', '-f', `query=${q}`, '-f', `o=${OWNER}`, '-F', `n=${PROJECT}`, '-f', `r=${REPO_NAME}`, '-F', `i=${number}`]).data;
  const project = d.user.projectV2, field = project.field;
  let item = d.repository.issue.projectItems.nodes.find(n => String(n.project.number) === PROJECT);
  if (!item) {
    if (dry) { console.log('[dry] add to the board'); return; }
    item = ghJson(['project', 'item-add', PROJECT, '--owner', OWNER, '--url', issue.url, '--format', 'json']);
  }
  // tidy archives every closed card; a reopened issue's card comes back first
  // (an archived card can't be edited).
  if (item.isArchived) run('board: unarchive', ['project', 'item-archive', PROJECT, '--owner', OWNER, '--id', item.id, '--undo']);
  if (!dry) saveBoard({ projectId: project.id, status: { id: field.id, options: Object.fromEntries(field.options.map(o => [o.name, o.id])) }, items: { [number]: item.id } });
  const option = field.options.find(o => o.name === name);
  if (!option) { console.log(`board: no "${name}" column; add it in the project's settings to use it`); return false; }
  run(`board: ${name}`, ['project', 'item-edit', '--id', item.id, '--project-id', project.id, '--field-id', field.id, '--single-select-option-id', option.id], { repeatable: true });
  return true;
}

// What the Ready rules need to know about this issue (ready-rules.mjs), and its column.
function readyFacts() {
  const q = `query($o:String!,$r:String!,$i:Int!){ repository(owner:$o,name:$r){ isPrivate issue(number:$i){ state author { login } labels(first:30){ nodes { name } }
    subIssuesSummary { total completed } issueDependenciesSummary { blockedBy }
    comments(last:50){ nodes { authorAssociation body } }
    projectItems(first:10){ nodes { project { number } fieldValueByName(name:"Status"){ ... on ProjectV2ItemFieldSingleSelectValue { name } } } } } } }`;
  const repo = ghJson(['api', 'graphql', '-f', `query=${q}`, '-f', `o=${OWNER}`, '-f', `r=${REPO_NAME}`, '-F', `i=${number}`]).data.repository;
  const c = repo.issue;
  const status = c.projectItems.nodes.find(n => String(n.project.number) === PROJECT)?.fieldValueByName?.name ?? null;
  return { status, item: { state: c.state, outside: Boolean(outsideWhy({ author: c.author?.login, owner: OWNER, isPrivate: repo.isPrivate })), labels: c.labels.nodes.map(l => l.name), openSubIssues: (c.subIssuesSummary?.total || 0) - (c.subIssuesSummary?.completed || 0),
    openBlockers: c.issueDependenciesSummary?.blockedBy || 0, decided: isDecided(c.comments?.nodes || []) } };
}

if (action === 'start') {
  const { author } = ghJson(['issue', 'view', String(number), '--repo', REPO, '--json', 'author']);
  if (!args.includes('--approved') && outsideWhy({ author: author?.login, owner: OWNER })) {
    const { isPrivate } = ghJson(['repo', 'view', REPO, '--json', 'isPrivate']);
    const why = outsideWhy({ author: author?.login, owner: OWNER, isPrivate });
    if (why) { console.log(`#${number} was ${why}: not started. Tell the owner, and start it with --approved only after their yes.`); process.exit(4); }
  }
  const who = opt('to') || gh(['api', 'user', '--jq', '.login']);
  if (issue.state !== 'OPEN') run('reopen', ['issue', 'reopen', String(number), '--repo', REPO]);
  if (!issue.assignees.some(a => a.login === who)) run(`assign ${who}`, ['issue', 'edit', String(number), '--repo', REPO, '--add-assignee', who]);
  setStatus('In Progress');
  run('comment', ['issue', 'comment', String(number), '--repo', REPO, '--body', `Started by @${who} (with Claude).`]);
  assignDown(number); // a parent's sub-issues are theirs too
} else if (action === 'handoff') {
  const note = opt('note');
  if (!note) { console.error('handoff needs --note "what Claude built; what is left, for whom"'); process.exit(1); }
  const HANDED = 'status:claude-part-done';
  run(`label ${HANDED}`, ['label', 'create', HANDED, '--repo', REPO, '--color', 'bfdadc', '--description', "Claude's part is done; the rest waits on a person", '--force']);
  run(`add ${HANDED}`, ['issue', 'edit', String(number), '--repo', REPO, '--add-label', HANDED]);
  run('comment', ['issue', 'comment', String(number), '--repo', REPO, '--body', `**Claude's part is done; the rest is for a person.** ${note}\n\nTake the \`${HANDED}\` label off when there is more for a sprint to do here.`]);
  // The column the board's rules give it now (claude-workflow#19): a prepared decision goes to
  // Awaiting decision, everything else to Todo. Its card is In Progress (begin), so it is read as unplaced.
  let column = 'Todo';
  try { const { item } = readyFacts(); column = columnFor({ ...item, labels: [...new Set([...item.labels, HANDED])], status: null }); } catch { /* the board's rules are a help: Todo is never wrong */ }
  if (column === READY) column = 'Todo'; // handed back means a person is next, never Ready
  if (!setStatus(column) && column !== 'Todo') setStatus('Todo');
} else if (action === 'review') {
  const note = opt('note');
  if (!note) { console.error('review needs --note "what changed, where, and the PR"'); process.exit(1); }
  if (issue.state !== 'OPEN') run('reopen', ['issue', 'reopen', String(number), '--repo', REPO]);
  // The card first, the comment last: a run that died half way is run again, and never comments twice.
  setStatus('In Review');
  run('comment', ['issue', 'comment', String(number), '--repo', REPO, '--body', `**Done, waiting for the merge.** ${note}`]);
} else if (action === 'device-pass' || action === 'device-fail') {
  const note = opt('note');
  const [owed] = config.DEVICE_LABEL || [];
  if (!owed) { console.error('config.mjs names no DEVICE_LABEL: [name, colour, description]'); process.exit(1); }
  if (!note) { console.error(`${action} needs --note "the device, and what you saw"`); process.exit(1); }
  const has = ghJson(['issue', 'view', String(number), '--repo', REPO, '--json', 'labels']).labels.map(l => l.name);
  if (action === 'device-pass') {
    const [name, color, about] = config.DEVICE_CHECKED_LABEL || ['device:checked', '0e8a16', 'Seen working on a real device'];
    run(`label ${name}`, ['label', 'create', name, '--repo', REPO, '--color', color, '--description', about, '--force']);
    run(`${has.includes(owed) ? `${owed} off, ` : ''}${name} on`, ['issue', 'edit', String(number), '--repo', REPO, '--add-label', name, ...(has.includes(owed) ? ['--remove-label', owed] : [])]);
    run('comment', ['issue', 'comment', String(number), '--repo', REPO, '--body', `**Checked on a real device.** ${note}`]);
  } else {
    const labels = ['type:bug', ...has.filter(l => /^(platform|area|size|P\d$)/.test(l))].filter(l => config.LABELS?.[l] || has.includes(l));
    const body = `Found while checking #${number} on a real device.\n\n${note}\n\n- [ ] Fixed\n- [ ] #${number} checked again (\`work.mjs device-pass ${number}\`)`;
    const title = `${issue.title}: fails on a real device`;
    console.log(`${dry ? '[dry] ' : ''}new bug: ${title} (${labels.join(', ')})`);
    if (!dry) {
      const url = gh(['issue', 'create', '--repo', REPO, '--title', title, '--body', body, ...labels.flatMap(l => ['--label', l])]);
      const bug = url.match(/\/issues\/(\d+)/)?.[1];
      if (PROJECT) { try { gh(['project', 'item-add', PROJECT, '--owner', OWNER, '--url', url]); } catch (e) { console.log(`(add #${bug} to the board by hand: ${String(e.message).split('\n')[0]})`); } }
      run('comment', ['issue', 'comment', String(number), '--repo', REPO, '--body', `**Failed on a real device:** #${bug}. ${note}`]);
      console.log(`#${bug}: ${url}`);
    }
  }
} else if (action === 'ready') {
  const { status, item } = readyFacts();
  // --release: a sprint let go of it (skip), so In Progress no longer holds it.
  const from = args.includes('--release') && status === 'In Progress' ? null : status;
  if (status === READY) console.log(`#${number}: on ${READY} already`);
  else if (isReady(item, from)) setStatus(READY);
  // A card whose next step is a person's choice goes to Awaiting decision now, as the whole-board
  // pass would put it, instead of staying on Todo until then (a board without that option: Todo).
  else if (status !== AWAITING && awaitsDecision(item, from)) { if (!setStatus(AWAITING) && from !== status) setStatus('Todo'); }
  else if (from !== status) setStatus('Todo');
  else console.log(`#${number} stays on ${status ?? 'no column'}: not something a sprint can take now (not opened by the owner, a parent, the Inbox, a status: label, a blocker, or a column a person moved it to)`);
} else {
  const note = opt('note');
  if (!note) { console.error('done needs --note "what changed and where"'); process.exit(1); }
  run('comment', ['issue', 'comment', String(number), '--repo', REPO, '--body', `**Done.** ${note}`]);
  if (issue.state === 'OPEN') run('close', ['issue', 'close', String(number), '--repo', REPO, '--reason', 'completed']);
  setStatus('Done');
  // Close the parent when every one of its sub-issues is now closed.
  const q = `query($r:String!,$o:String!,$i:Int!){ repository(owner:$o,name:$r){ issue(number:$i){ parent { number state subIssues(first:50){ nodes { number state } } } } } }`;
  const parent = ghJson(['api', 'graphql', '-f', `query=${q}`, '-f', `r=${REPO_NAME}`, '-f', `o=${OWNER}`, '-F', `i=${number}`]).data.repository.issue.parent;
  if (parent && parent.state === 'OPEN') {
    const open = parent.subIssues.nodes.filter(s => s.number !== number && s.state === 'OPEN');
    if (open.length === 0) {
      run(`close parent #${parent.number} (all sub-issues done)`, ['issue', 'close', String(parent.number), '--repo', REPO, '--reason', 'completed', '--comment', `All sub-issues are done (last: #${number}).`]);
    } else {
      console.log(`parent #${parent.number} stays open: ${open.map(s => '#' + s.number).join(', ')} left`);
    }
  }
}
