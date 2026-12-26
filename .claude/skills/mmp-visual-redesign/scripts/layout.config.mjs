// What the layout sweep needs to know about THIS product: how to reach each state. The repo owns
// this file (a workflow sync never overwrites it); layout.config.template.mjs documents the shape.
//
// The server is the throwaway one on the made-up demo library (../demo/seed_demo.py), never 8080
// (the owner's) and never the real downloads/ or links.txt: the repo is public, and a finding's
// screenshot of the real library would publish its playlists.
//
//   .venv\Scripts\python -X utf8 .claude/skills/mmp-visual-redesign/demo/seed_demo.py
//   $env:OUTPUT_DIR = "$env:TEMP\mmp-demo\downloads"; $env:LINKS_FILE = "$env:TEMP\mmp-demo\links.txt"
//   .venv\Scripts\uvicorn web_app:app --host 127.0.0.1 --port 8082
//   node .claude/skills/mmp-visual-redesign/scripts/layout-sweep.mjs
//
// The states are capture.steps.js's fourteen, reached the same way, and three the redesign added. The web UI lays out in CSS
// only, so each state is opened once per device class and measured through its sizes.
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const BASE = process.env.BASE || 'http://127.0.0.1:8082';
const LIVE_JS = fileURLToPath(new URL('../demo/live.js', import.meta.url));
const LONG = 'Songs I Found At 3am While Pretending To Study For Finals (Extended Edition)';

// capture.config.mjs's sizes. 768x1024 is a tablet held upright: touch, so it runs as a phone.
const touch = { isMobile: true, hasTouch: true, deviceScaleFactor: 2 };
export const classes = {
  desk: { sizes: [[1280, 800], [1440, 900], [1024, 640]], ctx: {} },
  phone: { sizes: [[390, 844], [375, 667], [320, 568], [768, 1024]], ctx: touch },
};

// True by design, learned by looking (2026-12-18, the first sweep):
//  * the skip link (`a.skip`) waits off-screen until focused;
//  * a title cut with an ellipsis (`.song-title`, Live's `.pl-name`): the sweep measures the whole
//    text run, and the element's own overflow:hidden is not among the boxes it clips by, so the
//    hidden part "overlaps" the size or counter beside it. On screen the cut is clean at 320-768.
export const noise = new RegExp([
  'skip-link', 'sr-only', 'visually-hidden', 'a\\.skip "Skip to content"',
  'span\\.song-title "[^"]*" / .*span\\.song-size', '(a\\.pl-name|#pl-\\d+) "[^"]*" / .*span\\.num',
].join('|'));

export const measure = {
  framed: false,
  floor: { px: 11 },          // the owner's floor for this UI (2026-12-18): dense lists may go to 11px
  font: null,
  dialogSel: 'dialog[open]',
  actionsSel: '.dialog-actions',
  skipFixedPairs: true,       // the sticky header floats over scrolling content by design
};

/** The page's poll would call an idle server's run finished: answer it as running instead. */
const RUNNING = {
  running: true, current_job_id: 'demo-live', current_status: 'running', queue: [],
  spotdl: true, deno: true, providers: ['spotify', 'youtube', 'soundcloud'],
  speeds: ['careful', 'balanced', 'fast'], default_speed: 'balanced', output_dir: 'downloads',
  notify_configured: false,
};

const filled = (page, id) => page.waitForFunction(i => {
  const el = document.getElementById(i);
  return el && el.children.length > 0 && !el.querySelector('.empty');
}, id, { timeout: 15000 }).catch(() => {});

export async function run(h, browser) {
  for (const cls of h.classNames()) {
    const [w0, h0] = h.classes[cls].sizes[0];
    for (const theme of (process.env.THEMES || 'dark,light').split(',')) {
      const ctx = await h.newContext(browser, cls, [w0, h0]);
      const page = h.watch(await ctx.newPage(), cls);
      await page.emulateMedia({ colorScheme: theme });
      const t = label => `${label}-${theme}`;
      // Always a fresh page: from /#live to /#library only the hash changes, the page is not
      // reloaded, and the first sweep shot the Library still "Downloading" from the Live demo.
      const go = async (path, id) => {
        await page.goto('about:blank');
        await page.goto(BASE + path);
        if (id) await filled(page, id);
      };

      await go('/#links', 'link-list');
      await h.resizeThrough(page, t('01-links'), cls);
      await page.evaluate(() => document.querySelector('#raw-editor summary').click());
      await h.resizeThrough(page, t('03-links-text-editor'), cls);

      if ([t('04-live'), t('05-live-playlist-open'), t('06-live-run-log')].some(h.wants)) {
        await page.route('**/api/status', r => r.fulfill({ json: RUNNING }));
        await page.route('**/api/jobs/demo-live/events', r => r.fulfill({ status: 204, body: '' }));
        await go('/#live');
        await page.waitForFunction(() => typeof handleLiveEvent === 'function' && attachedJobId === 'demo-live');
        await page.evaluate(readFileSync(LIVE_JS, 'utf8'));     // a script tag needs the page's nonce
        await page.evaluate(() => mmpDemoLive());
        await h.resizeThrough(page, t('04-live'), cls);
        await page.evaluate(() => {
          const b = [...document.querySelectorAll('#provider-accordion button[aria-expanded="false"]')]
            .find(x => /GYM ROTATION/.test(x.closest('li,div')?.textContent || ''));
          if (b) b.click();
        });
        await h.resizeThrough(page, t('05-live-playlist-open'), cls);
        await page.evaluate(() => document.querySelector('.run-log summary').click());
        await h.resizeThrough(page, t('06-live-run-log'), cls);
        await page.unroute('**/api/status');
        await page.unroute('**/api/jobs/demo-live/events');
      }

      await go('/#library', 'file-list');
      await h.resizeThrough(page, t('07-library'), cls);
      await page.evaluate(() => document.getElementById('btn-report').click());
      await page.waitForFunction(() => !document.getElementById('failed-report')?.hidden).catch(() => {});
      await h.resizeThrough(page, t('08-library-failed-report'), cls);
      await go('/#library', 'file-list');
      await page.fill('#lib-search', 'mix');   // a row has no expander: the search is the other state
      await h.resizeThrough(page, t('09-library-search'), cls);
      await go('/#library', 'file-list');
      await page.evaluate(() => document.getElementById('btn-reset-all').click());
      await page.waitForSelector('dialog[open]');
      await h.resizeThrough(page, t('10-library-reset-dialog'), cls);   // never press OK
      await page.evaluate(() => document.querySelectorAll('dialog[open]').forEach(d => d.close()));

      await go('/#history', 'history-list');
      await h.resizeThrough(page, t('11-history'), cls);
      if (h.wants(t('15-history-run-open'))) {
        const names = (count, ...some) => ({ count, names: some });
        await page.route('**/api/jobs/*/changes', r => r.fulfill({ json: { kept: true, playlists: [
          { provider: 'soundcloud', key: 'a', name: 'GYM ROTATION', url: 'x', done: 82, failed: 9, pending: 0, unavailable: 4, total: 95, retry: true,
            new: names(5, 'Electric Highway', 'Golden Signals (Extended Mix)', 'Neon Arcade', 'Slow Parade', 'Glass Echoes'),
            youtube: names(1, 'Velvet Highway'), missing: names(4, 'Lucky Signals', 'Paper Parade', 'Broken Parade', 'Wild Window'), removed: names(0) },
          { provider: 'soundcloud', key: 'b', name: LONG, url: 'y', done: 36, failed: 0, pending: 0, unavailable: 0, total: 48, retry: false,
            new: names(0), youtube: names(0), missing: names(0), removed: names(2, 'Neon Tides', 'Slow Arcade') },
        ] } }));
        await page.evaluate(() => document.querySelector('.run-open').click());
        await page.waitForSelector('.run-playlist');
        await h.resizeThrough(page, t('15-history-run-open'), cls);
        await page.unroute('**/api/jobs/*/changes');
      }
      await go('/#links', 'link-list');
      await page.evaluate(() => document.getElementById('run-settings').click());
      await h.resizeThrough(page, t('16-links-run-settings'), cls);
      await go('/#system', 'sys-facts');
      await h.resizeThrough(page, t('12-system'), cls);
      await go('/playlist/GYM%20ROTATION');
      await page.waitForSelector('main');
      await h.resizeThrough(page, t('13-playlist-page'), cls);
      await page.evaluate(() => document.querySelectorAll('[data-missing] .song-open')[0].click());
      await h.resizeThrough(page, t('17-playlist-page-song-open'), cls);
      await go('/playlist/' + encodeURIComponent(LONG));
      await page.waitForSelector('main');
      await h.resizeThrough(page, t('14-playlist-page-long-name'), cls);
      await ctx.close();
    }
  }
}
