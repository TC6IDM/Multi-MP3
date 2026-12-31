---
name: rustunes-fork-for-iphone
description: "The owner chose a fork of rustunes to send songs and playlists to the iPhone from Multi-MP3; what was tried on 2026-12-30, what blocks it, how WSL reaches the phone"
metadata:
  node_type: memory
  type: project
  originSessionId: f1edaf2c-b8b3-4923-a844-53450bf7f82b
  modified: 2026-12-31T07:38:39.768Z
---

Decided by the owner on 2026-12-30 (#377): our own fork of rustunes (https://github.com/fbiba/rustunes, MIT, Rust, 0.5.0 tried), later built into Multi-MP3 with a page. Plan: #378, with #379 to #384 under it. Until then CopyTrans by hand.

**Where it stands (2026-12-31).** The fork is https://github.com/TC6IDM/rustunes: `master` is upstream untouched, our changes are on `multi-mp3` (draft PR 1 there, inside our own fork; never merge it into `master`, or an update of theirs no longer comes in cleanly). An update: sync `master`, then merge it into `multi-mp3`.
- **The dry run accepts the owner's phone** (#379): 325 tracks, 0 deletions, 0 conflicts. Nothing was ever sent to the phone with it.
- What had to be accepted, all left by CopyTrans: 28 sync numbers shared by 65 albums; a lone `.plist.cig2` in `iTunes_Control/Sync/Media`; covers numbered under 100; playlist covers; songs that don't read as clean audio.
- Left in #379: one full test run on exactly the pushed code, and a dry run in which a new song is planned (1 of the 3 test songs was there already, 2 were refused).
- No playlist command yet (#380); the notes on that issue say how to build it. An update carries the whole list, so read the list from the phone first. A playlist made on the iPhone itself has no sync number and probably can't be changed.

**WSL reaches the phone without usbipd:** a Unix socket in WSL whose traffic a small Windows Python relay carries to Apple's own service on 127.0.0.1:27015. CopyTrans keeps working, unlike with [[iphone-usbipd-conflict]]. The scripts are in `rustunes-try` on the Desktop of the owner's laptop and in the hand-off file of 2026-12-31. The compiler comes from Nix, and the tests need `umask 077` set inside it.

**What can be lost:** the phone's media library only (songs, playlists, play counts, anything else a computer put there). It deletes only files it wrote itself and leftover song files in the music folders.

**Why:** the owner wants playlists on the iPhone without CopyTrans, and rustunes already does the signing Apple asks for.

**How to apply:** start at #379. Never run `clear` (removes every song) or `sync` (can remove songs); `push` only adds. The first write to the phone is #381: the owner's yes right before it; a backup isn't needed, they have the songs on the computer (2026-12-31). Writing to rustunes' author needs a yes too. It is Linux only, so Windows and Mac need a port (#382), and Docker can't reach the phone. The sync itself: [[iphone-sync-research]].
