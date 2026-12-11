// What bootstrap.mjs has to change on a board to match config.mjs's BOARD, as a
// list of steps, without GitHub (tested by .claude/tests/board.test.mjs).
//
// `board` is { title, fields: [{ id, name, options: [{ name, color }] }], views: [{ id, name, filter }] }.
// Steps: { kind: 'title' | 'options' | 'filter' | 'dropView' | 'missingField' | 'missingView', … }.

const COLORS = ['GRAY', 'BLUE', 'GREEN', 'YELLOW', 'ORANGE', 'RED', 'PINK', 'PURPLE'];

// fresh: the board was copied just now, so nothing on it holds a value yet. Only then are a
// field's options rewritten: GitHub's updateProjectV2Field replaces every option, which can clear
// the value on cards that hold one (claude-workflow#20). On a board in use a change is a hand step.
export function planBoard(want, board, { fresh = false } = {}) {
  const steps = [];
  if (board.title !== want.title) steps.push({ kind: 'title', from: board.title, to: want.title });
  const field = name => board.fields.find(f => f.name === name);
  const wantOptions = { Status: want.status, ...want.options };
  for (const [name, names] of Object.entries(wantOptions)) {
    const f = field(name);
    if (!f) { steps.push({ kind: 'missingField', name }); continue; }
    const have = (f.options || []).map(o => o.name);
    if (have.join('|') === names.join('|')) continue;
    if (!fresh) {
      const missing = names.filter(n => !have.includes(n));
      if (missing.length) steps.push({ kind: 'hand', name, what: `add the option${missing.length > 1 ? 's' : ''} ${missing.map(n => `"${n}"`).join(', ')} to the "${name}" field (Settings → ${name}); never remove one that cards use` });
      continue;
    }
    // Keep an option's colour when it survives, so a re-run doesn't repaint the board.
    const options = names.map((n, i) => ({ name: n, color: f.options?.find(o => o.name === n)?.color || COLORS[i % COLORS.length], description: '' }));
    steps.push({ kind: 'options', fieldId: f.id, name, from: have, to: names, options });
  }
  // Views are mirrored from the template board (planMirror, board-sync.mjs), never set from config here.
  for (const name of want.dropViews || []) {
    const v = board.views.find(x => x.name === name);
    if (v) steps.push({ kind: 'dropView', viewId: v.id, name });
  }
  return steps;
}

/** config.mjs's source with PROJECT set to `number`. */
export function withProjectNumber(source, number) {
  const re = /^export const PROJECT = '\d*';/m;
  if (!re.test(source)) throw new Error('config.mjs has no `export const PROJECT = \'…\';` line');
  return source.replace(re, `export const PROJECT = '${number}';`);
}

/** A step as one line for the person. */
export function describe(step) {
  switch (step.kind) {
    case 'title': return `rename the board "${step.from}" → "${step.to}"`;
    case 'options': return `${step.name}: ${step.from.join('|') || '(none)'} → ${step.to.join('|')}`;
    case 'filter': return `view "${step.name}" filter: ${step.from || '(none)'} → ${step.to}`;
    case 'dropView': return `delete the view "${step.name}"`;
    case 'missingField': return `the board has no "${step.name}" field (the template should have it)`;
    case 'missingView': return `the board has no "${step.name}" view (the template should have it)`;
    case 'hand': return `BY HAND: ${step.name ? `"${step.name}": ` : ''}${step.what}`;
    case 'createView': return `add the view "${step.name}" (${step.layout.replace('_LAYOUT', '').toLowerCase()}, filter: ${step.filter || '(none)'})`;
    case 'layout': return `view "${step.name}" layout: ${step.from} → ${step.to}`;
    case 'columns': return `view "${step.name}" columns: ${step.from.join(', ')} → ${step.to.join(', ')}`;
    case 'createField': return `add the field "${step.name}" (${step.dataType.toLowerCase()}${step.options?.length ? `: ${step.options.map(o => o.name).join('|')}` : ''})`;
    case 'extraView': return `view "${step.name}" is not on the template (kept; --prune deletes it)`;
    default: return JSON.stringify(step);
  }
}

// ---- mirroring the template board onto a repo's board (claude-workflow#20) ----
// The template board (config.mjs BOARD.template, the main repo's) is the source of truth for the
// views: refine a view there, then board-sync.mjs (or sync-all.mjs) brings every repo's board to it.
// Boards are { number, fields: [{ id, name, dataType, options }], views: [{ id, number, name, layout,
// filter, fields: [names], groupBy: [names], verticalGroupBy: [names], sortBy: [{ field, direction }] }] }.

const CREATABLE = new Set(['SINGLE_SELECT', 'TEXT', 'NUMBER', 'DATE']);

/** A template filter in this repo's terms: a milestone the repo lacks maps to its own by the word before ":", else its first. */
export function mapFilter(filter, milestones = []) {
  return String(filter || '').replace(/milestone:"([^"]+)"/g, (all, m) => {
    if (!milestones.length || milestones.includes(m)) return all;
    const head = s => s.split(':')[0].trim().toLowerCase();
    return `milestone:"${milestones.find(x => head(x) === head(m)) || milestones[0]}"`;
  });
}

const arrangement = v => [v.groupBy || [], v.verticalGroupBy || [], (v.sortBy || []).map(s => `${s.field} ${s.direction}`)].map(a => a.join(', ')).join(' / ');
function arrangementText(v) {
  const parts = [];
  if (v.groupBy?.length) parts.push(`group by ${v.groupBy.join(', ')}`);
  if (v.verticalGroupBy?.length) parts.push(`columns by ${v.verticalGroupBy.join(', ')}`);
  if (v.sortBy?.length) parts.push(`sort by ${v.sortBy.map(s => `${s.field} ${s.direction === 'DESC' ? 'descending' : 'ascending'}`).join(', then ')}`);
  return parts.length ? parts.join('; ') : 'no grouping and no sort';
}

/**
 * The steps that bring `board` to the template's views and fields. GitHub's API sets a view's
 * name, layout, filter and visible columns, and creates fields; grouping and sorting it cannot,
 * so those come back as { kind: 'hand' } steps for a person or a browser session.
 * Options of a field already on the board are never rewritten (planBoard's note): a missing one is a hand step.
 * milestones: this repo's MILESTONE_ORDER. filters: { view: filter } this repo pins on purpose.
 * skip: template views this repo does not want. prune: delete views the template does not have.
 */
export function planMirror(template, board, { milestones = [], filters = {}, skip = [], prune = false } = {}) {
  const steps = [];
  const has = name => board.fields.some(f => f.name === name);
  const coming = new Set();
  for (const tf of template.fields) {
    const f = board.fields.find(x => x.name === tf.name);
    if (!f) {
      if (CREATABLE.has(tf.dataType)) { steps.push({ kind: 'createField', name: tf.name, dataType: tf.dataType, options: (tf.options || []).map(o => ({ name: o.name, color: o.color || 'GRAY', description: o.description || '' })) }); coming.add(tf.name); }
      else steps.push({ kind: 'hand', name: tf.name, what: `the board has no "${tf.name}" field (a built-in GitHub field: turn it on in the project's settings)` });
      continue;
    }
    if (tf.name === 'Status' && tf.options) {
      const missing = tf.options.map(o => o.name).filter(n => !(f.options || []).some(o => o.name === n));
      if (missing.length) steps.push({ kind: 'hand', name: 'Status', what: `add the column${missing.length > 1 ? 's' : ''} ${missing.map(n => `"${n}"`).join(', ')} (the template's order: ${tf.options.map(o => o.name).join(', ')})` });
    }
  }
  const usable = name => has(name) || coming.has(name);
  const names = new Set();
  for (const tv of template.views) {
    if (skip.includes(tv.name)) continue;
    names.add(tv.name);
    const filter = filters[tv.name] ?? mapFilter(tv.filter, milestones);
    const fields = (tv.fields || []).filter(usable);
    const v = board.views.find(x => x.name === tv.name);
    if (!v) steps.push({ kind: 'createView', name: tv.name, layout: tv.layout, filter, fields });
    else {
      if (v.layout !== tv.layout) steps.push({ kind: 'layout', viewId: v.id, name: v.name, from: v.layout, to: tv.layout });
      if ((v.filter || '').trim() !== filter.trim()) steps.push({ kind: 'filter', viewId: v.id, name: v.name, from: v.filter || '', to: filter });
      const shown = (v.fields || []).filter(usable);
      if (shown.join('|') !== fields.join('|')) steps.push({ kind: 'columns', viewId: v.id, name: v.name, from: shown, to: fields });
    }
    if ((!v && arrangement(tv) !== ' /  / ') || (v && arrangement(v) !== arrangement(tv))) {
      steps.push({ kind: 'hand', name: tv.name, view: v?.number ?? null, what: `set the view's grouping and sort to: ${arrangementText(tv)}${v ? ` (now: ${arrangementText(v)})` : ''}` });
    }
  }
  for (const v of board.views) if (!names.has(v.name) && !skip.includes(v.name)) steps.push(prune ? { kind: 'dropView', viewId: v.id, name: v.name } : { kind: 'extraView', name: v.name });
  for (const name of skip) { const v = board.views.find(x => x.name === name); if (v && prune) steps.push({ kind: 'dropView', viewId: v.id, name }); }
  return steps;
}
