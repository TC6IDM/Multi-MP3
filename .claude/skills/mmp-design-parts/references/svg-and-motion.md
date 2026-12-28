# Drawings, diagrams, and what movement costs

Library sizes are Hallmark v1's figures: check the current ones before arguing from them.

## An SVG, from drawing to page

1. Draw with paths kept as paths and strokes as strokes; name the layers.
2. Run it through SVGOMG (or `svgo`): usually 30-60% smaller. Keep the `viewBox`, and make it fit the drawing.
3. Weigh it. **4-15 KB is normal. Over 30 KB is suspicious:** a picture hidden inside, or thousands of points.
4. Inline it when it moves or takes the page's colours; a file in an `<img>` otherwise, so it is cached.
5. `role="img"` and a label when it says something; `aria-hidden="true"` when it doesn't.

| To move | Use |
|---|---|
| position, turn, fade | `transform` and `opacity` in CSS |
| a line that draws itself | `stroke-dasharray` and `stroke-dashoffset` (`pathLength="1"` makes the sums easy) |
| a colour, length or angle | `@property` and an animated custom property |
| one shape into another | CSS `d`, only with **the same points in the same order**, and check Safari; otherwise `clip-path` or a library |
| many parts in sequence | a library, below |

## Which library, if any

| Need | Reach for | About |
|---|---|---|
| one thing appears | CSS | 0 |
| something tied to scrolling | CSS `animation-timeline`, else GSAP ScrollTrigger | 0 / 100 KB |
| one layout becomes another | View Transitions | 0 |
| a list reorders | AutoAnimate | 2 KB |
| several parts enter together | Motion | 6 KB |
| a long scrubbed story, or shapes with unequal points | GSAP | 50 KB and up |
| a jointed character | Lottie, made for you, with pause and a still for reduced motion | the player and the file |

A library for one fade is waste. So is Lottie for a spinner, a tick or a turning logo.

## 3D

Only when turning or touching the thing **is** the point. Budget: under 100 draw calls, 2 MB in all, 6 seconds to load, 60
frames a second on an ordinary phone. glTF with Draco, KTX2 textures, geometry loaded late. **A poster image first and
always:** some devices have no WebGL, and the page must work there. One effect, barely visible. No stock noise shader.

## A flow diagram (up to five boxes, left to right)

```html
<svg class="flow" viewBox="0 0 720 200" role="img" aria-label="Input is parsed and filtered, then becomes output">
  <defs><marker id="tip" markerWidth="10" markerHeight="10" refX="8" refY="3" orient="auto"><path d="M0,0 L8,3 L0,6 Z" fill="context-stroke"/></marker></defs>
  <rect x="20" y="55" width="160" height="90"/><text x="100" y="105">Input</text>
  <path class="live" d="M180 100 Q220 80 260 100" marker-end="url(#tip)"/>
  <rect x="260" y="55" width="200" height="90"/><text x="360" y="100">Parse and filter</text><text class="sub" x="360" y="122">a small query language</text>
  <path d="M460 100 Q500 120 540 100" marker-end="url(#tip)"/>
  <rect x="540" y="55" width="160" height="90"/><text x="620" y="105">Output</text>
</svg>
```
```css
.flow { display: block; width: 100%; max-width: 48rem; height: auto; }
.flow rect, .flow > path { fill: none; stroke: var(--ink); stroke-width: 1.5; }
.flow text { font: 500 18px var(--display); fill: var(--ink); text-anchor: middle; }
.flow .sub { font: 14px var(--mono); fill: var(--muted); }
.flow .live { stroke: var(--accent); stroke-dasharray: 6 6; animation: flow 2.4s linear infinite; }
@keyframes flow { to { stroke-dashoffset: -24; } }      /* a whole number of dash and gap, or it jumps */
@media (prefers-reduced-motion: reduce) { .flow .live { animation: none; } }
```

- Text in an SVG shrinks with it: 18 units in a 720-wide drawing is about 9px on a 360px phone. Stack the boxes there with a
  second drawing, or let it scroll sideways.
- `context-stroke` colours the arrowhead like its line; where it isn't supported, give the marker its own fill.
- **Tiers** (browser, API, database) are the same drawing with the middle box tinted, the protocol written over each line,
  and one line's animation reversed for the way back.
- More than five boxes, or lines that branch: a real diagram tool, exported to SVG.
