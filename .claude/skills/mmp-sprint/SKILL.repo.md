---
name: mmp-sprint
description: "Work Multi-MP3's GitHub issues one after another, unattended, for as long as the Claude usage budget allows: picks the next issue Claude can do alone, builds and commits it, and checkpoints (push, one PR, issue notes) before the 5-hour or weekly limit runs out. Use when asked to sprint, burn down the board, 'do as many issues as you can', or work until the limit."
---

# Multi-MP3 sprint

<!-- shared -->

## In this repo

**What the sprint may not do, beyond the rules above:**
- Start a full-library download, from the CLI, Docker or the web UI's Download button. It spends the
  owner's real SoundCloud and YouTube budget. The guard blocks the commands; the button is on you.
- Touch the owner's `downloads/` or run against it. A small real download (a few tracks) goes to a
  scratch folder with its own links file, and only when the issue can't be checked offline.
- Edit, reformat or commit `links.txt`. The owner edits it all the time.
- Delete anything in the owner's library, including `_removed/` and the `- backup` folders.

**Before `start`.** The sprint needs a clean checkout, and an edited `links.txt` counts as a change.
Don't commit, stash or restore it: ask the owner. The checkout also needs its `.venv` (the checks
run from it), so a fresh worktree needs `uv sync --extra web --extra dev` first.

**Build and checks.**
- Offline tests for every change, beside the module's others in `tests/`. Anything that touches the
  network is checked by hand, never in the suite.
- `finish` runs ruff and mypy for what the commit touched (`CHECKS` in
  `../mmp-issues/config.mjs`). The full tests run on the PR only (CLAUDE.md, the owner, 2027-01-02):
  here, only the test files of what the issue changed, before the commit.
- UI changes: the Impeccable detector stays at 0 findings (the command is in CLAUDE.md,
  "Verification"), and the page is looked at at 1280px and 390px, dark and light.
- Anything that writes, moves, renames or tags files follows CLAUDE.md's "Never lose an existing
  file", with a test that the old file survives a failure half way.
- What only a real run or the iPhone can show: `finish N --needs-device`, with what to look for.
