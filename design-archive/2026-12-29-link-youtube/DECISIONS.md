# Linking a YouTube account (2026-12-29, #367)

The owner asked for an easy way to link a YouTube account: sign in, and the app takes the cookies by itself.

- Pick page: https://claude.ai/artifact/E3SW1FWfU8vgkfPxn7biU8 (private to the owner until shared). Its questions are `data.js`.
- Pictures: `kit/<Q>-<today|a|b>-<view>.webp`, made by `scripts/shoot.py`: the real System and Live tabs on the
  demo library, each option drawn in by `scripts/mock.js` + `mock.css`. A passed-over option can be built from there.

## What was wrong

- A song said that YouTube refuses the connection, and nothing on the page said what to do about it.
- An account could only be used through a file and a line in `.env`.

**Kept by both options:** the tokens, one accent, the advice to use a spare account before anything opens, a cookies.txt
as the other way, Unlink with one button, and only from the same computer.

## The owner's picks (2026-12-29)

"Mine" is what Claude recommended.

| Question | Picked | Passed over | Note |
|---|---|---|---|
| Q1 Where you link it (#367) | **A On the page** (mine) | B In a pop-up; today's |  |
| Q2 When YouTube refuses during a download (#367) | **A At the top of Live, at once** (mine) | B When the run is over; today's |  |
| Q3 When the account is used (#367) | **A Only when YouTube refuses** (mine) | B For every song; today's |  |

## The build (#367)

As drawn, with these differences:

- On a Mac, step 2 says to press ⌘Q: closing a window there doesn't quit the browser.
- Live's notice has a second text, for an account YouTube no longer accepts, with "Link again".
- "Use a cookies.txt" is also there when the sign-in stopped working.
