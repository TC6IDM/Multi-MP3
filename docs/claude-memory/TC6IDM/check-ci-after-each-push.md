---
name: check-ci-after-each-push
description: "In a sprint here CI runs on every push, not only at checkpoints; read the last run before beginning the next issue"
metadata:
  node_type: memory
  type: feedback
  originSessionId: b2f0d85b-eaa8-471c-b873-2399a5b0eb09
  modified: 2026-12-26T23:06:02.707Z
---

On 2026-12-26 the owner had to ask why CI kept failing: nine runs of the `browser` job had been red since #320, unread.
The `sprint: running` label doesn't skip CI in this repo (`ci.yml` has no such rule), whatever `finish` prints.

**Why:** a red check on every push looks like nobody is watching, and one cause hides the next.
**How to apply:** before `begin`, read the newest finished CI run of the sprint branch (`gh run list --workflow CI --branch <branch>`);
red means fix that first, as its own `CI: …` commit. The browser job runs on Linux, where the text font is wider than on Windows.
