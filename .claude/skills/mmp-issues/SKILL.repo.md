---
name: mmp-issues
description: "Log Multi-MP3 work as GitHub issues in the house format: one parent per piece of work with a sub-issue per part (engine, Spotify, YouTube, SoundCloud, web UI, tooling), the label set, milestones and the Project board. Use whenever the owner mentions a feature, change, bug, idea, task or decision (log it without being asked), when asked to go through the Inbox issue, and whenever anyone asks to work on, pick up, finish or close an issue."
---

# Multi-MP3's GitHub issues

GitHub issues on `TC6IDM/Multi-MP3` are the to-do list. CLAUDE.md keeps the why, the gotchas and
the incidents behind the code, and links issues by number. Every repo-specific value (repo, Project
number, milestones, labels, board fields) lives in `config.mjs` in this folder; the scripts read it
from there. The scripts themselves come from claude-workflow (`.claude/workflow.lock.json` says
which version).

## The repo is public

Never put in an issue, a comment or a PR: anything from `.env` (`NOTIFY_URL`, `WEB_USERNAME`,
`WEB_PASSWORD`, `CLIENTID`, `CLIENTSECRET`), a SoundCloud `client_id` or OAuth token, a private
playlist's link, a share link's `si=` part, or a path or log line that names the owner's computer
account. Say "a 460-track SoundCloud playlist", and give the track's public title when the title is
what broke. Logs and records stay on disk (`downloads/.state/`, `downloads/.errors/`).

<!-- shared -->

## In this repo

## Labels (every issue gets one of each group that applies)

| Group | Labels |
|---|---|
| Type | `type:epic` (parent), `type:feature`, `type:bug`, `type:task`, `type:research`, `type:decision` |
| Part | `platform:engine` (what every provider shares: coordinator, yt-dlp engine, records, tidy, loudness, CLI), `platform:spotify`, `platform:youtube`, `platform:soundcloud` (only that provider), `platform:web` (`web_app.py`, `templates/`, `static/`), `platform:tooling` (Docker, CI, tests, `.claude/`). A parent carries its children's. |
| Area | `area:matching` `tagging` `loudness` `tidy` `state` `rate-limit` `links` `docker` `a11y` `devx` `docs` |
| Priority | `P0` loses or mislabels files, or nothing downloads · `P1` next up · `P2` soon · `P3` nice to have |
| Size | `size:S` about one session · `size:M` two or three · `size:L` a week or more |
| Who | `who:claude` · `who:you` (a decision, an account, the owner's own library) · `who:together` (a full download run, or CopyTrans and the iPhone) |
| Status | `status:blocked` · `status:needs-decision` |
| Check | `device:untested` (built, but still to be seen in a real run or on the iPhone), then `device:checked` |

`inbox` is only for the pinned Inbox issue. The full list with colours and descriptions is `LABELS`
in `config.mjs`.

## Milestones

`Now`, then `Later` (`MILESTONES` in `config.mjs`). A sub-issue can sit in a different milestone
from its parent.

## Titles and bodies

Titles: plain words, the outcome, part first on a sub-issue (`Engine: …`, `Spotify: …`,
`YouTube: …`, `SoundCloud: …`, `Web UI: …`, `Tooling: …`, `Decision: …`, `Research: …`).

Parent body:

```markdown
**Source:** owner, <date> (or where it came from, e.g. CLAUDE.md "Known issues").

## What
<what the owner sees or can do, specific enough to build from>

## Today
<what already exists, with file names; say if part is built>

## Rules / open questions
<CLAUDE.md rules it touches (never lose an existing file, folder names stay byte-identical, rate limits, ID3v2.3); decisions still needed, with a recommendation>

## Done when
- [ ] sub-issues done
- [ ] an offline test covers it; CLAUDE.md / README updated
```

Sub-issue body: what this part does, then `- [ ]` steps naming the real files and the test file.
Say **Blocked by …** at the top when it is. A check that needs a real download or the iPhone is its
own box, and the issue is `who:together` when nothing else is left. Decision issues list the options
and a recommendation.
