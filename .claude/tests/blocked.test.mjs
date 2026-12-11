// blocked-sheet.mjs: how an issue's blockers are read, with no GitHub call; and the stay-awake hook
// never fails a session. Run: node --test .claude/tests/
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { blockedLines, cause, classify, invokedDirectly, options, sheet } from '../skills/mmp-issues/blocked-sheet.mjs';

const opts = options({
  owner: 'the owner', issues: { 73: 'the store account (#73)' }, causes: [{ re: 'app store connect', is: 'the store account (#73)' }],
  labels: { 'post-launch': 'the launch' },
});
const issue = (number, labels, body = '', extra = {}) => ({ number, title: `Issue ${number}`, url: '', body, labels: { nodes: labels.map(name => ({ name })) }, blockedBy: { nodes: [] }, milestone: null, parent: null, subIssuesSummary: { total: 0, completed: 0 }, ...extra });
const open = new Set([10, 73]);
const row = (i, titleOf) => classify(i, open, titleOf, opts);

test('a "Blocked by" line gives its text and the issues it names', () => {
  assert.deepEqual(blockedLines('**Blocked by #10** and the lawyer.\nOther text'), [{ text: '#10 and the lawyer', refs: [10] }]);
  assert.equal(cause('the App Store Connect record.', opts.causes), 'the store account (#73)');
  assert.equal(cause('the store listings. More words here.', opts.causes), 'the store listings');
});

test('an open blocker blocks, a closed one does not, and each is named once', () => {
  assert.equal(row(issue(1, ['who:claude'], 'Blocked by #11 (closed).')).blocked, false);
  assert.deepEqual(row(issue(2, ['who:claude'], 'Blocked by #10.'), () => 'Ten').reasons, ['issue #10 (Ten)']);
  assert.deepEqual(row(issue(3, [], 'Blocked by App Store Connect.', { blockedBy: { nodes: [{ number: 73, state: 'OPEN' }] } })).reasons, ['the store account (#73)']);
  assert.deepEqual(row(issue(4, ['post-launch'])).reasons, ['the launch']);
  assert.deepEqual(row(issue(5, ['status:blocked'])).reasons, ['marked blocked, reason not written on the issue']);
  assert.deepEqual(row(issue(6, ['status:needs-decision', 'who:you'])).reasons, ['a decision by the owner']);
});

test('the sheet counts the work, groups what is free, and leaves itself out', () => {
  const text = sheet([row(issue(2, ['who:claude'], 'Blocked by #10.')), row(issue(7, ['who:you'])), row(issue(8, ['status:dashboard'])), row(issue(9, ['type:epic']))], new Date(0), opts);
  assert.match(text, /1 blocked\*\*, \*\*1 not blocked/);
  assert.match(text, /\*\*For the owner\*\* \(1\)/);
  assert.ok(!text.includes('#8 '), 'the sheet itself is not listed');
});

test('it runs however its path is written, and not when imported', () => {
  const script = fileURLToPath(new URL('../skills/mmp-issues/blocked-sheet.mjs', import.meta.url));
  const spaced = resolve('a folder', 'blocked-sheet.mjs');
  assert.equal(invokedDirectly(pathToFileURL(script).href, script), true);
  assert.equal(invokedDirectly(pathToFileURL(spaced).href, spaced), true, 'a path with a space');
  assert.equal(invokedDirectly(pathToFileURL(script).href, resolve('other.mjs')), false);
});

test('the stay-awake hook says nothing and never fails a session', () => {
  const r = spawnSync(process.execPath, [fileURLToPath(new URL('../hooks/stay-awake.mjs', import.meta.url))], { encoding: 'utf8', env: { ...process.env, LET_MAC_SLEEP: '1' } });
  assert.equal(r.status, 0, r.stderr);
  assert.equal(r.stdout + r.stderr, '');
});
