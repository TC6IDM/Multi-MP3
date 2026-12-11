---
name: mmp-untangle
description: "Run one read-only untangle pass on an area of Multi-MP3's code: read the area whole, write its decision log, and log each fix as an issue, changing no code. Use whenever someone works on an untangle issue, or asks to audit or untangle a file or area."
---

# Untangle pass

<!-- shared -->

## In this repo

**Decision logs:** `docs/decision-logs/<area>.md`. None is written yet; the first pass makes the folder.

**The parent issue:** none yet. The first pass makes it, an epic with one sub-issue per area.

**When fixes happen:** when the area is next changed for another reason. A bug that can lose,
mislabel or re-download files is fixed on its own.

**Labels and milestones:** a tidy-up is `type:task`, `P3`, `Later`. A bug users hit is `type:bug`,
`P1` or `P2`, `Now`. A question is `type:research`, `Later`. Each takes its part's `platform:` label.

**What to leave alone here:**
- `src/downloaders/spotdl_runner.py` repeats small helpers on purpose: it runs in spotdl's own
  virtualenv and must not import `src`.
- The old output templates and folder naming. They look dated, but a changed folder name re-downloads
  the whole playlist.
- Checks that repeat across set-aside, promote, restore and reconcile. Each covers a different crash point.
- Comments that tell an incident. They are the reason the code looks like that.
