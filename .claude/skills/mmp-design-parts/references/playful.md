# Loud and playful, without looking stock

For games, events, toys, anything meant to be fun. A quiet product takes at most one of these.

## A burst when something succeeds

Once per success, from the thing that was pressed. Never on a loop, never for something ordinary.

```css
.burst { position: absolute; width: 24px; height: 24px; margin: -12px 0 0 -12px; pointer-events: none;
  background: linear-gradient(90deg, transparent 47%, var(--accent) 47% 53%, transparent 53%),
              linear-gradient(transparent 47%, var(--accent) 47% 53%, transparent 53%);
  animation: burst 420ms ease-out forwards; }
@keyframes burst { from { transform: scale(0); } 60% { transform: scale(1.2) rotate(35deg); opacity: 0.9; } to { transform: scale(1.4) rotate(45deg); opacity: 0; } }
@media (prefers-reduced-motion: reduce) { .burst { display: none; } }
```

Remove it on `animationend`. The words or the state must say it worked too.

## A number that counts up

Only a true number the person earned (a score, a streak). About 1.2 seconds, quick then settling. Fixed-width figures, or it
shakes. A screen reader hears the final number once; with reduced motion it is simply there.

## A highlighter that follows the words

A bar placed under a phrase breaks when the phrase wraps. A background doesn't:

```css
.hl { background: linear-gradient(var(--hl) 0 0) 0 82% / 100% 0.32em no-repeat;
  -webkit-box-decoration-break: clone; box-decoration-break: clone; }
```

## Coloured bands whose edges line up

The band has the colour, its content has the width. Put side padding on the band and its text no longer lines up with the
plain sections around it.

```css
.section, .band > * { box-sizing: border-box; max-width: var(--page); margin-inline: auto; padding-inline: var(--gutter); }
.band { padding-block: var(--section); }
```

The headline, a plain heading and a heading in a band must sit on one vertical line. Look.

## Hard shadows and narrow cards

- A `4px 4px 0` shadow is cut off at the edge of anything that clips. Leave 8px beside it.
- A picture beside text needs 250px for the text. In three columns, stack them.
- A form field and its button share a height, a padding and a border width.
- One loud colour to a tile. Two loud colours in one tile look like a mistake.
- A heading sits close over what it names (about 1.25rem) and on the same side.

## A strip of levels

Thin bars like an audio meter, 32-48px high. **Drive it with real levels** (the peaks of the actual track); random bars are
decoration pretending to be data, so leave it out without them.

```css
.levels { display: flex; align-items: end; gap: 2px; height: 28px; }
.levels > span { flex: 1; min-width: 1px; height: calc(var(--level) * 100%); background: var(--accent); }   /* --level: 0 to 1 */
```

60-80 bars on a wide screen, about half on a phone. `aria-hidden`, with the real value in words beside it if it matters.

## So two pages don't look like one template

Change a few of these per project, not only the colours:

- **The top:** split, art left, art above the words, a full field of colour with the product over it. Centred only if one
  thing deliberately breaks the middle.
- **Emphasis:** size, a drawn line, a whole line in colour. One highlighted word in the headline is everywhere now.
- **Features:** zigzag, one big and two small, a dense index, a table, a numbered story. Three equal cards is the reflex.
- **Density:** several airy sections, then one that is deliberately full.
- **Cards:** flat with a hairline, chunky with a hard edge, tinted with no border, or none. One kind per project.
- **Colour:** tiny points of it, or whole sections of it.
- **The end:** not always quotes, three prices, big footer. One honest price; a real screenshot; nothing.
- **One thing out of line** and **one rule broken on purpose**, so it reads as a person's choice.
