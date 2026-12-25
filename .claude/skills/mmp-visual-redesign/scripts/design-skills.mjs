#!/usr/bin/env node
// The third-party design skills the visual-redesign method reads, by step, and the one command that
// brings the missing ones (claude-workflow#35). The list, with one exact version of each, is
// design-skills.json beside this file.
//
//   node design-skills.mjs                    every skill by step: where it is here, or that it is missing
//   node design-skills.mjs --step 2           what to read at that step, as file paths
//   node design-skills.mjs --check            one line; exit 1 when a core skill is missing
//   node design-skills.mjs --install          bring the missing core skills
//   node design-skills.mjs --install a,b      bring these (an optional or a by-hand one is named like this)
//   … --repo <path>                           another repo than the one this file is in
//   … --into <folder>                         where to put them (from the repo's root)
//   … --dry                                   say what would be brought; write nothing
//
// They go in <prefix>-visual-redesign/skills/<name>/, inside the method's own skill: Claude Code lists only
// .claude/skills/<name>/SKILL.md, so these cost no session anything until a step reads one. A repo that has a
// skill in .claude/skills/ already keeps using that copy, and nothing here ever replaces a skill that is there.
// A repo leaves one out with `export const DESIGN_SKILLS_SKIP = { <name>: 'why' }` in its config.mjs.
//
// Needs git and the network only for --install. Nothing that was fetched is run.
import { existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { execFileSync } from 'node:child_process';
import { tmpdir } from 'node:os';
import { dirname, join, resolve, relative } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
export const readList = (file = join(HERE, 'design-skills.json')) => JSON.parse(readFileSync(file, 'utf8')).skills;

/** "2, 3 (motion)" -> ['2', '3']. */
export const stepsOf = s => String(s.step).replace(/\([^)]*\)/g, '').split(',').map(x => x.trim()).filter(Boolean);

/** The repo's skill folders that matter here: { skills, own } (own: the method's own folder, or null). */
export function places(repo) {
  const skills = join(repo, '.claude', 'skills');
  const name = existsSync(skills) ? readdirSync(skills).find(d => d.endsWith('-visual-redesign')) : null;
  return { skills, own: name ? join(skills, name) : null };
}

/** Where a skill is in this repo, or null. The repo's own copy wins over the one inside the method. */
export function whereIs(repo, name) {
  const { skills, own } = places(repo);
  return [join(skills, name), own && join(own, 'skills', name)].find(d => d && existsSync(join(d, 'SKILL.md'))) || null;
}

/** The core skills this repo should have and does not. */
export const missingCore = (list, repo, skip = {}) => list.filter(s => s.group === 'core' && !(s.skill in skip) && !whereIs(repo, s.skill));

async function skipped(repo) {
  const { skills } = places(repo);
  const issues = existsSync(skills) ? readdirSync(skills).find(d => existsSync(join(skills, d, 'config.mjs')) && d.endsWith('-issues')) : null;
  if (!issues) return {};
  try { return (await import(pathToFileURL(join(skills, issues, 'config.mjs')).href)).DESIGN_SKILLS_SKIP || {}; } catch { return {}; }
}

/** Is `file` (relative to the skill's folder) one to bring? `only` and `leaveOut` are files or folders ending in "/". */
export function wanted(s, file) {
  const hit = p => (p.endsWith('/') ? file.startsWith(p) : file === p);
  return (!s.only || s.only.some(hit)) && !(s.leaveOut || []).some(hit);
}

const TEXT = /\.(md|mjs|cjs|js|ts|json|html|css|csv|txt|ya?ml|sh)$|(^|\/)(LICENSE|NOTICE)[^/]*$/i;

/** Brings one skill at its exact commit into `dest`. git checks the content against that commit's own hash. */
export function install(s, dest) {
  if (!/^[0-9a-f]{40}$/.test(s.commit || '')) throw new Error('no exact commit in design-skills.json');
  const tmp = mkdtempSync(join(tmpdir(), 'design-skill-'));
  const git = (list, extra = {}) => execFileSync('git', ['-C', tmp, ...list],
    { encoding: 'utf8', timeout: 5 * 60000, stdio: ['pipe', 'pipe', 'pipe'], maxBuffer: 64 << 20, env: { ...process.env, GIT_TERMINAL_PROMPT: '0' }, ...extra });
  try {
    git(['init', '-q']);
    git(['remote', 'add', 'origin', s.url || `https://github.com/${s.source}`]);
    git(['fetch', '-q', '--depth', '1', '--filter=blob:none', 'origin', s.commit]); // the names only
    const base = s.path === '.' ? '' : `${s.path}/`;
    // Plain files only: no links, no submodules.
    const hash = new Map(git(['ls-tree', '-r', '-z', s.commit]).split('\0').map(l => l.match(/^100\d+ blob ([0-9a-f]+)\t(.+)$/s)).filter(Boolean).map(m => [m[2], m[1]]));
    const all = [...hash.keys()];
    const files = all.filter(f => f.startsWith(base) && wanted(s, f.slice(base.length)));
    if (!files.includes(`${base}SKILL.md`)) throw new Error(`no ${base}SKILL.md at ${s.commit.slice(0, 7)}`);
    // Somebody else's work goes in with its licence, from the repo's root when the skill has none of its own.
    const own = files.some(f => /^(LICENSE|COPYING)/i.test(f.slice(base.length)));
    const root = own ? null : all.find(f => /^(LICENSE|COPYING)[^/]*$/i.test(f));
    // Then just these files, in one go. (A checkout of a partial clone asked for them one by one, and failed on Windows.)
    git(['-c', 'fetch.negotiationAlgorithm=noop', 'fetch', '-q', '--no-tags', '--no-write-fetch-head', '--filter=blob:none', '--stdin', 'origin'],
      { input: [...files, ...(root ? [root] : [])].map(f => hash.get(f)).join('\n') + '\n' });
    const put = (rel, from) => {
      const to = join(dest, rel);
      mkdirSync(dirname(to), { recursive: true });
      const bytes = git(['cat-file', 'blob', hash.get(from)], { encoding: 'buffer' });
      writeFileSync(to, TEXT.test(rel) ? bytes.toString('utf8').replace(/\r\n/g, '\n') : bytes);
    };
    for (const f of files) put(f.slice(base.length), f);
    if (root) put('LICENSE', root);
    const { source, commit, path, licence, leaveOut, only } = s;
    writeFileSync(join(dest, 'UPSTREAM.json'), JSON.stringify({ about: 'Third-party skill, brought by design-skills.mjs. Not edited here.', source, commit, path, licence, ...(only ? { only } : {}), ...(leaveOut ? { leaveOut } : {}) }, null, 2) + '\n');
    return files.length;
  } catch (e) {
    rmSync(dest, { recursive: true, force: true }); // never half a skill
    throw new Error(String(e.stderr || e.message).trim().split('\n').pop());
  } finally { rmSync(tmp, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 }); }
}

export async function main(args) {
  const opt = n => { const i = args.indexOf(`--${n}`); return i >= 0 && args[i + 1] && !args[i + 1].startsWith('--') ? args[i + 1] : null; };
  const flag = n => args.includes(`--${n}`);
  const known = ['step', 'check', 'install', 'repo', 'into', 'dry', 'list'];
  const odd = args.filter(a => a.startsWith('--') && !known.includes(a.slice(2)));
  if (odd.length) { console.log(`unknown: ${odd.join(' ')}. Known: ${known.map(k => '--' + k).join(' ')}`); return 2; }
  let repo = opt('repo') ? resolve(opt('repo')) : HERE;
  if (!opt('repo')) while (!existsSync(join(repo, '.claude', 'skills')) && dirname(repo) !== repo) repo = dirname(repo);
  if (!existsSync(repo) || !statSync(repo).isDirectory()) { console.log(`no folder ${repo}`); return 2; }
  const list = readList(opt('list') || undefined);
  const skip = await skipped(repo);
  const rel = p => relative(repo, p).replace(/\\/g, '/');
  const missing = missingCore(list, repo, skip);
  const self = rel(fileURLToPath(import.meta.url));
  const how = `node ${self.startsWith('..') ? fileURLToPath(import.meta.url) + ' --repo ' + repo : self} --install`;

  if (flag('install')) {
    const { skills, own } = places(repo);
    const into = opt('into') ? resolve(repo, opt('into')) : own ? join(own, 'skills') : null;
    if (!into) { console.log('this repo has no <prefix>-visual-redesign skill: say where with --into .claude/skills'); return 2; }
    let want = missing;
    if (opt('install')) {
      const names = opt('install').split(',').map(x => x.trim()).filter(Boolean);
      const no = names.filter(n => !list.some(s => s.skill === n && s.commit));
      if (no.length) { console.log(`not in the list, or with no exact version there: ${no.join(', ')}`); return 2; }
      want = list.filter(s => names.includes(s.skill) && !whereIs(repo, s.skill));
    }
    if (!want.length) { console.log('design skills: nothing missing'); return 0; }
    let bad = 0;
    for (const s of want) {
      const dest = join(into, s.skill);
      if (flag('dry')) { console.log(`would bring ${s.skill} (${s.source}@${s.commit.slice(0, 7)}, ${s.licence}) into ${rel(dest)}`); continue; }
      if (existsSync(dest)) { console.log(`left alone: ${rel(dest)} is there, without a SKILL.md`); bad++; continue; }
      try { console.log(`brought ${s.skill}: ${install(s, dest)} file(s), ${s.source}@${s.commit.slice(0, 7)}, ${s.licence}`); }
      catch (e) { bad++; console.log(`FAILED ${s.skill}: ${e.message}`); }
    }
    return bad ? 1 : 0;
  }

  if (flag('check')) {
    console.log(missing.length ? `design skills missing: ${missing.map(s => s.skill).join(', ')}. Bring them: ${how}` : 'design skills: every core skill is here');
    return missing.length ? 1 : 0;
  }

  const one = opt('step');
  const steps = [...new Set(list.flatMap(stepsOf))].sort((a, b) => a - b).filter(n => !one || n === one);
  if (!steps.length) { console.log(`no design skill is read at step ${one}`); return 0; }
  for (const n of steps) {
    console.log(`Step ${n}`);
    for (const s of list.filter(x => stepsOf(x).includes(n))) {
      const at = whereIs(repo, s.skill);
      if (!at && s.group !== 'core' && one) continue; // at a step, only what can be read or should be here
      const place = at ? `read ${rel(join(at, 'SKILL.md'))}` : s.skill in skip ? `left out here: ${skip[s.skill]}` : s.group === 'core' ? 'MISSING' : s.group === 'by-hand' ? `not here; by hand: ${s.why}` : 'not here (optional)';
      console.log(`  ${s.skill}: ${s.use}\n      ${place}`);
    }
  }
  if (missing.length) console.log(`\nMissing: ${missing.map(s => s.skill).join(', ')}. Bring them before the round starts: ${how}`);
  return 0;
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) process.exitCode = await main(process.argv.slice(2));
