// How each page and dialog of THIS repo is reached, for a whole-app capture. A sync never touches
// this file. It is pasted into the browser run as it is: no imports, one object in parentheses.
//
// h = { page, CFG, step, shot, settle, sleep, call, click, open, closeDialogs, size }
//   step(name, reach, full = true)  reach() gets there, then a JPEG; full = false for a dialog or a first screen
//   open('/path')   click('css')   call(fn, arg) runs fn in the page   CFG.role, CFG.theme, CFG.locale, CFG.vars
// Never await something in the page that resolves only when a dialog closes: it hangs the run.
//
// The server must be the throwaway one on the demo library (capture.config.mjs). The Live tab is
// drawn by ../demo/live.js: /api/status is answered here as "running", so the page's poll does not
// call the run finished, and the job's event stream is answered empty. Both routes come off again
// after the Live steps, so every other tab is shown idle. Never press a dialog's OK.
({
  async start(h) {
    await h.page.emulateMedia({ colorScheme: h.CFG.theme === 'light' ? 'light' : 'dark' });
  },

  async each(h) {
    const p = h.page;
    // Always a fresh page: from /#live to /#library only the hash changes and nothing reloads, so
    // the Library was shot still "Downloading" from the Live demo (the first sweep, 2026-12-18).
    const fresh = async path => { await p.goto('about:blank'); await h.open(path); };
    const filled = id => p.waitForFunction(i => { const el = document.getElementById(i); return el && el.children.length > 0 && !el.querySelector('.empty'); }, id, { timeout: 15000 }).catch(() => {});

    await h.step('01-links', async () => { await fresh('/#links'); await filled('link-list'); });
    await h.step('02-links-first-screen', async () => { await fresh('/#links'); await filled('link-list'); }, false);
    await h.step('03-links-text-editor', async () => { await h.click('#raw-editor summary'); });

    await p.route('**/api/status', r => r.fulfill({ json: { running: true, current_job_id: 'demo-live', current_status: 'running', queue: [], spotdl: true, deno: true, providers: ['spotify', 'youtube', 'soundcloud'], speeds: ['careful', 'balanced', 'fast'], default_speed: 'balanced', output_dir: 'downloads', notify_configured: false } }));
    await p.route('**/api/jobs/demo-live/events', r => r.fulfill({ status: 204, body: '' }));
    await h.step('04-live', async () => {
      await fresh('/#live');
      await p.waitForFunction(() => typeof handleLiveEvent === 'function' && attachedJobId === 'demo-live');
      await p.evaluate(h.CFG.vars.liveDemo);
      await h.call(() => mmpDemoLive());
    });
    await h.step('05-live-playlist-open', async () => {
      await h.call(() => { const b = [...document.querySelectorAll('#provider-accordion button[aria-expanded="false"]')].find(x => /GYM ROTATION/.test(x.closest('li,div')?.textContent || '')); if (b) b.click(); });
    });
    await h.step('06-live-run-log', async () => { await h.click('.run-log summary'); });
    await p.unroute('**/api/status');
    await p.unroute('**/api/jobs/demo-live/events');

    await h.step('07-library', async () => { await fresh('/#library'); await filled('file-list'); });
    await h.step('08-library-failed-report', async () => { await h.click('#btn-report'); });
    // A Library row has no expander (its tracks are on the playlist page): the search is the
    // Library's other state. "mix" leaves a tracked playlist and the folder with no record.
    await h.step('09-library-search', async () => {
      await fresh('/#library'); await filled('file-list');
      await p.fill('#lib-search', 'mix');
    });
    await h.step('10-library-reset-dialog', async () => {
      await fresh('/#library'); await filled('file-list');
      await h.click('#btn-reset-all');
      await p.waitForSelector('dialog[open]');
    }, false);
    await h.closeDialogs();
    await h.step('11-history', async () => { await fresh('/#history'); await filled('history-list'); });
    await h.step('12-system', async () => { await fresh('/#system'); await filled('sys-facts'); });
    await h.step('13-playlist-page', async () => { await fresh('/playlist/GYM%20ROTATION'); await p.waitForSelector('main'); });
    await h.step('14-playlist-page-long-name', async () => {
      await fresh('/playlist/' + encodeURIComponent('Songs I Found At 3am While Pretending To Study For Finals (Extended Edition)'));
      await p.waitForSelector('main');
    });
  },
})
