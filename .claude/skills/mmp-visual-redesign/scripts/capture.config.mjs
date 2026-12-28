// What capture-gen.mjs needs to know about THIS repo. A sync never touches this file.
import { readFileSync } from 'node:fs';

// A throwaway server on the demo library (../demo/seed_demo.py): never 8080 (the owner's) and
// never the real downloads/ or links.txt. The research run uses 8081; a redesign round uses this.
export const BASE = process.env.BASE || 'http://127.0.0.1:8082';

// The review sizes per device class. `mobile` opens as a real phone (touch, mobile viewport).
// CLAUDE.md's own check is 1280 and 390; the rest bracket them.
export const SIZES = {
  desktop: [[1280, 800], [1440, 900], [1024, 640]],
  mobile: [[390, 844], [375, 667], [320, 568], [768, 1024]],
};

export const ROLES = ['visitor'];              // no sign-in (BasicAuth is off on the throwaway server)
// The app follows prefers-color-scheme; capture.steps.js emulates it per run from CFG.theme.
export const THEMES = { dark: 'dark', light: 'light' };

// English only: the app has no other languages.
export const EXTRA = [];

/** Nothing is set through localStorage: the theme is the media query, and there is no language. */
export const storage = () => ({});

// The Live tab mid-run, without a run: capture.steps.js runs this script in the page. Its text, not
// its path: the page refuses a <script> without its nonce, and the steps can't read a file.
export const VARS = {
  liveDemo: readFileSync(new URL('../demo/live.js', import.meta.url), 'utf8'),
};
