# Web UI redesign, round 1 (2026-12-18)

The whole web UI: every tab (Links, Live, Library, History, System), the playlist page and the
Reset all dialog, dark and light, at 1280 and 390. Run overnight without the owner: every choice
that would normally be asked is made here, with its reason, and **nothing is built** until the
owner picks (the redesign skill's step 4).

- Comparison page: https://claude.ai/artifact/PrPkpFUuPxtNYejtKuX83x (private to the owner until shared)
- Today's frames: `today/` (56 WebP: 14 states × 1280/390 × dark/light), taken by the
  mmp-today-capture agent on the demo library.
- Mock-ups: `snap/` (the real markup of each state, saved by `kit/snap.mjs`), `dirs/<code>.css`
  (each direction, laid over the same markup), `kit/shared.css` + `kit/shared.js` (the fixes all
  directions share).

## Choices made overnight (would have been questions)

| # | Question | Chosen | Why |
|---|---|---|---|
| 1 | Where the demo library's placeholder MP3s keep their size | An NTFS-compressed folder, not sparse files | The drafts' sparse files cost 2 GB of real disk: the call failed silently (no argtypes), and once fixed, something on this PC filled every hole within ~10 s. Compressed zeros stay at ~3 MB for the whole library. |
| 2 | How a capture moves between tabs | Through `about:blank` every time | `/#live` → `/#library` only changes the hash; the faked run's "Downloading" leaked into the Library shots. |
| 3 | The sweep's two text-on-text reports on ellipsised titles | Listed as noise in `layout.config.mjs`, after looking at each | The sweep measures the whole text run of an `overflow:hidden; text-overflow: ellipsis` element; on screen the cut is clean from 320 to 768. The sweep's limit is a claude-workflow matter, not patched here. |
| 4 | What today's frames cover | 1280 and 390, dark and light (56 frames) | The round shows 1280 and 390; the full proof set (196 shots, every size) stayed in the session scratchpad so the tracked archive stays small. |
| 5 | How the mock-ups are built | Snapshots of the real markup + a stylesheet per direction | Every pane is the product's own DOM and CSS, clickable between states; each option's exact code is its `dirs/*.css`, which is what this file must keep. A direction that needs a new action or status would be a feature (none does). |
| 6 | The phone frames' touch rules | `(pointer: coarse)` keyed on width in `kit/app.css` | A 390px frame in a desktop browser has a fine pointer; without this the phone frames would show 36px buttons the phone never shows. |
| 7 | Publishing | One multi-file artifact in the redesign skill's comparison-page shape | The artifact server suggested its Design type; the repo's redesign skill fixes the page's shape (tab, Original first, facts per direction), so it wins. |
| 8 | The capture state "Library, a playlist open" | Replaced by "Library searched for mix" (09-library-search) everywhere | A Library row has no expander (its tracks are on the playlist page), so the state did not exist. The search is the Library's other state, and "mix" leaves a tracked playlist and the folder with no record. |

## Round 1

**Status: the owner picked A · Tidy (2026-12-18, 11:45 PM), said go on 2026-12-25, and it is built (#257).** B and C are kept below with their full code, so either can be put back later.

#### Built (2026-12-25), against the pick

| Part of A | Built | Notes |
|---|---|---|
| 1, 2, 3 and 7: blank page, keyboard, contrast, History's labels | as drawn | History on a phone also has two straight columns, in the text face |
| 4: run bar on phones | as drawn, 115px | "Download 13 playlists" goes over two lines; the mock-up cut it with "…". Apple Music, newer than the mock-up, is reached by scrolling the services |
| 5: tab strip | as drawn | All five tabs now fit at 320px too |
| 6: quiet Reset, compact phone rows | as drawn | 122 to 144px a row (was 151 to 186) |
| 8: numbers in the text face | as drawn | The playlist page's line under its name as well |
| Links rows on phones | 108px, not 76px | The mock-up's touch rules left out the 44px name box, which stays |
| #214, #215 | added, as the owner decided on 2026-12-19 | Bars start at one x; buttons go under the name from 761 to 960px |

Checks: axe 0 findings on all states, dark and light; the layout sweep clean at seven sizes; the Impeccable detector at 0. Lighthouse itself wasn't run.

### The audit (measured on the demo library)

| # | Finding | Where | Fixed by |
|---|---|---|---|
| 1 | Opening a playlist on Live adds 2,241px of blank page (3,439px vs 1,198px): the `.sr-only` text in each track row is absolute inside an unpositioned scrolling `.track-list` | `static/style.css:370`, `templates/index.html:1127` | Shared |
| 2 | The open track list scrolls but can't take focus (axe `scrollable-region-focusable`, serious) | the Live renderer in `templates/index.html` | Shared |
| 3 | Light `--ok` on `--ok-soft` is 4.21:1 ("Up to date", "All done"); the playing song's size 4.4:1 | `static/style.css:70-71`, `:232`, `:435` | Shared |
| 4 | Phone run bar 237px: 28% of 390×844, 42% of 320×568 (starts at y=331); first link row at y=347 | `static/style.css:259-268`, `:501-511` | Shared (115px) |
| 5 | The tab strip cuts "System" at 390 ("Systen"), no scroll cue | `static/style.css:503` | Shared |
| 6 | Phone Library rows 151-186px, page 1,785px, 20 buttons on screen, 8 of them red Reset | `static/style.css:417`, `:517-519` | Each direction |
| 7 | History on phone hides the head: values with no labels | `static/style.css:522` | Shared |
| 8 | Meta lines switch to JetBrains Mono at 11.3px for each number | `static/style.css:102`, `:414` | Each direction |

Also: the Library tab's failure count is drawn in the accent colour (shared fix: the warning colour).
The Impeccable detector is at 0 findings today; these are what it can't see.

### The options

| Option | Code | The idea | Phone Library page / row | Phone run bar | Desktop Library page |
|---|---|---|---|---|---|
| Original | today | unchanged | 1,785px / 152px | 237px | 962px |
| **A · Tidy (my pick)** | `dirs/a-tidy.css` | keep the look, fix the audit, quiet the per-row Reset | 1,575px / 129px | 115px | 951px |
| B · Ledger | `dirs/b-ledger.css` | denser and plainer; run status in a bottom status line | 1,365px / 112px | 115px | 800px (fits one screen) |
| C · Covers | `dirs/c-covers.css` | the Library as a grid of cover tiles; the run bar as a floating dock | 1,882px / 154px | 114px | 1,594px |

| Area | Picked (by me, overnight) | Offered and passed on |
|---|---|---|
| Whole web UI | **A · Tidy, picked by the owner** (my overnight recommendation too): fixes every finding with the smallest stylesheet and moves nothing a daily user has learned | B (a new place for the run status; text-only buttons read less as buttons), C (shadows, blank tiles for cover-less playlists, a longer Library) |

The owner chose A on 2026-12-18. To build: `kit/shared.css` + `kit/shared.js` (as markup in `templates/index.html`) + `dirs/a-tidy.css`, folded into `static/style.css` as tokens-only rules; then the detector at 0, axe clean, and the layout sweep at 1280/390/320. Checks run on the mock-ups: axe on 10 states × 4 options × 2
themes × 2 sizes (every direction clean; the Original shows findings 2 and 3); the layout measure
on 13 states × 3 directions at 1280, 390 and 320 (only C's two-line name clamp reports, which is
the sweep reading clamped text as overlapping; checked by eye).

### The code of every option

#### Shared by A, B and C: `kit/shared.css`

```css
/* The audit's shared fixes ("All directions fix it the same way"). Every direction loads this
   under its own stylesheet; the Original does not. Numbers refer to the audit on index.html. */

/* F1. An open playlist in Live added 2,241px of blank page (3,439 vs 1,198 at 1280): each track's
   .sr-only status word is position:absolute, the scrolling .track-list was not positioned, so the
   words escaped its clip and stretched the document. */
.track-list { position: relative; }

/* F3. Light theme: --ok on --ok-soft measured 4.21:1 ("Up to date", "All done"), under the 4.5:1
   CLAUDE.md promises for every pair. One step darker clears it on the soft fill and on --bg. */
:root[data-theme="light"] { --ok: oklch(0.46 0.13 150); --ok-soft: oklch(0.46 0.13 150 / 0.10); }
/* The same audit: the playing song's size (--text-3 on --accent-soft) measured 4.4:1 in light. */
.song.playing .song-size { color: var(--text-2); }

/* F4. On a phone the run bar was 237px tall: 28% of a 390x844 screen, 42% of 320x568, and the
   first playlist row started 347px down. Chips on one scrolling line, the speed and Download side
   by side, the "from …" line left to the chips that already say it: about 116px. Under 360px the
   two cannot share a line (a 60px sideways scroll at 320), so the speed takes its own row. */
@media (max-width: 760px) {
  .run-bar { padding: 8px var(--gutter); gap: 8px; }
  .run-bar legend { display: none; }
  #provider-chips { flex-wrap: nowrap; overflow-x: auto; scrollbar-width: none; width: 100%; min-inline-size: 0; }   /* a fieldset will not shrink below its content without this */
  .run-bar .btn-lines, #btn-start-label { min-width: 0; max-width: 100%; overflow: hidden; text-overflow: ellipsis; }
  .chip { flex: none; }
  .segmented { flex: none; }
  .segmented span { padding: 5px 9px; }
  .run-bar .btn-primary { width: auto; flex: 1; min-width: 0; min-height: 44px; padding: 4px 14px; margin-left: 0; }
  .btn-from { display: none; }
}
@media (max-width: 360px) {
  .segmented { flex: 1 1 100%; display: flex; }
  .segmented label { flex: 1; text-align: center; }
  .run-bar .btn-primary { flex: 1 1 100%; }
}

/* F5. At 390 the fifth tab was cut to "Systen" at the right edge with nothing saying the strip
   scrolls. Tighter tabs fit all five at 375 and up; below that the strip still scrolls, and the
   last tab is never cut mid-word because the strip snaps to whole tabs. */
@media (max-width: 760px) {
  .tabs { scroll-snap-type: x mandatory; }
  .tab { scroll-snap-align: start; padding-inline: 8px; }
}
@media (max-width: 400px) { .tab { padding-inline: 6px; font-size: 0.9rem; } .tab .count { margin-left: 2px; } }

/* F7. History on a phone hid the table head, so "2", "42/42", "balanced", "7m 58s" stood with no
   names. Each cell now carries its column's name (shared.js copies it from the head). */
@media (max-width: 760px) {
  .table td[data-l]:not(:first-child)::before {
    content: attr(data-l) " "; color: var(--text-3); font: 600 0.78rem var(--font-ui);
  }
}
```

#### Shared by A, B and C: `kit/shared.js` (stands in for markup changes in `templates/index.html`)

```js
// The audit's shared fixes that need markup, applied to the snapshot as the product would render
// them. In the product these are a few lines where the rows are built, not a script afterwards.
{
  // F2. The track list scrolls but could not be reached from the keyboard (axe: scrollable-region-
  // focusable, serious): it becomes a focusable, named region.
  document.querySelectorAll('.track-list').forEach(el => {
    el.tabIndex = 0;
    el.setAttribute('role', 'region');
    const name = el.closest('.pl-row')?.querySelector('.pl-name')?.textContent || 'Playlist';
    el.setAttribute('aria-label', 'Tracks in ' + name);
  });
  // F7. Each History cell carries its column's name, for the phone layout.
  document.querySelectorAll('.table').forEach(t => {
    const heads = [...t.querySelectorAll('thead th')].map(th => th.textContent.trim());
    t.querySelectorAll('tbody tr').forEach(tr => [...tr.cells].forEach((td, i) => { if (heads[i]) td.dataset.l = heads[i]; }));
  });
}
```

#### A · Tidy: `dirs/a-tidy.css`

```css
/* A · Tidy. The same product, put in order with pieces it already has: the phone gets its screen
   back from the run bar and the Library's button rows, danger is said once instead of eight times,
   and each meta line speaks in one face. Nothing moves to another tab; no token changes. */

/* The Library tab's badge counts failed tracks: a state, so the state colour, not the accent that
   also means "Downloading" and "Download". */
.tab .count { background: var(--bad-soft); color: var(--bad); }

/* Danger said once. Eight red-outlined Reset buttons sat in every Library row; a row's Reset is now
   a plain button that turns red when pointed at or focused. Reset all keeps its red, apart at the
   end of the tools. */
.lib-actions .btn-ghost-danger { color: var(--text-2); border-color: var(--line-strong); }
.lib-actions .btn-ghost-danger:hover,
.lib-actions .btn-ghost-danger:focus-visible { color: var(--bad); border-color: color-mix(in oklch, var(--bad) 45%, transparent); background: var(--bad-soft); }
.lib-tools #btn-reset-all { margin-left: 8px; }

/* One face per line: the meta lines mixed JetBrains Mono at 11.3px with the system face; numbers
   now use the text face's tabular figures, at the line's own size (12.5px). Mono stays for the
   counters that tick (progress, Live) and the logs. */
.lib-meta .num, .pl-sub .num, .report-track .num, .facts .num { font-family: var(--font-text); font-size: 1em; font-variant-numeric: tabular-nums; }
.lib-meta { gap: 2px 10px; font-size: 0.84rem; }

/* Live: a provider's state pill and its rate-limit notice read as one line. */
.lane-rate.cooling { font-size: 0.85rem; }

@media (max-width: 760px) {
  /* Links rows: the status chip rides beside the link instead of a third line (103px -> 76px). */
  .link-row { grid-template-columns: auto 18px minmax(0, 1fr) auto; row-gap: 2px; padding: 8px 0; }
  .link-row .sync { grid-column: 3; grid-row: 2; justify-self: start; margin-top: -2px; }

  /* Library rows: the bar tucks under the name beside the cover, the buttons share one line
     under it (151-186px -> about 128px). */
  .lib-row { grid-template-columns: 40px minmax(0, 1fr); row-gap: 6px; column-gap: 12px; padding: 10px 0; }
  .lib-row .cover { width: 40px; height: 40px; grid-row: span 2; }
  .lib-row .progress { grid-column: 2; }
  .lib-row .lib-actions { grid-column: 1 / -1; flex-wrap: nowrap; overflow-x: auto; scrollbar-width: none; }
  .lib-actions .btn { flex: none; }
}
```

#### B · Ledger: `dirs/b-ledger.css`

```css
/* B · Ledger. The app as a well-kept ledger: flat hairline rows, square corners, every state a
   coloured word behind a dot instead of a filled pill, numbers in one mono column. Its signature is
   a status line along the foot of every tab, the way an editor shows what it is doing. Same
   tokens and accent; the pills and the soft fills go, and with them the 4.21:1 pairs. */

:root { --r-lg: 4px; --r: 3px; --r-sm: 3px; }
body { font-size: 14px; }
h1 { font-size: 1.35rem; letter-spacing: -0.01em; }
main { padding-top: 24px; padding-bottom: 72px; }
.panel-head { margin-bottom: 14px; align-items: baseline; }

/* States: a dot and a word. */
.sync, .status-chip, .lane-state, .run-status {
  background: none !important; padding: 0 !important; border-radius: 0;
  display: inline-flex; align-items: center; gap: 6px;
}
.sync::before, .status-chip::before, .lane-state::before {
  content: ""; width: 7px; height: 7px; border-radius: 50%; background: currentColor; flex: none;
}
.tab .count { background: none; color: var(--bad); padding: 0; font-size: 0.8rem; }

/* The status line: the run's state, at the foot of every tab. The top bar's backdrop-filter would
   make it the containing block of anything fixed inside it, so the bar goes solid. */
.topbar { backdrop-filter: none; background: var(--bg); }
.run-status {
  position: fixed; left: 0; right: 0; bottom: 0; z-index: 7; min-height: 30px;
  padding: 0 var(--gutter) !important; border-top: 1px solid var(--line);
  background: var(--surface) !important; font: 600 0.8rem var(--font-num); color: var(--text-2);
}
.run-status::after { content: "multi-mp3"; margin-left: auto; color: var(--text-3); font-weight: 400; }
.run-bar { bottom: 30px; }
.player { bottom: 0; }

/* Rows: hairlines, tighter, buttons as text until pointed at. */
.link-row, .lib-row, .pl-line { padding: 8px 0; }
.link-label { font-size: 0.95rem !important; }
.btn { border-radius: 3px; min-height: 32px; }
.lib-actions .btn, .report-head .btn { background: transparent; border-color: transparent; color: var(--text-2); }
.lib-actions .btn:hover { border-color: var(--line-strong); color: var(--text); }
.lib-actions .btn-ghost-danger { color: var(--bad); }
.cover { width: 36px; height: 36px; border-radius: 3px; }
.lib-row { grid-template-columns: 36px minmax(0, 1fr) minmax(120px, 200px) auto; }
.lib-name { font-size: 0.95rem; }
.lib-meta { font-size: 0.8rem; }
.lib-meta .num, .pl-sub .num { font-size: 1em; }

/* Bars become a 2px rule. */
.bar, .bar .fill { height: 2px; border-radius: 0; }
.progress .num { font-size: 0.8rem; }

/* Live lanes: the provider is a ruled heading, not a block. */
.lane + .lane { margin-top: 20px; }
.lane-head { border-bottom: 1px solid var(--line); padding-bottom: 6px; }
.lane-toggle { font-size: 1rem; }
.trk { padding: 3px 4px; font-size: 0.86rem; }

/* Panels that were filled boxes become ruled sections. */
.report, .queue { background: none; border-top: 1px solid var(--line-strong); border-bottom: 1px solid var(--line-strong); border-radius: 0; padding: 12px 0; }
.pl-log-pane, .run-log pre { border-radius: 3px; }
.table th { font-size: 0.75rem; }
.table td { padding: 7px 12px 7px 0; }

/* The playlist page: a ledger of files. */
.pl-page-head .cover { width: 88px; height: 88px; }
.song { padding: 3px 4px; border-radius: 0; }
.song-title { font-size: 0.92rem; }

@media (max-width: 760px) {
  .run-status { justify-content: flex-start; }
  .topbar-inner { padding-top: 6px; }
  .chip { border-radius: 3px; }
  .lib-row { grid-template-columns: 36px minmax(0, 1fr); row-gap: 6px; }
  .lib-row .progress { grid-column: 2 / -1; }
  .lib-row .lib-actions { grid-column: 2 / -1; flex-wrap: nowrap; overflow-x: auto; scrollbar-width: none; }
  .lib-actions .btn { flex: none; padding: 0 10px; }
  .link-row .sync { grid-row: 2; }
}
```

#### C · Covers: `dirs/c-covers.css`

```css
/* C · Covers. The library as a shelf: playlists are their cover art first, in a grid of tiles, and
   the playlist page opens on a large cover. Its signature is the run dock, a raised bar floating
   over the Links list instead of a full-width strip. Same tokens; depth from surface lightness
   (no borders inside tiles, no glow). Data rows (Live, History, reports) stay rows. */

/* Library: a grid of tiles. */
#file-list { display: grid; grid-template-columns: repeat(auto-fill, minmax(196px, 1fr)); gap: 18px; }
#file-list > :not(.lib-row) { grid-column: 1 / -1; }
.lib-row {
  grid-template-columns: minmax(0, 1fr); grid-auto-rows: auto; gap: 8px;
  padding: 10px 10px 12px; border: 0; border-radius: var(--r-lg); background: var(--surface);
  align-content: start;
}
.lib-row .cover { width: 100%; height: auto; aspect-ratio: 1; border-radius: var(--r); }
.lib-row .cover .icon { width: 36px; height: 36px; }
.lib-row .progress { grid-column: 1; }
.lib-row .progress .num { min-width: 0; }
.lib-row .lib-actions { justify-content: flex-start; gap: 6px; }
.lib-row .lib-actions .btn { min-height: 30px; padding: 0 10px; font-size: 0.82rem; }
.lib-row .lib-actions .btn-ghost-danger { margin-left: auto; }
.lib-name { white-space: normal; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; font-size: 1.02rem; }
.lib-meta { font-size: 0.84rem; }
.lib-meta .num { font-size: 0.9em; }   /* 0.86em of 0.8rem was 10.7px, under the 11px floor */

/* Links: a tile-like row per playlist, the provider logo larger. */
.link-row .brand-svg { width: 22px; height: 22px; }

/* The run dock. */
.run-bar {
  bottom: 16px; margin: 24px auto 0; max-width: 760px; border: 0; border-radius: var(--r-lg);
  background: var(--raised); box-shadow: var(--shadow); padding: 12px 14px;
}

/* Live: each provider sits on its own surface. */
.lane { background: var(--surface); border-radius: var(--r-lg); padding: 14px 16px 6px; }
.lane + .lane { margin-top: 18px; }
.lane-head { border-bottom: 0; padding-bottom: 4px; }
.pl-row:last-child { border-bottom: 0; }
.track-head { background: var(--surface); }

/* The playlist page opens on its cover. */
.pl-page-head { align-items: flex-end; gap: 28px; }
.pl-page-head .cover { width: 220px; height: 220px; border-radius: var(--r-lg); box-shadow: var(--shadow); }
.pl-page-head h1 { font-size: clamp(1.8rem, 4vw, 2.6rem); }

@media (max-width: 760px) {
  /* Two tiles across left each tile 170px and stacked its buttons (2,626px for nine playlists):
     on a phone a tile is a shelf row instead, the cover 88px beside its words. */
  #file-list { grid-template-columns: minmax(0, 1fr); gap: 10px; }
  .lib-row { grid-template-columns: 88px minmax(0, 1fr); column-gap: 14px; row-gap: 8px; padding: 8px; }
  .lib-row .cover { width: 88px; grid-row: span 2; }
  .lib-row .progress { grid-column: 2; align-self: end; }
  .lib-row .lib-actions { grid-column: 1 / -1; flex-wrap: nowrap; overflow-x: auto; scrollbar-width: none; }
  .lib-row .lib-actions .btn { min-height: 44px; flex: none; }
  .lib-row .lib-actions .btn-ghost-danger { margin-left: auto; }
  .lib-meta { gap: 2px 8px; }
  .run-bar { bottom: 8px; margin: 16px 0 0; padding: 8px 10px; }
  .lane { padding: 10px 10px 4px; margin-inline: calc(-1 * var(--gutter) / 2); }
  .pl-page-head .cover { width: 100%; height: auto; aspect-ratio: 1; max-width: 320px; }
}
```
