# A palette from a mood, and faces that go together

For a project with no design yet. Where Hallmark v2 is installed, its `craft.md` (colour) and `fonts.md` hold the rules
and the overused faces; this file holds the starting points they don't.

## A palette, in this order

1. **The accent.** The person's colour, or a hue from the mood, at chroma 0.12-0.20:

   | Mood | Hue |
   |---|---|
   | warm, homely | 30-60 |
   | sun, market, harvest | 60-80 |
   | moss, plants | 130-160 |
   | technical, industrial | 220-250 |
   | late night, neon | 280-320 |

   Two hues in the mood (moss **and** rose)? One is the accent, the other tints the paper.
2. **The paper,** always tinted a little toward one hue (chroma 0.005-0.020):

   | Feel | Lightness |
   |---|---|
   | clinical, spec sheet | 98-100%, cool |
   | bright, airy, morning | 95-98%, warm |
   | archive, editorial | 92-95%, warm |
   | dark, restless, late | 12-18% |

   A second level is 2-4% away, a third 5-7% (skip it when little needs it).
3. **The ink:** 16-24% on light paper, 88-96% on dark, tinted 0.005-0.014. Second ink: 15-20% nearer the paper.
4. **The greys,** same tint: hairlines 70-82% on light paper, 26-34% on dark; quiet text must still read (step 6).
5. **On the accent:** dark text when its lightness is over about 60%, light text under it. Measure either way. **Focus:** the
   accent's hue, moved in lightness until it shows on every surface.
6. **Measure.** Text 4.5:1 on **every** surface it sits on, the second level included; large text, icons, field edges and
   the focus ring 3:1. An accent under 3:1 on the paper is a fill, never text or an icon.

### Five to start from

Lightness, chroma, hue for `oklch()`. Text pairs were measured at 4.5:1 or more on both paper levels, focus at 3:1 or more.
In *Oat and signal* and *Moss and rose* the accent is a fill only (2.8:1 and 2.4:1 on the paper).

| | Warm archive | Oat and signal | Moss and rose | Cold instrument | Midnight ember |
|---|---|---|---|---|---|
| `paper` | `94% 0.02 65` | `96% 0.012 80` | `96% 0.018 145` | `13% 0.012 220` | `14% 0.008 40` |
| `paper-2` | `91% 0.022 65` | `93% 0.014 80` | `93% 0.02 145` | `17% 0.014 220` | `18% 0.01 40` |
| `ink` | `22% 0.014 60` | `18% 0.01 60` | `22% 0.014 140` | `94% 0.01 220` | `94% 0.006 80` |
| `ink-2` | `40% 0.014 60` | `36% 0.008 70` | `42% 0.014 140` | `78% 0.01 220` | `80% 0.006 60` |
| `muted` | `50% 0.014 60` | `50% 0.008 70` | `50% 0.014 140` | `64% 0.012 220` | `66% 0.006 40` |
| `rule` | `78% 0.018 65` | `82% 0.01 80` | `82% 0.018 145` | `30% 0.012 220` | `30% 0.008 40` |
| `accent` | `52% 0.15 35` | `68% 0.2 42` | `72% 0.13 350` | `74% 0.12 220` | `68% 0.2 42` |
| `on-accent` | `97% 0.014 65` | `18% 0.01 60` | `22% 0.014 140` | `13% 0.012 220` | `14% 0.008 40` |
| `focus` | `50% 0.16 35` | `55% 0.16 42` | `55% 0.18 350` | `80% 0.11 220` | `74% 0.15 50` |

## Faces, by tone

Free ones (Google Fonts or Fontshare); check the licence and the language coverage before settling. **Bold** names are fine
faces that everyone reaches for first, so choose them for a reason. One display face, one body face, and a third only for one
job (code, figures, the name).

| Tone | Display | Body | Third |
|---|---|---|---|
| Editorial | Newsreader, EB Garamond, Cabinet Grotesk, **Fraunces**, **Instrument Serif** | IBM Plex Sans, Switzer, Source Serif 4 | JetBrains Mono, Geist Mono |
| Technical | JetBrains Mono, Geist Mono, Commit Mono | IBM Plex Sans, Switzer, **Geist** | Tomorrow or Cabinet Grotesk, for the name |
| Brutalist | Bricolage Grotesque 800, Anton, Tanker, Big Shoulders Display | Switzer, **Geist** | Geist Mono; **Space Grotesk** for figures |
| Soft | Sentient, Newsreader, Bricolage Grotesque 500 | Crimson Pro, Switzer | Satoshi, for labels |
| Luxury | Cardo, Bodoni Moda, **Cormorant Garamond**, **DM Serif Display** | EB Garamond, Crimson Pro, Source Serif 4 | none |
| Playful | Bricolage Grotesque, Satoshi, Sentient, Newsreader italic | Satoshi, Newsreader | Space Mono |
| Austere | Switzer 400, **Geist** 400, the system face | the same | Geist Mono |
| Atmospheric | Sentient, Tomorrow, Bricolage Grotesque | Switzer, **Geist** | JetBrains Mono |

**Paid faces, only with a licence the person confirms** (without it the page falls back and looks broken). Editorial:
Tiempos, Söhne, Reckless. Technical: Berkeley Mono, ABC Diatype. Brutalist: Druk, Monument Extended. Soft: GT Pressura,
Pangaia. Luxury: Canela, GT Super, Domaine. Playful: GT Maru. Austere: ABC Diatype, Söhne.

**The name in the nav and footer** may take a face of its own, and on a plain product page it should. Pairs that work: a
Geist body with an IBM Plex Mono or heavy Bricolage name; a Fraunces body with a Geist Mono name; a system body with a
JetBrains Mono or Newsreader name; an Inter Tight body with an EB Garamond name. A letter, a manifesto or a long read can
keep one family throughout.

Big Shoulders Display's width moves only with `font-variation-settings: "wdth" 110`, not `font-stretch`, in the Google
version Hallmark v1 used; look at the result.
