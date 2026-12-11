// bootstrap.mjs's plan: what a board needs changed to match config.mjs's BOARD (#47).
// Run: node --test ".claude/tests/*.test.mjs"
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { planBoard, withProjectNumber, describe, planMirror, mapFilter } from '../skills/mmp-issues/board-plan.mjs';
import * as config from '../skills/mmp-issues/config.mjs';

// The plan is tested against a fixed spec, so these tests do not depend on this repo's own board.
// A last test checks that this repo's config.mjs BOARD is well-formed.
const MILESTONE_ORDER = ['Now: demo', 'Later'];
const BOARD = {
  title: 'Demo',
  template: { owner: 'x', number: 2 },
  status: ['Todo', 'In Progress', 'In Review', 'Done'],
  options: {
    Priority: ['P0', 'P1', 'P2', 'P3'],
    Size: ['S', 'M', 'L'],
    Who: ['you', 'claude', 'together'],
    Platform: ['Extension', 'Classifier', 'Bridge', 'Agents', 'Tooling', 'Site', 'Several', 'None'],
    Kind: ['Epic', 'Feature', 'Bug', 'Task', 'Research', 'Decision'],
  },
  views: { Now: `milestone:"${MILESTONE_ORDER[0]}" -kind:Epic`, 'Needs you': 'who:you,together -kind:Epic is:open' },
  dropViews: ['Pre-business'],
};

const opts = names => names.map(name => ({ name, color: 'GRAY' }));
// PTrainr's board as copyProjectV2 brings it (the template).
const ptrainr = () => ({
  title: 'Demo',
  fields: [
    { id: 'st', name: 'Status', options: opts(['Todo', 'In Progress', 'In Review', 'Done']) },
    { id: 'pr', name: 'Priority', options: opts(['P0', 'P1', 'P2', 'P3']) },
    { id: 'sz', name: 'Size', options: opts(['S', 'M', 'L']) },
    { id: 'wh', name: 'Who', options: opts(['you', 'claude', 'together', 'lawyer']) },
    { id: 'pl', name: 'Platform', options: opts(['Web', 'Android', 'iOS', 'Server', 'Several', 'None']) },
    { id: 'kd', name: 'Kind', options: opts(['Epic', 'Feature', 'Bug', 'Task', 'Research', 'Decision']) },
    { id: 'ti', name: 'Title' },
  ],
  views: [
    { id: 'v1', name: 'Overview', filter: '' },
    { id: 'v2', name: 'Now', filter: 'milestone:"Now: pilot polish" -kind:Epic ' },
    { id: 'v3', name: 'Needs you', filter: 'who:you,together,lawyer -kind:Epic is:open' },
    { id: 'v4', name: 'By platform', filter: '-kind:Epic is:open' },
    { id: 'v5', name: 'My work', filter: 'assignee:@me is:open -status:Done' },
    { id: 'v6', name: 'Pre-business', filter: 'is:open -label:post-business -kind:Epic' },
  ],
});

test('a fresh copy of PTrainr needs exactly what was done by hand on 2026-11-17', () => {
  const steps = planBoard(BOARD, ptrainr(), { fresh: true });
  assert.deepEqual(steps.map(s => [s.kind, s.name]), [
    ['options', 'Who'], ['options', 'Platform'], ['dropView', 'Pre-business'],
  ]);
  assert.deepEqual(steps[0].to, ['you', 'claude', 'together']);
  assert.deepEqual(steps[1].to, ['Extension', 'Classifier', 'Bridge', 'Agents', 'Tooling', 'Site', 'Several', 'None']);
});

test('a board that matches needs nothing, so a re-run changes nothing', () => {
  const board = ptrainr();
  for (const step of planBoard(BOARD, board, { fresh: true })) {
    if (step.kind === 'options') board.fields.find(f => f.id === step.fieldId).options = step.options;
    if (step.kind === 'filter') board.views.find(v => v.id === step.viewId).filter = step.to;
    if (step.kind === 'dropView') board.views = board.views.filter(v => v.id !== step.viewId);
  }
  assert.deepEqual(planBoard(BOARD, board, { fresh: true }), []);
});

test('surviving options keep their colour; new ones get one', () => {
  const board = ptrainr();
  board.fields.find(f => f.name === 'Who').options = [{ name: 'you', color: 'RED' }, { name: 'lawyer', color: 'BLUE' }];
  const who = planBoard(BOARD, board, { fresh: true }).find(s => s.name === 'Who');
  assert.equal(who.options.find(o => o.name === 'you').color, 'RED');
  assert.ok(who.options.every(o => /^[A-Z]+$/.test(o.color)));
});

test('a rename and a missing field are reported (a missing view is board-sync\'s: planMirror)', () => {
  const board = ptrainr();
  board.title = 'Demo (copy)';
  board.fields = board.fields.filter(f => f.name !== 'Kind');
  board.views = board.views.filter(v => v.name !== 'Now');
  const kinds = planBoard(BOARD, board, { fresh: true }).map(s => `${s.kind}:${s.name ?? s.to}`);
  assert.ok(kinds.includes('title:Demo'));
  assert.ok(kinds.includes('missingField:Kind'));
  for (const s of planBoard(BOARD, board, { fresh: true })) assert.equal(typeof describe(s), 'string');
});

test('withProjectNumber rewrites only the PROJECT line', () => {
  const src = "export const OWNER = 'x';\nexport const PROJECT = '4';\nexport const PROJECT_URL = `…/${PROJECT}`;\n";
  assert.equal(withProjectNumber(src, 5), "export const OWNER = 'x';\nexport const PROJECT = '5';\nexport const PROJECT_URL = `…/${PROJECT}`;\n");
  assert.equal(withProjectNumber("export const PROJECT = '';", 7), "export const PROJECT = '7';");
  assert.throws(() => withProjectNumber('no project here', 1));
});

test('this repo\'s config.mjs BOARD and linked repos are well-formed', () => {
  const { BOARD: own, LINKED_REPOS, LABELS, linkedRepoOf, MILESTONE_ORDER: order, PLATFORM } = config;
  assert.equal(typeof own.title, 'string');
  assert.ok(own.template && typeof own.template.number === 'number', 'a template board to copy');
  for (const k of ['Priority', 'Size', 'Who', 'Platform', 'Kind']) assert.ok(Array.isArray(own.options[k]) && own.options[k].length, `options.${k}`);
  assert.deepEqual(own.options.Platform.slice(0, Object.keys(PLATFORM).length), Object.values(PLATFORM));
  assert.ok(order.length >= 1);
  // Views come from the template board (board-sync.mjs); a repo pins a filter only on purpose.
  if (own.viewFilters) for (const [name, filter] of Object.entries(own.viewFilters)) assert.equal(typeof filter, 'string', `viewFilters.${name}`);
  // A linked repo's label is a real label, never the project a fork came from, and its issues route there.
  for (const [name, l] of Object.entries(LINKED_REPOS)) {
    assert.ok(LABELS[l.label], `${name}'s label ${l.label} is in LABELS`);
    assert.notEqual(l.remote, 'upstream', 'never the project a fork came from');
    assert.equal(linkedRepoOf([{ name: l.label }]), name);
  }
  assert.equal(linkedRepoOf(['type:bug']), null);
});

test('planMirror brings an older board to the template, and leaves to a person what the API cannot do (claude-workflow#20)', () => {
  const f = (name, dataType = 'SINGLE_SELECT', options) => ({ id: name, name, dataType, options: options && options.map(n => ({ name: n, color: 'GRAY' })) });
  const template = { fields: [f('Title', 'TITLE'), f('Status', 'SINGLE_SELECT', ['Todo', 'Ready', 'Done']), f('Usage %', 'NUMBER'), f('Labels', 'LABELS')],
    views: [
      { name: 'Now', layout: 'BOARD_LAYOUT', filter: 'milestone:"Now: pilot" -kind:Epic', fields: ['Title', 'Status', 'Labels'], groupBy: [], verticalGroupBy: ['Status'], sortBy: [{ field: 'Priority', direction: 'ASC' }] },
      { name: 'Mine', layout: 'TABLE_LAYOUT', filter: 'assignee:@me', fields: ['Title'], groupBy: [], verticalGroupBy: [], sortBy: [] },
      { name: 'Private', layout: 'TABLE_LAYOUT', filter: '', fields: ['Title'] },
    ] };
  const board = { fields: [f('Title', 'TITLE'), f('Status', 'SINGLE_SELECT', ['Todo', 'Done'])],
    views: [{ id: 'v1', number: 1, name: 'Now', layout: 'TABLE_LAYOUT', filter: 'old', fields: ['Title'], groupBy: [], verticalGroupBy: [], sortBy: [] },
      { id: 'v9', number: 9, name: 'Old view', layout: 'TABLE_LAYOUT', filter: '', fields: [] }] };
  const steps = planMirror(template, board, { milestones: ['Now: fill accuracy', 'Later'], skip: ['Private'] });
  const kinds = steps.map(s => `${s.kind}:${s.name}`);
  assert.ok(kinds.includes('createField:Usage %'));
  assert.ok(kinds.includes('hand:Labels'), 'a built-in field is turned on by hand');
  assert.ok(steps.some(s => s.kind === 'hand' && s.name === 'Status' && /"Ready"/.test(s.what)), 'a missing column on a board in use is a hand step, never an options rewrite');
  assert.ok(!steps.some(s => s.kind === 'options'), 'options of a field in use are never rewritten');
  assert.deepEqual(steps.find(s => s.kind === 'filter').to, 'milestone:"Now: fill accuracy" -kind:Epic', 'the milestone maps to the repo\'s own');
  assert.ok(kinds.includes('layout:Now') && kinds.includes('createView:Mine') && kinds.includes('hand:Now'));
  assert.ok(!kinds.some(k => k.endsWith(':Private')), 'a skipped view is left out');
  assert.ok(kinds.includes('extraView:Old view'));
  assert.ok(planMirror(template, board, { skip: ['Private'], prune: true }).some(s => s.kind === 'dropView' && s.name === 'Old view'));
  assert.equal(planMirror(template, board, { filters: { Now: 'is:open' }, skip: ['Private'] }).find(s => s.kind === 'filter').to, 'is:open', 'a pinned filter wins');
  assert.equal(mapFilter('milestone:"Later" x', ['Now', 'Later']), 'milestone:"Later" x');
});

test('planBoard rewrites options only on a fresh copy; on a board in use a missing option is a hand step', () => {
  const want = { title: 'D', template: { number: 2 }, status: ['Todo', 'Ready', 'Done'], options: {}, views: {} };
  const board = { title: 'D', number: 7, fields: [{ id: 's', name: 'Status', options: [{ name: 'Todo' }, { name: 'Done' }] }], views: [] };
  assert.deepEqual(planBoard(want, board).map(s => s.kind), ['hand']);
  assert.deepEqual(planBoard(want, board, { fresh: true }).map(s => s.kind), ['options']);
  assert.deepEqual(planBoard({ ...want, views: { Now: 'x' } }, { ...board, views: [{ id: 'v', name: 'Now', filter: 'y' }] }).filter(s => s.kind === 'filter'), [], 'views come from the template board, not config');
});
