# Nav bars for a page that sells or explains

For a marketing or docs page. An app's own navigation follows its platform and its design system. Pick by what the page
has to offer, not by looks:

| The page has | Use |
|---|---|
| Four to six real destinations and one main action | **Three parts** |
| Six or more products, or a big resources section | **Mega menu** |
| A picture or colour behind the top of the page, few links | **Pill** |
| The same, and a long page | **Bar that becomes a pill** |
| Real, dated news (a launch, a sale) | **Banner that retracts** |
| Search as the main way in (docs, a library, a catalogue) | **Search pill** |
| Two links | the name and two links. None of these. |

The code uses the repo's own tokens; the names here (`--paper`, `--ink`, `--rule`, `--accent`, `--page`, `--gutter`,
`--ease-out`) are stand-ins. `--ease-out` is `cubic-bezier(0.16, 1, 0.3, 1)`. Every one needs a skip link before it,
visible focus, 44px targets on a phone, and `prefers-reduced-motion` turning its movement off.

## Three parts

Name on the left, links in the true centre, sign in and one filled button on the right.

```css
.nav { position: fixed; inset: 0 0 auto; z-index: 50; border-bottom: 1px solid transparent;
  transition: background-color 240ms, border-color 240ms; }
.nav.is-scrolled { background: color-mix(in oklch, var(--paper) 72%, transparent);
  backdrop-filter: blur(18px) saturate(160%); border-bottom-color: var(--rule); }
.nav__inner { max-width: var(--page); margin-inline: auto; padding-inline: var(--gutter); height: 64px;
  display: grid; grid-template-columns: 1fr auto 1fr; align-items: center; }
.nav__links { display: flex; gap: 0.35rem; }
.nav__end   { justify-self: end; display: flex; gap: 0.5rem; }
```

- `1fr auto 1fr` is what keeps the links centred whatever the sides weigh.
- Clear over the hero, frosted past about 24px of scrolling.
- Links touching the name or the button: drop to three. Under about 900px they go into a menu.
- A small dropdown opens on hover **and** on focus **and** on a press, with `aria-expanded` following.

## Mega menu

The bar is ordinary; the panel is the design: columns under short headings, each item a name **and a line saying what it
is**, perhaps one featured card. A grid of bare links is just a big dropdown.

```css
.mega { position: absolute; inset: 100% 0 auto; max-height: 60vh; overflow: auto; background: var(--paper);
  border-bottom: 1px solid var(--rule); opacity: 0; visibility: hidden; transform: translateY(-10px);
  transition: opacity 240ms, transform 280ms var(--ease-out), visibility 240ms; }
.mega.is-open { opacity: 1; visibility: visible; transform: none; }
.mega__inner { max-width: var(--page); margin-inline: auto; padding: 2rem var(--gutter);
  display: grid; grid-template-columns: repeat(3, 1fr) 1.1fr; gap: 2rem; }
```
```js
// Hover opens; leaving waits 140ms, so the pointer can cross the gap into the panel.
let closing;
const set = open => { clearTimeout(closing); panel.classList.toggle('is-open', open); trigger.setAttribute('aria-expanded', open); };
const isOpen = () => panel.classList.contains('is-open');
for (const el of [trigger, panel]) {
  el.addEventListener('pointerenter', e => { if (e.pointerType === 'mouse') set(true); });
  el.addEventListener('pointerleave', e => { if (e.pointerType === 'mouse') closing = setTimeout(set, 140, false); });
}
trigger.addEventListener('click', e => set(e.pointerType === 'mouse' ? true : !isOpen()));   // a mouse has already opened it
document.addEventListener('keydown', e => { if (e.key === 'Escape' && isOpen()) { set(false); trigger.focus(); } });
```

At most four columns and 60vh. One panel open at a time. On a phone each column is a fold in the menu.

## Pill

Rounded, as wide as what is in it, and visibly apart from the edges. Past about 720px, or 95% of the window, it is a full
bar with round ends: drop a link.

```css
.pill { position: fixed; top: 1rem; left: 50%; transform: translateX(-50%); z-index: 50; display: inline-flex;
  align-items: center; gap: 1rem; padding: 0.5rem 0.875rem; border: 1px solid var(--rule); border-radius: 999px;
  background: color-mix(in oklch, var(--paper) 78%, transparent); backdrop-filter: blur(14px) saturate(120%); }
```

On a phone: the name and the button stay, the links go into a menu.

## Bar that becomes a pill

One header, one class, one curve. The outer element owns the bar's look and the inner one owns the pill's; as the class
flips, one fades out while the other fades in.

```html
<header class="morph"><div class="morph__inner"><a>Name</a><nav>…</nav><a class="button">Start</a></div></header>
```
```css
.morph, .morph__inner { box-sizing: border-box; transition: 520ms var(--ease-out);
  transition-property: padding, background-color, border-color, backdrop-filter, max-width, min-height, border-radius, box-shadow, transform; }
.morph { position: sticky; top: 0; z-index: 50; padding-block: 0; border-bottom: 1px solid var(--rule);
  background: color-mix(in oklch, var(--paper) 62%, transparent); backdrop-filter: saturate(1.4) blur(14px); }
.morph__inner { display: flex; align-items: center; justify-content: space-between; margin-inline: auto; max-width: var(--page);
  min-height: 60px; padding: 0 var(--gutter); border-radius: 0; background: transparent; backdrop-filter: blur(0);
  box-shadow: 0 0 0 0 transparent; transform: translateY(0); }
.morph.is-floating { padding-block: 4px; background: transparent; border-color: transparent; backdrop-filter: saturate(1) blur(0); }
.morph.is-floating .morph__inner { max-width: min(58rem, 100% - 2rem); min-height: 52px; border-radius: 999px;
  background: color-mix(in oklch, var(--paper) 82%, transparent); backdrop-filter: blur(18px);
  box-shadow: 0 12px 32px -16px oklch(0% 0 0 / 0.35); transform: translateY(12px); }
@media (prefers-reduced-motion: reduce) { .morph, .morph__inner { transition: none; } }
```
```js
const bar = document.querySelector('.morph');
let floating = false, waiting = false;
addEventListener('scroll', () => {
  if (waiting) return;
  waiting = true;
  requestAnimationFrame(() => {
    waiting = false;
    const next = scrollY > 80;
    if (next !== floating) bar.classList.toggle('is-floating', floating = next);
  });
}, { passive: true });
```

Four laws, and each one broken looks like a bug:
1. **The whole height never changes** (60 = 52 + 4 + 4). If it does, everything under it jumps mid-scroll.
2. **The drop from the edge is `transform`**, never padding, margin or `top`: those move the page.
3. **Everything the bar wears is taken off as well as put on**: a blur left behind drags an invisible strip along. Write
   `blur(0)`, not `none`: `none` snaps.
4. **One duration and one curve** for all of it. Eight timings read as eight animations.

The threshold is 60px or more, or it twitches. Never two headers swapped by opacity: focus order breaks and they drift apart.

## Banner that retracts

A coloured strip above one bar. Scrolling down slides it away and the bar docks; scrolling up brings it back; the cross
removes it for good. One line, one link, one cross. A second row of links up there reads as two navs.

```css
:root { --banner: 42px; --bar: 64px; }
.top { position: fixed; inset: 0 0 auto; z-index: 50; transition: transform 320ms var(--ease-out); }
.top.is-compact { transform: translateY(calc(var(--banner) * -1)); }
.top__banner { height: var(--banner); overflow: hidden; }
.top__bar { height: var(--bar); }
main { padding-top: calc(var(--banner) + var(--bar)); }
```
```js
let from = scrollY;                                   // where this direction began
addEventListener('scroll', () => {
  const y = scrollY;
  if (y < 48) { top.classList.remove('is-compact'); from = y; return; }
  const compact = top.classList.contains('is-compact');
  if (compact ? y > from : y < from) from = y;        // still going the same way
  else if (Math.abs(y - from) > 48) { top.classList.toggle('is-compact', y > from); from = y; }
}, { passive: true });
dismiss.addEventListener('click', () => { document.documentElement.style.setProperty('--banner', '0px'); });
```

Move the whole header, never the banner's height. Dismissing sets its height to zero once, so nothing leaves a gap;
remember the choice. The banner slid off screen must not hold focus: give it `inert` while compact.

## Search pill

Looks like a search field (icon, words, the shortcut) and opens a palette. Newcomers see it, regulars use the keys.

```html
<button class="search" type="button"><svg aria-hidden="true">…</svg> Search docs <kbd>Ctrl K</kbd></button>
<dialog class="palette" aria-label="Search">
  <input type="search" placeholder="Search docs" autofocus role="combobox" aria-expanded="true" aria-controls="hits">
  <ul id="hits" role="listbox">…</ul>
</dialog>
```
```js
addEventListener('keydown', e => {
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); palette.open ? palette.close() : palette.showModal(); }
});
search.addEventListener('click', () => palette.showModal());
palette.addEventListener('click', e => { if (e.target === palette) palette.close(); });   // the backdrop
```

- `<dialog>` with `showModal()` gives the focus trap, Escape and the way back to the button for nothing.
- Arrows move the active result (`aria-activedescendant`), Enter opens it. Show the shortcut the person's system uses.
- Ship the pill and you ship the keyboard. On a phone: an icon, and the palette fills the screen.

## Rarely needed

`hidden="until-found"` keeps folded links findable with the browser's own search, where it is supported.
