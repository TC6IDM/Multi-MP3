# Updating by itself, combining, and doubles (2027-01-02, #390, #387, #394)

One pick page for three screens, after the iPhone page was picked (`../2027-01-01-iphone-page/`).

- Pick page: https://claude.ai/artifact/RaE96P1iYyVoce4CVaSWrk (private to the owner until shared). Its questions are `data.js`.
- Pictures: `kit/<question>-<a|b>-<view>.webp`, made by `scripts/shoot.py`: the real app on the demo library, each
  option drawn in by `scripts/mock.js` + `mock.css`, the iPhone page by the last round's. Songs and phone are made up.
  There is no "today": none of the three exists yet.

**Kept by every option**

- #390: off until switched on, per phone; waits for a download or CopyTrans; deletes nothing without a yes.
- #387: one folder, one numbering, one .m3u8; a song in two of them once, at its first place; taking apart gives each
  playlist its folder back without downloading again.
- #394: in doubt both songs stay; the copy that stays takes the others' places in every playlist; the plays that are
  lost are said before the yes.

## The owner's picks (2027-01-02): A everywhere, as Claude recommended

| Question | Picked | Passed over |
|---|---|---|
| P1 Where the switch is (#390) | **A On the iPhone page** | B On System |
| P2 How it tells you (#390) | **A A message by the clock** | B Only on the iPhone page |
| C1 How you combine them (#387) | **A In a window** | B In the list itself |
| C2 How it looks on Links (#387) | **A One line that opens** | B A heading over its playlists |
| C3 Where a song is from (#387) | **A A heading for each playlist** | B A logo on each song |
| D1 How you clean them up (#394) | **A A list to go through** | B One question |

P1: the iPhone page is built with #395. Until then the switch is on System (`#auto-iphone`), and moves from there.
