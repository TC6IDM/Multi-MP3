// The board's ids, kept for the length of a sprint (claude-workflow#13). Moving a card needs the project's,
// the field's and the card's id, and they never change while the card is on the board; looking them up before
// every move is what used up GitHub's limit after a few quick finishes. Kept in the temp folder, beside the
// sprint's state: ids only, no titles.
import { mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { PREFIX, PROJECT } from './config.mjs';

const DIR = join(tmpdir(), `${PREFIX}-sprint`);
const FILE = join(DIR, 'board.json');
export const BOARD_CACHE_MS = 12 * 3600e3;

/** { projectId, status: { id, options: { name: id } }, usageField, usage: { at, rows }, items: { issue: card id } }; empty when there is none, it is old, or it is another board's. */
export function readBoard(now = Date.now()) {
  try {
    const b = JSON.parse(readFileSync(FILE, 'utf8'));
    if (b.project === PROJECT && now - b.at < BOARD_CACHE_MS) return { ...b, items: b.items || {} };
  } catch { /* none yet */ }
  return { items: {} };
}

/** Adds what was just read; `items` is merged card by card. Never a reason to fail. */
export function saveBoard(patch, now = Date.now()) {
  const was = readBoard(now);
  try {
    mkdirSync(DIR, { recursive: true });
    writeFileSync(FILE, JSON.stringify({ ...was, ...patch, items: { ...was.items, ...(patch.items || {}) }, project: PROJECT, at: was.at ?? now }));
  } catch { /* the next move looks the ids up */ }
}

/** Forgets everything: an id was refused, so what is kept is wrong. */
export function forgetBoard() { rmSync(FILE, { force: true }); }
