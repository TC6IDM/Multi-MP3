---
name: rustunes-fork-for-iphone
description: "The owner chose a fork of rustunes to send songs and playlists to the iPhone from Multi-MP3; what was tried on 2026-12-30, what blocks it, how WSL reaches the phone"
metadata:
  node_type: memory
  type: project
  originSessionId: f1edaf2c-b8b3-4923-a844-53450bf7f82b
  modified: 2026-12-31T04:46:47.656Z
---

Decided by the owner on 2026-12-30 (#377): our own fork of rustunes (https://github.com/fbiba/rustunes, MIT, Rust, 0.5.0 tried), later built into Multi-MP3 with a page. Plan: #378, with #379 to #384 under it. Until then CopyTrans by hand.

**Tried, reading only. Nothing was ever sent to the phone with it:**
- 0.5.0 is installed in WSL Ubuntu, a clone of the source is in `rustunes` on the Desktop, and the scripts are in `rustunes-try` there.
- **WSL reaches the phone without usbipd:** `rt.sh` gives rustunes a Unix socket whose traffic a small Windows Python relay carries to Apple's own service on 127.0.0.1:27015. CopyTrans keeps working, unlike with [[iphone-usbipd-conflict]]. `wsl -d Ubuntu -- bash <rustunes-try>/rt.sh device check`; `afc.sh` does the same for afcclient.
- The phone is an iPhone 14 on iOS 27.3.1; rustunes' author only tested an iPhone 16 Pro Max.

**It refuses the owner's phone, even for `push --dry-run`, for two reasons (#379):**
1. 28 sync numbers are shared by 65 of the 279 albums: "ambiguous catalog album identity" (`catalogue/sqlite.rs`). Probably CopyTrans's doing, not proven.
2. A 21-byte `Sync_*.plist.cig2` stays in `iTunes_Control/Sync/Media`, also after CopyTrans Manager is closed. rustunes takes it for an interrupted sync and never removes another program's files.

No setting gets round either: it takes a change to the code.

**Playlists:** no command for them. Its notes say `insert_playlist` worked on a phone, and that `update_playlist` was never tried. An update must carry the whole list, so read the list from the phone first. A playlist made on the iPhone itself has no sync number and probably can't be changed (#380).

**Not known yet:** whether it takes our files (MP3, AAC .m4a, long mixes, sort titles).

**Why:** the owner wants playlists on the iPhone without CopyTrans, and rustunes already does the signing Apple asks for.

**How to apply:** start at #379. Never run `clear` (removes every song) or `sync` (can remove songs); `push` only adds. The first write to the phone is #381: a backup and the owner's yes first. Publishing the fork or writing to its author needs a yes too. It is Linux only, so Windows and Mac need a port (#382), and Docker can't reach the phone. The sync itself: [[iphone-sync-research]].
