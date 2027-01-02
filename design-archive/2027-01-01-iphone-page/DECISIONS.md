# The iPhone page (2027-01-01, #395)

The owner asked for a page of its own for the iPhone: everything that is on it, playlists to tick on and off, and one
Sync button. Built only after #381, the first real send.

- Pick page: https://claude.ai/artifact/V8VQPUzuAVXtcMPkZWiQRJ (private to the owner until shared). Its questions are `data.js`.
- Pictures: `kit/<Q>-<a|b|c>-<view>.webp`, made by `scripts/shoot.py`: the real app on the demo library, each option
  drawn in by `scripts/mock.js` + `mock.css`. The phone and its songs are made up. There is no "today": nothing in
  the app shows the whole phone yet.

**Kept by every option:** a tab beside Library, the ticks remembered per phone, the bar at the bottom with what a Sync
would do, music that came another way only shown, and no song deleted without a yes that names it.

**Seen while drawing it:** at 390px six tabs don't fit beside the failed count, so the row scrolls sideways and Links is
out of sight on this tab.

## The owner's picks (2027-01-01)

"Mine" is what Claude recommended.

| Question | Picked | Passed over | Note |
|---|---|---|---|
| Q1 How you choose playlists | **A One list with ticks** (mine), with C's room bar | B Two sides; C Covers; A without the bar | "A but I want the storage bar from c" |
| Q2 Where you see every song | **A A Songs view** (mine) | B Inside each playlist | |
| Q3 What Sync does when you press it | **A It starts at once** (mine), and asks only when a playlist comes off | B A list first, every time | |

Q1 drawn again with the bar: `kit/Q1-d-<view>.webp`. That is the one to build. The bar is the room for music: what the
playlists take, what this Sync adds and what is free afterwards. The rest of the phone isn't in it, or the first two
would be too thin to see.
