# Footers with a point of view, and a bar that stays

Most pages want a plain footer: the name, the links people look for there, the legal line. These four are for a page
whose voice has earned one. Token names are stand-ins for the repo's own.

| The page is | Footer |
|---|---|
| An argument, a manifesto, a studio showing its work | **Closing line** |
| Warm, personal, a piece of writing | **Letter** |
| A publication that already asked you to subscribe | **Newsletter** |
| Loud: sport, music, an event | **Running line** |
| Docs, a hub, a shop | none of these: columns of links |

## Closing line

One sentence in display type, then the small print under a hairline. It finishes the page's argument; on a docs page it is
fluff.

```css
.close { padding: 6rem var(--gutter) 3rem; display: grid; gap: 2rem; }
.close__line { font: 500 clamp(1.75rem, 5vw, 3.25rem)/1.05 var(--display); letter-spacing: -0.02em; max-width: 28ch; margin: 0; text-wrap: balance; }
.close__meta { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 0.5rem 2rem; padding-top: 1rem; border-top: 1px solid var(--rule); }
```

## Letter

"Yours, the team", in the display face, and one postscript that says something useful, such as where to write back. Under
60ch wide. On a product page full of numbers it is twee.

## Newsletter

The form leads; everything else sits small beneath it. Only when the page has already offered it: a footer that asks first
is an ambush. The label says what comes and how often ("Letters from the studio, monthly").

```html
<form action="/subscribe" method="post">
  <label for="foot-email">Letters from the studio, monthly</label>
  <div class="row"><input id="foot-email" name="email" type="email" autocomplete="email" required><button>Subscribe</button></div>
</form>
```
```css
.row { display: flex; flex-wrap: wrap; gap: 0.5rem; }
.row input { flex: 1 1 16rem; min-width: 0; }
.row input, .row button { box-sizing: border-box; min-height: 44px; padding-block: 0; border: 1px solid var(--rule); }
```

The field and its button share a height, a padding and a border width, or one of them floats.

## Running line

```html
<div class="run"><div class="run__track" aria-hidden="true"><p>Doors at eight. Loud until two.</p><p>Doors at eight. Loud until two.</p></div></div>
<p class="visually-hidden">Doors at eight. Loud until two.</p>
```
```css
.run { overflow: hidden; border-top: 2px solid var(--ink); }
.run__track { display: flex; width: max-content; animation: run 32s linear infinite; }
.run__track p { flex: none; min-width: 100vw; margin: 0; padding: 1rem 2rem 1rem 0; white-space: nowrap; font: 700 clamp(1rem, 2.5vw, 1.5rem) var(--display); }
@keyframes run { to { transform: translateX(-50%); } }
@media (prefers-reduced-motion: reduce) { .run__track { animation: none; } }
```

- **`width: max-content` is what makes it seamless:** `-50%` must be half the text, not half the window. The two copies are
  identical, and the space between them is **inside** each one (padding, never `gap`), or the loop jumps.
- Movement that lasts over five seconds needs a way to stop it (WCAG 2.2.2): a pause button. Once per website.

## A bar that stays at the bottom

One action and one line of reassurance, for a long page whose button has scrolled away.

```css
.stay { position: fixed; inset: auto 0 0; z-index: 40; display: flex; justify-content: space-between; align-items: center; gap: 1rem;
  padding: 0.75rem var(--gutter) calc(0.75rem + env(safe-area-inset-bottom)); background: var(--paper); border-top: 1px solid var(--rule); }
body:has(.stay) { padding-bottom: calc(4.5rem + env(safe-area-inset-bottom)); }
html:has(.stay) { scroll-padding-bottom: 5rem; }
```

Hide it while the page's own button is on screen. It must never cover the last line or a focused field, and never sit on
top of an app's tab bar.
