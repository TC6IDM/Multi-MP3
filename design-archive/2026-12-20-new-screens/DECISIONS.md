# New screens, round 2 (2026-12-20)

The backlog's decisions (#32-#215, decided 2026-12-19) fixed what eight new pieces of the web UI do, but not
where they go or how they look. This round draws two options for each, on the A · Tidy look picked in round 1
(`../2026-12-18-web-ui/`), beside today. **Nothing is built until the owner picks.**

- Pick page: https://claude.ai/artifact/J155EXx9AWcJ9deJdjJz41 (private to the owner until shared). The
  standard pick page from claude-workflow 0.26.0 (`picks.mjs`); its questions are `data.js`.
- Pictures: `kit/<Q>-<today|a|b>-<view>.webp` (128), made by `scripts/shoot.mjs` from the round 1 snapshots of
  the demo library (`scripts/snap/`) with each option drawn in by `scripts/kit/mock.js` + `mock.css`. Each
  option's exact code is there, so a passed-over option can be put back.
- Checked: `picks.mjs check` (8 questions, 128 files, desktop and phone: ready), and every picture looked at.

| Q | Question | Issues | Options (Claude's pick in bold) |
|---|---|---|---|
| Q1 | The playlist page | #206 #207 #43 #39 #40 #41 | **A One list** · B Missing first, details beside |
| Q2 | Checking close YouTube matches | #42 | **A A list in the Library** · B One at a time |
| Q3 | History: opening a past run | #211 #36 | **A By playlist** · B By change |
| Q4 | Adding a playlist link | #33 #198 | **A Under the field** · B In a dialog |
| Q5 | The first run | #32 | A Quiet guide · **B Three steps** |
| Q6 | The run bar | #31 #34 #37 #210 | A Everything on the bar · **B Settings in one line** |
| Q7 | Running one playlist, the speed on Library | #35 #212 | **A Visible buttons** · B One button and a menu |
| Q8 | How a run ended, a lost connection | #195 #155 #208 #152 | **A A result banner** · B What changed |

Touches a settled call, so it needs the owner's OK if picked: Q3 B (changes #211's "playlists with counts") and
Q7 B (moves Reset and Retry failed into a menu, against A · Tidy's rows).

Not drawn, because the decision already fixes the look and it reuses existing pieces: the Reset dialogs' wording
(#44), System's _removed and levelling blocks (#131, #141), wording and focus fixes (#194, #196, #197, #199,
#200, #209), the ignored song's grey row (#40, shown inside Q1).

## The owner's picks (2026-12-20)

Pasted in the chat as `Q1 A, Q2 A, Q3 A, Q4 A, Q5 B, Q6 B, Q7 A, Q8 A`, with no notes: every recommendation
taken. Neither option that touched a settled call (Q3 B, Q7 B) was picked, so #211 and A · Tidy's rows stand.
Each issue got a "Decided:" comment with its question's record.

"Mine" is what Claude recommended.

| Question | Picked | Passed over | Note |
|---|---|---|---|
| Q1 The playlist page (#206, #207, #43, #39, #40, #41) | **A One list** (mine) | B Missing first, details beside; today's |  |
| Q2 Checking close YouTube matches (#42) | **A A list in the Library** (mine) | B One at a time; today's |  |
| Q3 History: opening a past run (#211, #36) | **A By playlist** (mine) | B By change; today's |  |
| Q4 Adding a playlist link (#33, #198) | **A Under the field** (mine) | B In a dialog; today's |  |
| Q5 The first run, with no playlists yet (#32) | **B Three steps** (mine) | A Quiet guide; today's |  |
| Q6 The run bar: format, Preview, an old yt-dlp (#31, #34, #37, #210) | **B Settings in one line** (mine) | A Everything on the bar; today's |  |
| Q7 Running one playlist, and the speed on Library (#35, #212) | **A Visible buttons** (mine) | B One button and a menu; today's |  |
| Q8 How a run ended, and a lost connection (#195, #155, #208, #152) | **A A result banner** (mine) | B What changed; today's |  |

The passed-over options stay buildable: each is a `MOCKS['<mock>-<a|b>']` entry in `scripts/kit/mock.js`, with
its CSS in `scripts/kit/mock.css`, and its pictures in `kit/`.

## Building them

Port the picked pieces into `static/style.css` and `templates/index.html` / `templates/playlist.html` as tokens-only
rules, after the A · Tidy build (#257), which they sit on. The mock's code is a drawing: data never goes through
`innerHTML` in the product, and Live's per-event work stays O(1) (CLAUDE.md, UI rules). Build log:

| # | Section | Commit | Notes |
|---|---|---|---|
| 1 | Q5, the first run | #32 | As drawn, with Apple Music and the real songs folder. The text editor stays under the steps: it is how you paste many links. The Library card only comes to who began with an empty list |
| 2 | Q7, Run on link rows | #35 | As drawn. It also works on a playlist that is switched off |
| 3 | Q7, the speed in the Library | #212 | As drawn. One setting with the run bar; the buttons' tooltips and the message after a press name the speed |
| 4 | Q4, the field and its reason | #198 | As drawn: no label field, you name it in the list. It takes one link per line, with a label after it as in links.txt, and says "Did you mean youtube.com?" |
| 5 | Q6, the settings in one line | #210 | As drawn, without what #31 (format), #37 (old yt-dlp) and #34 (Preview) add. The services you switch off are remembered: "Without SoundCloud" |
| 6 | Q6, an old yt-dlp | #37 | As drawn, from 30 days. "Update it" updates right there and says what came of it. System says the age too |
| 7 | Q8, a lost server | #152 | As drawn, inside the top bar, so it stays in sight on every tab. A login that ended gets "Reload" |
| 8 | Q8, how the run ended | #195 | As drawn. Every other ending has its own words: all done, stopped, a playlist that failed. "Stop run" is only there while there is something to stop |
| 9 | Q8, the last run after a refresh | #155 | The same panel, "Last run, finished 10 minutes ago", for the 15 minutes the server keeps the log. The top bar stays Idle and nothing is read out again |
| 10 | Q8, the word in the top bar | #208 | A minute after the end it says Idle again. When the panel is gone too (the log is let go, or the server restarted), "Last run, Dec 25, 11:51 AM: all done." stands under the Live heading |
| 11 | Q4, Check before adding | #33 | As drawn. A link with nothing behind it says so and offers "Add anyway"; in a list it stays in the field. The name found becomes the label. SoundCloud isn't asked during a run, and of a long list the first 8 are |
| 12 | Q6, the format | #31 | As drawn. MP3 brings a line more, Quality: Small, Standard or Best. The size of what a run would fetch comes with the Preview (#34) |
| 13 | Q6, the Preview | #34 | As drawn. A line opens to name the first 10 songs and what would go to _removed. Playlists that can't be read or are gone get a line too, and it fills in while the playlists are read |
| 14 | Q1, names and places | #206 | As drawn. The number is the one in the file's name, the song's place in the playlist, so a missing song leaves a gap |
| 15 | Q1, what is missing | #207 | As drawn. "9 failed" and "4 gone at the source" are links to the Missing filter. The third button is the Library's: Resume, Check for new or Check again |
| 16 | Q1, a song's tags | #43 | As drawn, read from the file when the row is opened. Track says "3", not "3 of 95": the file holds no total for a playlist (an album from Spotify does). On a phone the size moves into the details |
| 17 | Q1, songs from YouTube | #39 | As drawn, and "It may be the wrong song" when the AcoustID check doubted it. No mark in an Apple Music playlist, where every song comes from YouTube. A song from its own service gets no From line: a copy from another playlist may have come from elsewhere |
| 18 | Q1, ignore a song | #40 | As drawn. An ignored song stays in All, greyed, with Stop ignoring; it is in no count, no retry and no reset. Try again marks that song and runs the playlist, which also tries the other failed ones, as every run does |
| 19 | Q1, another source for a song | #41 | As drawn, in a missing song's row and behind "Use another source" in a downloaded song's details. The placeholder is shorter ("YouTube or SoundCloud link") and on a phone Download goes under the field: the drawn text was cut off there. The song's details then say "the link you gave" instead of a match percentage, and it has no From YouTube mark |
| 20 | Q2, checking close matches | #42 | As drawn. A song is listed when its best video scores 0.5 to 0.7 (0.7 is taken without asking). "None of these" keeps those videos away from that song for good; the song stays missing. "Use this" is the same download as "Use another source". With the button there, the Library's tools go under its totals |
| 21 | Q3, what a run changed | #36 | As drawn. "and 11 more" opens the rest (up to 100 names of a kind are kept). Playlists where nothing changed share one line at the end, so a run over the whole library stays short. A run from before this says that it wasn't kept |
| 22 | Q3, a row in History opens | #211 | As drawn. Retry failed is there when the playlist has something to retry today, not when it had then. A run from before #36 shows its playlists as they are now. Dates are short ("Dec 18, 4:14 PM", with the year when it is another one), and "cancelling" reads Stopping… |
| 23 | Help that was only in tooltips | #197 | Decided A, visible captions. The speed caption in Links came with #257; the Library now has one too, which also says what Resume, Check for new and Retry failed do. Links badges count the failed and unavailable songs, a rate-limited lane says what the service answered, and "removed", "Not tracked yet" and "Gone at" explain themselves. |
