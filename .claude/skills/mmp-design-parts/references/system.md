# A design.md for a project that has none

One file at the project's root that every later page reads first. Write it once the look is settled, not before the first
try. The colours, type and spacing sections are the usual ones (tokens by name, with their values); what is easily forgotten
is **what may differ and what may not**, so the fifth page still belongs to the first.

```markdown
# Design: <project>

Every page reads this first. Extend or amend it when the system must grow; never invent a look for one page.

## Page families
- Marketing pages: <the shape they share, and the one or two parts that vary>
- App pages:       <the same>
- Reading pages:   <the same>

## Colour        <paper, paper-2, ink, ink-2, muted, rule, accent, focus: names and values, light and dark>
## Type          <headline, body, mono: face, weights, tracking, the scale's largest step>
## Spacing       <the named scale; pages use names, never raw values>
## Motion        <the easings by name, how things appear, what happens with reduced motion>
## Small moments <success quiet or celebrated, hover delay, focus>
## Buttons       <main and second: fill, shape, how they are worded>

## Every page shares
The wordmark. The accent and where it goes. Both faces. The buttons' shape and wording. How a section's heading is set.

## Pages may differ in
The page's shape, within its family. The hero, within its family. Illustration and film: marketing pages only; app pages
let the work carry the page; reading pages are type alone.
```

## Checking pages against it

| Found | Grade |
|---|---|
| Colours, fonts or an accent the file doesn't have | critical: the system has drifted, even if the page looks fine alone |
| A page's shape from outside its family | major |
| The file says one thing and every page does another | the file is wrong: fix it, don't "fix" the pages |

## How parts fold on a phone

Two breakpoints do most of it: about 60rem (two columns become one, same order of importance) and 40rem (display type one
step smaller, side labels move inline). Below them:

| Part | Under 60rem | Under 40rem |
|---|---|---|
| Split hero | text first, the other half under it, the divider becomes a hairline | proof becomes a compact two-column grid |
| Number-led hero | text under the number, second numbers two by two | the number steps down |
| Photo hero | caption leaves its corner and sits under the picture | never over the picture |
| Clipped video | no clip, full width | 16:9, the poster instead of autoplay |
| Uneven grid of tiles | two columns, big tiles span both | one column, in order of importance |
| Sticky side panel with scrolling text | unsticks: text and picture in pairs | pictures inline, 16:9 |
| Spec table | name and value only | name above value |
| Numbered steps | numbers move in line | connecting lines go |
| Marked-up screenshot | the notes become a numbered list under it | the same |
| Form in one row | field and button stacked, full width | label above |
| Logo row | three across | two across, logos about 24px high |
| Row of figures | two by two | one per line |
| Footer columns | two | one, headings kept |
