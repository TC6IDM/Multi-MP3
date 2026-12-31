# Hero film, an oversized headline, logos

## Film cut off by the edge of the window

Words on the left, the product's film on the right, running past the window's edge: there is more here than fits. Only with
real footage of the real product.

```html
<section class="hero"><div>…</div>
  <figure class="hero__film">
    <video autoplay muted loop playsinline preload="metadata" poster="/hero.webp" aria-label="A tour of the dashboard">
      <source src="/hero.av1.mp4" type='video/mp4; codecs="av01.0.05M.08"'>
      <source src="/hero.webm" type="video/webm">
      <source src="/hero.mp4" type="video/mp4">
      <track kind="captions" src="/hero.vtt" srclang="en" label="English">
    </video>
  </figure>
</section>
```
```css
.hero { display: grid; grid-template-columns: minmax(20rem, 1fr) 1.4fr; gap: 4rem; align-items: center; overflow-x: clip; }
.hero__film { box-sizing: border-box; margin: 0; width: calc(100% + 12vw); aspect-ratio: 16 / 10; overflow: hidden; border: 1px solid var(--rule); border-radius: 12px; }
.hero__film video { width: 100%; height: 100%; object-fit: cover; }
@media (max-width: 60rem) { .hero { grid-template-columns: 1fr; } .hero__film { width: 100%; } }
```
```js
// Reduced motion, or a phone saving data: the poster, and nothing downloaded.
if (matchMedia('(prefers-reduced-motion: reduce)').matches || navigator.connection?.saveData) {
  video.removeAttribute('autoplay'); video.preload = 'none'; video.pause(); video.controls = true;
}
```

- No clip on a phone: there it looks broken. `overflow-x: clip` on the hero alone, never `hidden` on the page (it breaks
  anything sticky).
- Never `loading="lazy"` on what the page opens on. Preload the poster: it is what people see first.
- A loop over five seconds needs a pause button (WCAG 2.2.2).

**Encoding.** The browser takes the first source it can play, so smallest first. AV1 is often 30-50% smaller than H.264.
Aim under 2 MB. `-an` drops the sound a muted loop never plays.

```sh
ffmpeg -i in.mp4 -an -c:v libaom-av1 -crf 30 -b:v 0 -movflags +faststart hero.av1.mp4
ffmpeg -i in.mp4 -an -c:v libvpx-vp9 -crf 30 -b:v 0 hero.webm
ffmpeg -i in.mp4 -an -c:v libx264 -preset slow -crf 23 -pix_fmt yuv420p -movflags +faststart hero.mp4
```

## A headline wider than the window

Six words at most, on a loud page, and never words people must read whole.

```css
.hero--over { overflow-x: clip; }
.hero--over h1 { font: 800 clamp(4rem, 14vw, 14rem)/0.92 var(--display); letter-spacing: -0.04em; white-space: nowrap; margin: 0; }
@media (max-width: 60rem) { .hero--over h1 { white-space: normal; font-size: clamp(2.5rem, 10vw, 5rem); } }
```

## A line of type up the side

`writing-mode: vertical-rl` on a narrow column beside a quiet hero, holding something real (a volume, a season, a place),
never decoration. Not beside a huge horizontal headline: two directions compete. On a phone it turns horizontal.

## A row of logos

One colour, the same **height** (32-48px, about 24px on a phone), widths as they fall, and gaps of **two to three times the
height**. Real customers only, with leave to show them.
