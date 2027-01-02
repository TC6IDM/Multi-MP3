// Everything the shared issue and sprint scripts need to know about THIS repo.
// The scripts, tests and hook are copied in by claude-workflow's sync.mjs and are not edited here;
// this file and the two SKILL.repo.md files are the repo's own.
//
// Keep private values out of the shared package: they live here. A PUBLIC repo's file must hold
// nothing private either (names of private repos, account details).

export const OWNER = 'TC6IDM';
export const REPO_NAME = 'Multi-MP3';                          // the GitHub repository's name
export const REPO = `${OWNER}/${REPO_NAME}`;
export const NAME = REPO_NAME;                                 // what PR titles and the status line call it
export const PREFIX = 'mmp';                                 // skill names: <prefix>-issues, <prefix>-sprint
export const PROJECT = '6';                                     // the Project board's number (bootstrap.mjs fills it)
export const PROJECT_URL = `https://github.com/users/${OWNER}/projects/${PROJECT}`;
export const PUBLIC_BOARD = true;                              // true: nothing private may go in an issue, comment or PR
// What the pinned Inbox says here; the rest of its text is the same in every repo (claude-workflow).
export const INBOX = {
  example: 'the gym playlist comes out way quieter than the others',
  keepOut: 'no passwords, tokens or private playlist links',
};
export const NEEDS_LIVE_TEXT = 'not yet checked in a real download run or on the iPhone';  // what `finish --needs-live` tells the PR
// Commands the guard hook always denies in this repo (it already asks before commit/push and blocks force-push):
//   [{ re: String.raw`\bnpm\s+run\s+build\b`, reason: 'A 10-minute build: the owner runs it.' }]
// Here: a full-library run spends the owner's real SoundCloud/YouTube budget (CLAUDE.md, "Working agreements").
// main.py and run.ps1 read links.txt when no file is named, so only a run naming another .txt gets through.
const FULL_RUN = 'A full-library download run is the owner\'s to start: it spends their real SoundCloud/YouTube budget (CLAUDE.md). For a check, name a small links file of your own and a scratch output folder.';
export const GUARD_DENY = [
  { re: String.raw`\bpython[\w.]*["']?\s+(?:-\S+\s+(?:utf8\s+)?)*["']?(?:\S*[\\/])?main\.py\b(?![^|;&\n]*(?:--help|\s-h\b))(?![^|;&\n]*(?<!links)\.txt\b)`, reason: FULL_RUN },
  { re: String.raw`(?:^|[;&|\n(])\s*(?:powershell\S*\s+(?:-\S+\s+(?:Bypass\s+)?)*)?["']?(?:\S*[\\/])?run\.ps1\b(?![^|;&\n]*(?<!links)\.txt\b)`, reason: FULL_RUN },
  { re: String.raw`\bdocker[\s-]compose\b[^|;&\n]*\bcli\b`, reason: FULL_RUN },
];
// true: ask before EVERY commit and push outside a running sprint, even where a permission rule would allow it.
// false: only main, upstream and a sprint's strays ask; the owner's yes in chat plus allow rules cover the rest.
export const GUARD_ASK_ALWAYS = true;

export const DESIGN = true;                                     // true: every sync brings the visual-redesign method
// No phone app and no second language here: these four were switched on once with everything else (#190)
export const IOS_WINDOWS = false;                               // true: every sync brings the iOS-on-Windows skill (build an iOS app with no Mac)
export const ANDROID_MAC = false;                               // true: the Android-on-a-Mac skill (set up, build and run in the emulator)
export const STORE_COMPLIANCE = false;                          // true: the App Store and Google Play checklists, with their checker agent
export const LOCALES_SKILL = false;                             // true: the translations skill (check, add and retire strings in every language), with its agent

// What a finished issue's commit must pass: `sprint.mjs finish` runs each check whose `paths` (a pattern;
// none = always) match a changed file, and refuses while one fails. Keep them short: minutes, not the full suite.
//   [{ name: 'unit tests', paths: String.raw`^src/`, run: 'npm test', minutes: 10 }]
// Not the tests: all of them run on GitHub with the PR, never here (the owner, 2027-01-02: "we're running tests way too
// often and it's taking up so much time especially when my phone is connected to my pc").
// Windows paths: the sprint runs these through cmd.exe, in the checkout that has the .venv.
const PY_FILES = String.raw`\.py$|^pyproject\.toml$|^uv\.lock$`;
export const CHECKS = [
  { name: 'ruff', paths: PY_FILES, run: String.raw`.venv\Scripts\python scripts/check.py lint`, minutes: 2 },
  { name: 'mypy', paths: PY_FILES, run: String.raw`.venv\Scripts\python scripts/check.py types`, minutes: 5 },
];
// The label `finish --needs-device` (or --needs-live) puts on the issue, so the owed check is found after the merge;
// `work.mjs device-pass N` swaps it for the second. null: no label.
export const DEVICE_LABEL = ['device:untested', 'fbca04', 'Built and tested; not yet seen through CopyTrans and Apple Music on the iPhone, or in a real run'];
export const DEVICE_CHECKED_LABEL = ['device:checked', '0e8a16', 'Seen working on the iPhone or in a real run'];

// What blocked-sheet.mjs needs to write "What is blocked, and by what" into an issue. All optional.
export const BLOCKED = {
  issue: null,
  owner: 'the owner',
  who: { 'who:claude': 'Claude', 'who:you': 'the owner', 'who:together': 'together (the iPhone, a real run or an account)' },
  issues: {},
  causes: [],
  labels: {},
  // The board's "Blocked on" columns, made for this repo: what really holds its work back.
  field: true,
  options: [],
  on: {},
  generic: { device: ['The iPhone or a real run', 'who:together: the iPhone through CopyTrans and Apple Music, a real download run, or the owner\'s accounts.'] },
};

// Milestones, in the order a sprint works them. The key is what an issues file says after
// `milestone:`; the first value is the title on GitHub.
export const MILESTONES = {
  Now: ['Now', 'What is being worked on now.'],
  Later: ['Later', 'Ideas and research parked until the owner says otherwise.'],
};
export const MILESTONE_ORDER = Object.values(MILESTONES).map(m => m[0]);

// The parts of the repo; the board's "Platform" field mirrors these (sync-board.mjs).
export const PLATFORM = {
  'platform:engine': 'Engine',
  'platform:spotify': 'Spotify',
  'platform:youtube': 'YouTube',
  'platform:soundcloud': 'SoundCloud',
  'platform:web': 'Web UI',
  'platform:tooling': 'Tooling',
};

export const LABELS = {
  'type:epic': ['3e4b9e', 'A group: one parent with sub-issues (usually one per part)'],
  'type:feature': ['a2eeef', 'Something new'],
  'type:bug': ['d73a4a', 'Something is broken or wrong'],
  'type:task': ['c5def5', 'Work that is neither a feature nor a bug (setup, checks, accounts)'],
  'type:research': ['d4c5f9', 'Find out and recommend; no product change yet'],
  'type:decision': ['fbca04', 'The owner has to decide before work can start'],
  'platform:engine': ['1d76db', 'What every provider shares: coordinator, yt-dlp engine, records, tidy, loudness, the CLI'],
  'platform:spotify': ['0e8a16', 'Only Spotify: spotdl, its runner and handshake, set-aside and reconcile'],
  'platform:youtube': ['b60205', 'Only YouTube: its engine profile, search and matching'],
  'platform:soundcloud': ['f9a03f', 'Only SoundCloud: client id, backfill, DRM, its rate limit'],
  'platform:web': ['5319e7', 'web_app.py, templates/, static/: the web UI and its API'],
  'platform:tooling': ['6e7781', 'Docker, CI, tests, .claude/ skills and hooks'],
  'P0': ['b60205', 'Broken now'],
  'P1': ['d93f0b', 'Next up'],
  'P2': ['fbca04', 'Soon'],
  'P3': ['0e8a16', 'Nice to have / later'],
  'size:S': ['bfdadc', 'About one working session'],
  'size:M': ['7fb7be', 'Two or three sessions'],
  'size:L': ['3f8f9a', 'A week or more of sessions'],
  'who:you': ['f9d0c4', 'Waits on the owner (a decision, an account, money)'],
  'who:claude': ['c2e0c6', 'Claude can do it without help'],
  'who:together': ['fef2c0', "Needs both: a real device, the owner's accounts"],
  'status:blocked': ['444444', 'Waiting on another issue or an account'],
  'status:needs-decision': ['f7c6c7', 'Cannot start until the owner decides'],
  'needs:watched-session': ['5319e7', 'Edits .claude/ or CLAUDE.md: Claude Code asks before writing, so only with someone watching'],
  'inbox': ['ffffff', 'The pinned Inbox issue: raw ideas waiting to be turned into issues'],
  'area:matching': ['ededed', 'Is this upload the song: match.py, search, recovery, files to tracks'],
  'area:tagging': ['ededed', 'Titles, sort titles, file names, covers: what Apple Music shows'],
  'area:loudness': ['ededed', 'Volume levelling (loudness.py) and the Finisher'],
  'area:tidy': ['ededed', 'Playlist folders, renames, _removed/, duplicates, cleanup'],
  'area:state': ['ededed', 'Progress records, reset, resume, never losing a file'],
  'area:rate-limit': ['ededed', 'Budgets, cooldowns, retries, provider blocks'],
  'area:links': ['ededed', 'links.txt and the Links tab'],
  'area:docker': ['ededed', 'Dockerfiles, compose, run.ps1'],
  'area:a11y': ['ededed', 'Keyboard, screen readers, contrast, reduced motion'],
  'area:devx': ['ededed', 'Developer tools, tests, CI, Claude skills'],
  'area:docs': ['ededed', 'CLAUDE.md, README, plans'],
};

// Other repos one sprint works with this one: an issue stays on this board, its label says where the
// code goes. The sprint never touches `path` (the owner's own checkout, often mid-edit): it adds a
// worktree beside it on the sprint's branch and opens that repo's own PR.
//   { 'other-repo': { path: '../other-repo', repo: `${OWNER}/other-repo`, remote: 'origin', base: 'main', label: 'repo:other-repo' } }
export const LINKED_REPOS = {};

/** The linked repo an issue's labels send it to, or null for this repo. */
export function linkedRepoOf(labels) {
  const names = labels.map(l => (typeof l === 'string' ? l : l.name));
  return Object.keys(LINKED_REPOS).find(k => names.includes(LINKED_REPOS[k].label)) ?? null;
}

// How bootstrap.mjs makes and checks the board. The board is a copy of a template board
// (copyProjectV2 brings the views' grouping and sort, which the API can't set), then its options
// and filters are tuned to this repo.
export const BOARD = {
  title: REPO_NAME,
  template: { owner: OWNER, number: 2 },
  status: ['Todo', 'Awaiting decision', 'Ready', 'In Progress', 'In Review', 'Done'],
  options: {
    Priority: ['P0', 'P1', 'P2', 'P3'],
    Size: ['S', 'M', 'L'],
    Who: Object.keys(LABELS).filter(l => l.startsWith('who:')).map(l => l.slice(4)),
    Platform: [...Object.values(PLATFORM), 'Several', 'None'],
    Kind: ['Epic', 'Feature', 'Bug', 'Task', 'Research', 'Decision'],
  },
  // The views come from the template board (board-sync.mjs mirrors it; milestones in its filters map to
  // this repo's). Pin a view's filter here only on purpose: { 'Needs you': 'who:you -kind:Epic is:open' }.
  viewFilters: {},
  dropViews: ['Pre-business'],                   // template views this repo does not want (this one is the template product's own)
};

// Board fields filled from labels by sync-board.mjs.
export function boardFields(labels) {
  const platforms = labels.filter(l => PLATFORM[l]);
  const kind = labels.includes('type:epic') ? 'Epic' : labels.find(l => l.startsWith('type:'))?.slice(5);
  return {
    Priority: labels.find(l => /^P[0-3]$/.test(l)),
    Size: labels.find(l => l.startsWith('size:'))?.slice(5),
    Who: labels.find(l => l.startsWith('who:'))?.slice(4),
    Platform: platforms.length === 1 ? PLATFORM[platforms[0]] : platforms.length ? 'Several' : 'None',
    Kind: kind && kind[0].toUpperCase() + kind.slice(1),
  };
}
export const RESEARCH_SKILL = true;                             // true: every sync brings the overnight research skill (paced by the 5-hour limit, files findings as issues awaiting a decision)
export const DESIGN_PARTS_SKILL = true;                           // true: every sync brings design-parts (parts to pick from, and studying a design you admire)
