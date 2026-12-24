// What inbox.mjs decides, without GitHub: which comments wait, how a log line is
// appended, when a comment counts as logged, and what folding a stand-in does.
// Tested by .claude/tests/inbox.test.mjs.

export const LOGGED = '✅ **Logged:**';
export const STAND_IN = /<!-- inbox-log-for:(\d+) -->/;

/** The comment's body with "✅ Logged: <text>" appended (under a rule the first time). */
export const withLog = (body, text) => body.includes(LOGGED)
  ? `${body.trimEnd()}\n${LOGGED} ${text}`
  : `${body.trimEnd()}\n\n---\n${LOGGED} ${text}`;

/** "Math", "Math and Client", "Math, Client or Site". */
const list = (names, word) => names.length < 2 ? names.join('') : `${names.slice(0, -1).join(', ')} ${word} ${names.at(-1)}`;

/**
 * The pinned Inbox issue's title and text: one shape in every repo (the owner, 2026-12-11: every
 * Inbox reads like the main repo's). Only the parts, the example and the privacy lines come from the
 * repo's config.mjs: PLATFORM, PUBLIC_BOARD and the optional INBOX = { example, keepOut }.
 */
export function inboxIssue({ PLATFORM = {}, PUBLIC_BOARD = false, INBOX = {} } = {}) {
  const parts = Object.values(PLATFORM);
  const example = INBOX.example || 'the button does nothing on my phone';
  const split = parts.length > 1 ? `a parent issue with one sub-issue per part when it touches more than one (${list(parts, 'or')}), ` : '';
  return {
    title: '📥 Inbox: drop new ideas and problems here (from your phone)',
    body: [
      'A quick place to capture ideas, bugs and changes from the GitHub app on your phone, without having to organise them.',
      '## How it works',
      [
        `1. **Comment here, one idea per comment.** Rough is fine ("${example}", a screenshot, a voice-to-text ramble, a TikTok or YouTube link).`,
        `2. **Next session, Claude turns each comment into proper issues:** ${split}with labels, priority, size, milestone and who it waits on, and adds them to the board.`,
        '3. **Claude writes what each comment became under the comment itself** (`✅ Logged: #N`). A comment without that line is still waiting.',
      ].join('\n'),
      'To start that, tell Claude: *"go through the inbox"*.',
      ...(PUBLIC_BOARD ? [`**This repo is public**, so anyone can read these comments: ${INBOX.keepOut || 'no passwords, contact details or anything else private'}.`] : []),
      'Keep this issue open and pinned.',
    ].join('\n\n'),
  };
}

/**
 * Stand-in replies, the comments still waiting to be logged, and (`isOutside(comment)`) those other
 * people wrote: logging one would turn a stranger's text into an issue in the owner's name.
 */
export const sortInbox = (list, isOutside = () => false) => {
  const open = list.filter(c => !STAND_IN.test(c.body) && !c.body.includes(LOGGED));
  return { standIns: list.filter(c => STAND_IN.test(c.body)), waiting: open.filter(c => !isOutside(c)), outside: open.filter(c => isOutside(c)) };
};

/** The stand-in reply that answers comment `id`, if one is on the Inbox. */
export const standInFor = (list, id) => list.find(x => STAND_IN.test(x.body) && x.body.match(STAND_IN)[1] === String(id));

/**
 * Whether `log` should leave the comment alone: it is logged already, or a
 * stand-in reply answers it, and --add wasn't given. Read just before logging,
 * so two passes at once can't log the same comment twice (PTrainr #518).
 */
export const refuseLog = (comment, list, add = false) => !add && (comment.body.includes(LOGGED) || Boolean(standInFor(list, comment.id)));

/** The stand-in reply posted when GitHub refuses the edit. */
export const standInBody = (comment, text) =>
  `<!-- inbox-log-for:${comment.id} -->\n↪ For [this comment](${comment.html_url}) (to be folded into it on the next Inbox pass):\n${LOGGED} ${text}`;

/** The log text a stand-in carries. */
export const standInText = standIn => standIn.body.slice(standIn.body.indexOf(LOGGED) + LOGGED.length).trim();

/**
 * What `fold` does with each stand-in: { standIn, target, action } where action is
 * 'gone' (its comment was deleted: leave it), 'delete' (already folded: only the
 * stand-in is left to delete) or 'fold' (append its text under the target, then delete it).
 */
export function foldPlan(list) {
  const byId = new Map(list.map(c => [String(c.id), c]));
  return list.filter(c => STAND_IN.test(c.body)).map(standIn => {
    const target = byId.get(standIn.body.match(STAND_IN)[1]) || null;
    const text = standInText(standIn);
    const action = !target ? 'gone' : target.body.includes(`${LOGGED} ${text}`) ? 'delete' : 'fold';
    return { standIn, target, text, action };
  });
}
