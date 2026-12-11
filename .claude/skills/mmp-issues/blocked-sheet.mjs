#!/usr/bin/env node
// What is blocked, by what exactly, and what is not (claude-workflow#24). Reads the open issues and
// works the answer out from what the board already holds: GitHub's "blocked by" links, "Blocked by …"
// lines in bodies, the status: labels, who: for who can take the rest, and hand-offs
// (status:claude-part-done).
//
//   node blocked-sheet.mjs              # the sheet, as Markdown, to stdout
//   node blocked-sheet.mjs --issue 12   # writes it into that issue's body
//   node blocked-sheet.mjs --issue      # the same, into config.mjs's BLOCKED.issue
//   node blocked-sheet.mjs --json       # the rows, for anything else
//
// Read-only on GitHub except --issue, which replaces the body of the one issue named.
// What is this repo's own (the sheet's issue, who the who: labels are, the issues that stand for an
// account, extra labels that block) is BLOCKED in config.mjs; everything in it is optional.
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { gh } from './gh.mjs';
import * as config from './config.mjs';

const WHO = { 'who:claude': 'Claude', 'who:you': 'the owner', 'who:together': 'together (a real device or an account)' };

/** config.mjs's BLOCKED with every part filled in. */
export function options(blocked = config.BLOCKED) {
  const b = blocked || {};
  return { issue: b.issue || null, who: b.who || WHO, owner: b.owner || 'the owner', issues: b.issues || {}, causes: b.causes || [], labels: b.labels || {}, skip: b.skip || ['inbox', 'status:dashboard'] };
}

export function fetchOpenIssues() {
  const issues = [];
  let after = null;
  do {
    const query = `query($owner:String!,$name:String!,$after:String){repository(owner:$owner,name:$name){issues(states:OPEN,first:100,after:$after){pageInfo{hasNextPage endCursor} nodes{number title body url labels(first:30){nodes{name}} assignees(first:5){nodes{login}} milestone{title} parent{number title state} blockedBy(first:20){nodes{number title state}} subIssuesSummary{total completed}}}}}`;
    const args = ['api', 'graphql', '-f', `query=${query}`, '-f', `owner=${config.OWNER}`, '-f', `name=${config.REPO_NAME}`];
    if (after) args.push('-f', `after=${after}`);
    const page = JSON.parse(gh(args)).data.repository.issues;
    issues.push(...page.nodes);
    after = page.pageInfo.hasNextPage ? page.pageInfo.endCursor : null;
  } while (after);
  return issues;
}

/** "Blocked by …" lines in a body: the text, and the issue numbers it names. */
export function blockedLines(body = '', causes = []) {
  return String(body).split('\n').map(line => line.replace(/^[\s>-]+/, '').replace(/\*\*/g, '').trim())
    .filter(line => /^blocked( by|:)/i.test(line))
    .map(line => ({ text: cause(line.replace(/^blocked( by)?:?\s*/i, ''), causes), refs: [...line.matchAll(/#(\d+)/g)].map(m => Number(m[1])) }));
}

/** A written reason, named the way the sheet groups it: the account or step it waits on, else its first sentence. */
export function cause(text, causes = []) {
  for (const { re, is } of causes) if (new RegExp(re, 'i').test(text)) return is;
  const first = text.split(/(?<=[.;])\s/)[0].replace(/[.;]$/, '');
  return first.length > 100 ? first.slice(0, 99) + '…' : first;
}

/**
 * One issue's row: whether it is blocked, each reason, and who can take it.
 * `openNumbers` is the set of open issue numbers, so a "Blocked by #N" whose #N
 * is closed no longer blocks.
 */
export function classify(issue, openNumbers, titleOf = () => '', opts = options()) {
  const labels = new Set(issue.labels.nodes.map(label => label.name));
  const reasons = [];
  const name = n => opts.issues[n] || `issue #${n}${titleOf(n) ? ` (${titleOf(n)})` : ''}`;
  const seen = new Set();
  for (const blocker of issue.blockedBy?.nodes || []) if (blocker.state === 'OPEN' && !seen.has(blocker.number)) { seen.add(blocker.number); reasons.push(name(blocker.number)); }
  for (const line of blockedLines(issue.body, opts.causes)) {
    const open = line.refs.filter(n => openNumbers.has(n) && !seen.has(n));
    open.forEach(n => { seen.add(n); reasons.push(name(n)); });
    if (!open.length && !line.refs.some(n => seen.has(n)) && (labels.has('status:blocked') || !line.refs.length)) reasons.push(line.text);
  }
  if (labels.has('status:needs-decision')) reasons.push(`a decision by ${opts.owner}`);
  for (const [label, why] of Object.entries(opts.labels)) if (labels.has(label) && !reasons.includes(why)) reasons.push(why);
  if (labels.has('status:blocked') && !reasons.length) reasons.push('marked blocked, reason not written on the issue');
  const who = Object.keys(opts.who).filter(label => labels.has(label)).map(label => opts.who[label]);
  return {
    number: issue.number, title: issue.title, url: issue.url,
    epic: labels.has('type:epic'), inbox: opts.skip.some(label => labels.has(label)),
    blocked: reasons.length > 0, reasons: [...new Set(reasons)],
    handedOff: labels.has('status:claude-part-done'),
    who: who.length ? who : ['nobody named'],
    milestone: issue.milestone?.title || 'no milestone',
    parent: issue.parent?.number || null,
    progress: issue.subIssuesSummary?.total ? `${issue.subIssuesSummary.completed}/${issue.subIssuesSummary.total}` : null,
  };
}

const cell = text => String(text).replace(/\|/g, '\\|').replace(/\n/g, ' ');

export function sheet(rows, now = new Date(), opts = options()) {
  const work = rows.filter(row => !row.epic && !row.inbox);
  const blocked = work.filter(row => row.blocked), free = work.filter(row => !row.blocked);
  const byCause = new Map();
  for (const row of blocked) for (const reason of row.reasons) byCause.set(reason, (byCause.get(reason) || 0) + 1);
  const out = [];
  out.push(`# What is blocked, and by what`, '');
  out.push(`${work.length} open issues (parents, the Inbox and this page not counted): **${blocked.length} blocked**, **${free.length} not blocked**. Refreshed ${now.toISOString().slice(0, 16).replace('T', ' ')} UTC by \`node .claude/skills/${config.PREFIX}-issues/blocked-sheet.mjs --issue <this issue>\`.`, '');
  out.push('## What blocks the most', '', '| Blocked by | Issues |', '|---|---|');
  for (const [reason, count] of [...byCause].sort((a, b) => b[1] - a[1])) out.push(`| ${cell(reason)} | ${count} |`);
  out.push('', '## Blocked', '', '| Issue | Blocked by | Then for | Milestone |', '|---|---|---|---|');
  for (const row of blocked.sort((a, b) => a.milestone.localeCompare(b.milestone) || a.number - b.number)) out.push(`| #${row.number} ${cell(row.title)} | ${cell(row.reasons.join('; '))} | ${cell(row.who.join(', '))} | ${cell(row.milestone)} |`);
  out.push('', '## Not blocked', '');
  const groups = new Map();
  for (const row of free) {
    const who = row.handedOff ? `${row.who.filter(w => w !== 'Claude').join(', ') || opts.owner} (Claude's part done)` : row.who.join(', ');
    if (!groups.has(who)) groups.set(who, []);
    groups.get(who).push(row);
  }
  for (const [who, items] of [...groups].sort((a, b) => b[1].length - a[1].length)) {
    out.push(`**For ${who}** (${items.length})`, '');
    for (const row of items.sort((a, b) => a.number - b.number)) out.push(`- #${row.number} ${row.title} · ${row.milestone}`);
    out.push('');
  }
  const epics = rows.filter(row => row.epic);
  if (epics.length) {
    out.push('## Parents', '');
    for (const row of epics.sort((a, b) => a.number - b.number)) out.push(`- #${row.number} ${row.title}${row.progress ? ` · ${row.progress} sub-issues done` : ''}`);
  }
  return out.join('\n') + '\n';
}

// Whether this file is the one node was asked to run. Comparing
// import.meta.url with "file://" + argv[1] never matched on Windows (file:///C:/…
// against C:\…) or for a path with a space, so the sheet silently did nothing.
export function invokedDirectly(moduleUrl, scriptPath) {
  return Boolean(scriptPath) && moduleUrl === pathToFileURL(resolve(scriptPath)).href;
}

if (invokedDirectly(import.meta.url, process.argv[1])) {
  const args = process.argv.slice(2);
  const issues = fetchOpenIssues();
  const open = new Set(issues.map(issue => issue.number)), titles = new Map(issues.map(issue => [issue.number, issue.title]));
  const rows = issues.map(issue => classify(issue, open, n => titles.get(n) || ''));
  if (args.includes('--json')) process.stdout.write(JSON.stringify(rows, null, 2) + '\n');
  else {
    const text = sheet(rows);
    const at = args.indexOf('--issue');
    if (at >= 0) {
      const given = args[at + 1];
      const number = Number(given && !given.startsWith('--') ? given : options().issue);
      if (!Number.isInteger(number) || number <= 0) { console.error('--issue needs an issue number (or BLOCKED.issue in config.mjs)'); process.exit(2); }
      gh(['issue', 'edit', String(number), '--repo', config.REPO, '--body-file', '-'], { input: text });
      console.log(`#${number} updated: ${rows.filter(r => !r.epic && !r.inbox && r.blocked).length} blocked, ${rows.filter(r => !r.epic && !r.inbox && !r.blocked).length} not blocked`);
    } else process.stdout.write(text);
  }
}
