# A failed song, retried from Live (2026-12-28, #356)

The owner asked for a down arrow on a song with an x on the Live tab: the matches that were found, pick one,
Retry, and only that song. This round asks the three things the build needs.

- Pick page: https://claude.ai/artifact/EQ8iSzcLW6iDN8eR3tSx9g (private to the owner until shared). Its questions are `data.js`.
- Pictures: `kit/<Q>-<today|a|b>-<view>.webp`, made by `scripts/shoot.py`: the real Live tab with the demo's
  made-up run, each option drawn in by `scripts/mock.js` + `mock.css`. A passed-over option can be built from there.

| Q | Question | Options (Claude's pick in bold) |
|---|---|---|
| Q1 | Where the matches open | **A Under the song** · B In a window, one failed song after another |
| Q1 extra | How many matches | 3 · **5** · 10 |
| Q2 | Finding the failed songs | **A Failed songs first** · B A button that shows only those |
| Q3 | Retry while the run is still going | **A It gets in line** · B Only after the run |

## What the audit found (the demo's run)

- A failed song in Live has its reason and no control at all. The controls are on two other pages: "Try again" (#293)
  and "Check matches" (#42) in the Library, "Use another source" (#41) on the playlist's page.
- The list shows about 11 of a playlist's songs at a time, so an x at 27, 63 or 88 of 95 is off the screen.
- A record keeps three matches at most, and none when the best is under 50%. Five needs `SHOWN` raised, and a song with
  none on record needs a search when it is opened.
- The app refuses to download a single song while a run is going (`_refuse_while_running`).

**All directions fix it the same way:** the arrow on the row, the best match already picked, what is different said on
each match, Listen, Search again, Paste a link, and Retry for that one song. **Kept by all:** the tokens, one accent,
44 px targets on touch, the reason in words, and nothing downloaded without a press.

## The owner's picks (2026-12-28)

"Mine" is what Claude recommended.

| Question | Picked | Passed over | Note |
|---|---|---|---|
| Q1 Where the matches open (#356) | **A Under the song** (mine) | B In a window; today's | How many matches: 5. |
| Q2 Finding the failed songs (#356) | **A Failed songs first** (mine) | B A button that shows only those; today's |  |
| Q3 Retry while the run is still going (#356) | **A It gets in line** (mine) | B Only after the run; today's |  |

## The build (#356)

Built as drawn: the arrow, the panel under the song, the five matches with the best one picked, "The other N", the line
that says a song is in line. Built differently:

- The list with an open song is up to 80% of the window high, and scrolls to the panel. The mock-up let it grow to
  the length of the whole playlist.
- "Paste a link" opens its field in the panel. The mock-up only drew the field for a song nothing was found for.
- After Stop, a song that was in line says "The next run downloads …", which the mock-up didn't show.
