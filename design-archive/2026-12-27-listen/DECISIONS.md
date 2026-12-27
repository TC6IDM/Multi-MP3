# Listening on the phone (2026-12-27, #315)

Playing the whole library from the phone over the home Wi-Fi. What is missing today and what an iPhone allows
are in a comment on #315. This round asked the two things the build needs.

- Pick page: https://claude.ai/artifact/9Z23woUtReszsmS7xdLabb (private to the owner until shared). Its questions are `data.js`.
- Pictures: `kit/<Q>-<today|a|b>-<view>.webp` (21), made by `scripts/shoot.py`: the real app on the demo library,
  with each option drawn in by `scripts/mock.js` + `mock.css`. A passed-over option can be built from there.
- Checked: `picks.mjs check` (2 questions, 21 files, desktop and phone: ready), and every picture looked at.

| Q | Question | Options (Claude's pick in bold) |
|---|---|---|
| Q1 | Where you listen | **A A page for listening** · B In the Library |
| Q2 | The open player | **A The whole screen** · B A panel over the page |

## What the audit found (390 px wide, the demo library)

- The first playlist in the Library starts at 670 of the first 1,000 pixels: under the speed, Reset all and the filters.
- The playlist page's player shows no song name, and no line to jump along.
- Leaving the playlist's page stops the music; the search finds playlists only.

**All directions fix it the same way:** music that goes on while you look around, a search that finds songs, the
song's name and a line to jump along, and what comes next. **Kept by all:** the tokens, one accent, 44 px buttons,
no colour taken from a cover, and nothing that moves by itself but the line.

## The owner's picks (2026-12-27)

Pasted in the chat as `Q1 A, Q2 A`, with no notes: both recommendations taken.

| Question | Picked | Passed over | Note |
|---|---|---|---|
| Q1 Where you listen (#315) | **A A page for listening** (mine) | B In the Library; today's |  |
| Q2 The open player (#315) | **A The whole screen** (mine) | B A panel over the page; today's |  |

"Mine" is what Claude recommended. The build is in steps, each an issue under #315.

Not drawn: the lock screen (the iPhone draws that itself), and a sixth tab, because five and a number already fill
390 px.
