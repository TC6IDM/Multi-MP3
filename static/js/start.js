// Opens the page, once the others are there.
'use strict';

// ── Start ───────────────────────────────────────────────────────────────

// How much of the window the two bars cover, for what the keyboard scrolls to (#318). The bottom one
// is higher with its settings open, and gone (0) on the other tabs.
const barsMoved = new ResizeObserver(() => {
  const root = document.documentElement.style;
  root.setProperty('--top-room', document.querySelector('.topbar').offsetHeight + 'px');
  root.setProperty('--bar-room', (barSticks() ? $('run-bar').offsetHeight : 0) + 'px');
});
barsMoved.observe(document.querySelector('.topbar'));
barsMoved.observe($('run-bar'));

loadLinks();
// "Check for Updates" in the menu of the app's icon
if (new URLSearchParams(location.search).has('updates')) {
  history.replaceState(null, '', '/#system');
  selectTab('system');
  checkForUpdates();
} else {
  selectTab(START_TAB || 'links');
  if (START_TAB !== 'system') lookForNewer();
}
setInterval(lookForNewer, 6 * 3600 * 1000);      // a page that stays open for days
loadReportCount();
keepPolling();
