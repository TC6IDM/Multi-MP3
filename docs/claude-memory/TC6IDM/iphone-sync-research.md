---
name: iphone-sync-research
description: "Where the finished CopyTrans Manager reverse engineering is kept (2026-12-30), so it is read instead of done again"
metadata:
  node_type: memory
  type: reference
  originSessionId: f1edaf2c-b8b3-4923-a844-53450bf7f82b
  modified: 2026-12-31T04:46:47.241Z
---

How CopyTrans puts songs and playlists on the iPhone was worked out on 2026-12-30 with REA, Ghidra and Frida. **Don't record or decompile it again: read it.**

- **Public write-up:** GitHub #373 (parent), #375 (order of a sync), #376 (playlists; read its corrections at the end too).
- **Private, on the owner's PC only:** the folder `CopyTrans-REA` on the Desktop. `FINDINGS.md` first; then the recordings, the sync files, the decompiled functions, the two recorder scripts and the REA evidence bundle. It holds names and ids of the owner's PC and phone: never copy from it into the repo or an issue.
- **The program that matters is CopyTrans Manager** (the owner), not CopyTrans. The apps are packed with Themida, and that is left alone; the helper beside them isn't protected.
- **Confirmed by the owner on the phone:** playlists made in Manager appear in Apple Music with their songs in the right order.

**Traps when recording again:** detaching Frida through REA hung for minutes; closing CopyTrans Manager normally ends it. Keep REA's results in files, they are huge.

Next step is not more research but the fork: [[rustunes-fork-for-iphone]].
