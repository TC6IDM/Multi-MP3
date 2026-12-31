---
name: release-rush-or-regular
description: How a Multi-MP3 release goes out - the regular way unless the owner says they are short on time
metadata:
  node_type: memory
  type: feedback
  originSessionId: b2f0d85b-eaa8-471c-b873-2399a5b0eb09
  modified: 2026-12-28T19:14:24.806Z
---

A release goes out the regular way (GitHub's Macs, an Intel one has to pass first) unless the owner says they are in a rush. Then it is "Publish it now": the Mac app is put together on Linux, published without waiting for any Mac, and tried on the Macs right after.

**Why:** 2026-12-28, after 2.1.3 waited hours for GitHub's Macs: "Do option 1 when I'm short on time, but if I don't say I'm in a rush, just do it the regular way with Apple on GitHub".

**How to apply:** never pick the quick way because the Macs are slow; mention that it is there and wait for them to say they are short on time. That word counts for one release. Afterwards read the Mac tries of that run and fix a red one first. See [[check-ci-after-each-push]].
