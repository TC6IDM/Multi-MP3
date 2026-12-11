// Keeps the computer working while a sprint runs, with its screens free to turn
// off (the owner: "the screen will be off but it will still be working
// overnight", in a terminal as in the VS Code extension). On a laptop with
// Modern Standby, Windows' screen-off timer puts the whole machine into standby,
// and a sprint waiting for its next wake then sits until someone touches the
// keyboard. VS Code holds a power request while it works; a terminal does not.
//
// sprint.mjs calls ensureKeepAwake() at every command while a sprint is on. It
// starts one detached watcher (this file, `node keep-awake.mjs watch <state>`)
// unless one is already running. The watcher holds the platform's "system
// required, display may sleep" request and lets go, and exits, once the sprint
// is no longer live: its state file gone, ended, or quiet for longer than a
// /loop wake (so a closed session never keeps the machine up for long).
// Quiet means neither the state file nor the heartbeat was written: every
// sprint.mjs command, the PostToolUse budget hook included, writes the
// heartbeat, so a long issue with no sprint command for an hour still holds.
// Closing the lid or pressing the power button still sleeps: those are the
// person's own choice, and no request overrides them.
import { spawn } from 'node:child_process';
import { existsSync, readFileSync, statSync, writeFileSync, rmSync } from 'node:fs';
import { platform } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

/** A /loop sprint wakes at most every 3600 s (ScheduleWakeup's cap); a little more for slack. */
export const LIVE_MINUTES = 75;

/** Whether a sprint still wants the machine awake: its state there, not ended, and it or the heartbeat written recently. */
export function sprintLive({ exists, mtimeMs, beatMs = 0, ended }, now = Date.now()) {
  return Boolean(exists) && !ended && now - Math.max(mtimeMs, beatMs) < LIVE_MINUTES * 60e3;
}

/** The heartbeat beside the state file: written at every sprint.mjs command while the sprint is on. */
const beatFile = stateFile => join(dirname(stateFile), 'keep-awake.beat');

/** The command that holds the request on this platform, or null where there is none. */
export function holdCommand(os = platform()) {
  if (os === 'win32') {
    // ES_CONTINUOUS | ES_SYSTEM_REQUIRED (no ES_DISPLAY_REQUIRED: the screens may go dark).
    // As a decimal: PowerShell reads 0x80000001 as a negative Int32.
    const script = "Add-Type -Namespace W -Name P -MemberDefinition '[DllImport(\"kernel32.dll\")] public static extern uint SetThreadExecutionState(uint f);'; "
      + 'while ($true) { [W.P]::SetThreadExecutionState([uint32]2147483649) | Out-Null; Start-Sleep -Seconds 300 }';
    return ['powershell.exe', ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-Command', script]];
  }
  if (os === 'darwin') return ['caffeinate', ['-i']]; // idle sleep held off; the display may sleep
  if (os === 'linux') return ['systemd-inhibit', ['--what=idle:sleep', '--why=a Claude sprint is running', 'sleep', 'infinity']];
  return null;
}

function readLive(stateFile) {
  try {
    const mtimeMs = statSync(stateFile).mtimeMs;
    let beatMs = 0;
    try { beatMs = statSync(beatFile(stateFile)).mtimeMs; } catch {}
    let ended = false;
    try { ended = JSON.parse(readFileSync(stateFile, 'utf8')).ended === true; } catch {}
    return sprintLive({ exists: true, mtimeMs, beatMs, ended });
  } catch { return false; }
}

function alive(pid) {
  try { process.kill(pid, 0); return true; } catch (e) { return e.code === 'EPERM'; }
}

/** Starts the watcher unless one is running. Quiet: a sprint never stops over this. */
export function ensureKeepAwake(stateFile) {
  try {
    if (process.env.SPRINT_KEEP_AWAKE === '0' || !holdCommand()) return false;
    // Claude is at work on the sprint: the watcher counts this as a sign of life.
    try { writeFileSync(beatFile(stateFile), new Date().toISOString()); } catch {}
    const pidFile = join(dirname(stateFile), 'keep-awake.pid');
    if (existsSync(pidFile) && alive(Number(readFileSync(pidFile, 'utf8')))) return true;
    const child = spawn(process.execPath, [fileURLToPath(import.meta.url), 'watch', stateFile], { detached: true, stdio: 'ignore', windowsHide: true });
    child.unref();
    writeFileSync(pidFile, String(child.pid));
    return true;
  } catch { return false; }
}

// The watcher itself.
if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1] && process.argv[2] === 'watch') {
  const stateFile = process.argv[3];
  const pidFile = join(dirname(stateFile), 'keep-awake.pid');
  const [cmd, args] = holdCommand() || [];
  let hold = null;
  const start = () => { try { hold = spawn(cmd, args, { stdio: 'ignore', windowsHide: true }); hold.on('exit', () => { hold = null; }); } catch { hold = null; } };
  const stop = () => {
    try { hold?.kill(); } catch {}
    try { if (Number(readFileSync(pidFile, 'utf8')) === process.pid) rmSync(pidFile, { force: true }); } catch {}
    process.exit(0);
  };
  if (!cmd || !readLive(stateFile)) stop();
  start();
  setInterval(() => {
    if (!readLive(stateFile)) stop();
    if (!hold) start(); // the holder died (a sleep and wake, say): hold again
  }, 60e3);
  process.on('SIGTERM', stop);
  process.on('SIGINT', stop);
}
