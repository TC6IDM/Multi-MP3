#!/usr/bin/env node
// SessionStart: keep a Mac awake while this Claude Code process lives (#24).
//
// A Mac set to sleep when idle freezes an unattended turn: calls hang on dropped connections,
// timeouts stop counting while it sleeps, replies are cut off. `caffeinate -i -s -w <pid>` holds off
// idle sleep only, ends by itself with the session, and never stops the display sleeping or the lid
// closing it. A running sprint has its own, on every system (<prefix>-sprint/keep-awake.mjs); this one
// covers the rest of a session, on a Mac.
//
// Never fails the session: anything unexpected is skipped silently.
// LET_MAC_SLEEP=1 (or <PREFIX>_LET_MAC_SLEEP=1 for one repo) turns it off.
import { execFileSync, spawn } from 'node:child_process';

/** The nearest ancestor that is Claude Code itself (the hook runs under a shell). */
function claudeProcess() {
  let pid = process.ppid;
  for (let hop = 0; hop < 8 && pid > 1; hop++) {
    const [parent, ...command] = execFileSync('ps', ['-o', 'ppid=,comm=', '-p', String(pid)], { encoding: 'utf8' }).trim().split(/\s+/);
    if (/(^|\/)claude$/.test(command.join(' '))) return pid;
    pid = Number(parent);
  }
  return null;
}

try {
  if (process.platform === 'darwin') {
    const { PREFIX } = await import('./repo.mjs');
    const off = process.env.LET_MAC_SLEEP === '1' || process.env[`${PREFIX.toUpperCase()}_LET_MAC_SLEEP`] === '1';
    const pid = off ? null : claudeProcess();
    if (pid) {
      let running = false;
      try { running = execFileSync('pgrep', ['-f', `caffeinate -i -s -w ${pid}$`], { encoding: 'utf8' }).trim() !== ''; } catch { /* none yet */ }
      if (!running) spawn('caffeinate', ['-i', '-s', '-w', String(pid)], { detached: true, stdio: 'ignore' }).unref();
    }
  }
} catch { /* a help, never a reason to fail */ }
