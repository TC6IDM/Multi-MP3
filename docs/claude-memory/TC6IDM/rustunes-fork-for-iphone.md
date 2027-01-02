---
name: rustunes-fork-for-iphone
description: "The owner chose a fork of rustunes to send songs and playlists to the iPhone from Multi-MP3; what was tried on 2026-12-30, what blocks it, how WSL reaches the phone"
metadata:
  node_type: memory
  type: project
  originSessionId: f1edaf2c-b8b3-4923-a844-53450bf7f82b
  modified: 2027-01-02T07:53:43.657Z
---

Decided by the owner on 2026-12-30 (#377): our own fork of rustunes (https://github.com/fbiba/rustunes, MIT, Rust, 0.5.0 tried), later built into Multi-MP3 with a page. Plan: #378, with #379 to #384 under it. Until then CopyTrans by hand.

**Where it stands (2026-12-31).** The fork is https://github.com/TC6IDM/rustunes: `master` is upstream untouched, our changes are on `multi-mp3` (draft PR 1 there, inside our own fork; never merge it into `master`, or an update of theirs no longer comes in cleanly). An update: sync `master`, then merge it into `multi-mp3`.
- **The dry run accepts the owner's phone** (#379): 325 tracks, 0 deletions, 0 conflicts. Nothing was ever sent to the phone with it.
- What had to be accepted, all left by CopyTrans: 28 sync numbers shared by 65 albums; a lone `.plist.cig2` in `iTunes_Control/Sync/Media`; covers numbered under 100; playlist covers; songs that don't read as clean audio; an `iTunesCDB` that ends in up to 15 bytes of "1" and names another library than the phone's (`may_accompany`: only CopyTrans' file gets that leniency). Dates like `20220528` are accepted too.
- Left in #379, for the next time the phone is there: a dry run that plans a really new song and passes the check just before sending. The one of 2026-12-31 planned none, because of the two things above, fixed the same day.
- Not every failing test is ours: on WSL's 5.15 kernel (the desktop PC) the clock is coarse, so two or three `held_source` / `pcm` tests fail on upstream's own code too, and tests that name a folder after the clock clash now and then ("File exists").
- .m4a files with an extra text track hold YouTube chapters: rustunes refuses them, so the app takes the chapters out of the copy it sends (#384). Over 64 MiB is refused as well.
- **Playlists** (#380): `playlist list`, `create` and `update` on the branch `playlists`, a PR onto `multi-mp3`. An update always sends the whole list, read from the phone just before; a song taken out stays on the phone; an empty list, a song twice in one list, and playlists made on the iPhone are refused. Tried on the saved copy of the phone's library only. The phone is known to take an update with the whole list (CopyTrans sent one, [[iphone-sync-research]]); rustunes itself never sent one, so its check afterwards and the step that settles a sent playlist are still to be seen.
- **rustunes refused a library as old as the owner's** at the check after a real send: 326 songs, but 143,000 rows in the phone's change log, and it read 50,000 a table at most. Raised in the same branch, so send nothing with a build from before it.
- To try something without the phone: the complete capture under `~/.local/state/rustunes/runs/` in WSL on the desktop PC works with `--snapshot` (dry runs), and changing a copy of its database with SQL tries the check after a send.

- **The first real send worked on 2027-01-02** (#381), from Windows with the app's own code: new songs, a new playlist, a song added, one taken out, another order, and a playlist's cover (#397). In every session the phone also asks for covers of playlists that other programs made; the client has to decline those, or it refuses the whole session. The list of what is still to try is a comment on #381.

**WSL reaches the phone without usbipd:** a Unix socket in WSL whose traffic a small Windows Python relay carries to Apple's own service on 127.0.0.1:27015. CopyTrans keeps working, unlike with [[iphone-usbipd-conflict]]. The scripts are in `rustunes-try` on the Desktop of both the owner's computers. The compiler comes from Nix, and the tests need `umask 077` set inside it.

**What can be lost:** the phone's media library only (songs, playlists, play counts, anything else a computer put there). It deletes only files it wrote itself and leftover song files in the music folders.

**Why:** the owner wants playlists on the iPhone without CopyTrans, and rustunes already does the signing Apple asks for.

**How to apply:** start at #379. Never run `clear` (removes every song) or `sync` (can remove songs); `push` only adds. The first write to the phone is #381: the owner's yes right before it; a backup isn't needed, they have the songs on the computer (2026-12-31). Writing to rustunes' author needs a yes too: the owner wants to offer him our changes only once the first real send has worked (2026-12-31), so bring it up after #381. It is Linux only, so Windows and Mac need a port (#382), and Docker can't reach the phone. The sync itself: [[iphone-sync-research]].
