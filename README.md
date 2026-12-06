# Four Seasons

*A lone tree through four seasons* — a ~60-second animated short film
generated entirely from code. No footage, no assets, no drawing by hand:
every one of the 1,500 frames is computed by Python and stitched by ffmpeg.

![Storyboard](storyboard/storyboard.jpg)

## The film

One locked-off shot, one tree, one year. The tree is grown procedurally
exactly once and keeps the identical trunk and branch skeleton in every
frame — only the world around it changes:

- **Spring** — bare branches sprout pale leaves and pink blossom, petals
  drift on the breeze, a soft rain shower passes, the grass brightens.
- **Summer** — a deep green canopy under a high sun; a bird silhouette
  crosses the sky; at dusk, fireflies rise around the lower branches.
- **Autumn** — the canopy turns gold and red, leaves fall in wind gusts
  that bend the whole tree, and litter covers the ground.
- **Winter** — bare branches under snowfall; snow settles on every limb,
  a red cardinal stays behind, and the film ends on a single green bud.

There is no text in frame. The soundtrack is a generative ambient pad —
slow chords (Cmaj7 → Am7 → Fmaj7 → Gadd9 → Am → Em → Cmaj7 → Cmaj9)
synthesized with a stdlib wavetable synth and crossfaded across the year.

See [script.md](script.md) for the full chapter-by-chapter breakdown.

## How it was made

- **[codefilm.py](codefilm.py)** — the bundled render engine (from the
  `code-film-toolkit` project): a pure-stdlib framebuffer with span-based
  drawing primitives, RGBA sprites, keyframes and easing, a hand-written
  PNG encoder, and an ffmpeg stitcher.
- **[film.py](film.py)** — the film itself, written on top of the engine:
  - the tree is a recursive branch structure rasterized into stamp points;
    each point carries a sway weight, so wind bend is one multiplication;
  - ~450 leaves each run a full lifecycle — sprout, blossom, green, turn,
    fall, land, and get buried by snow — all as closed-form functions of
    time (no simulation state, so any frame can be rendered independently);
  - petals, rain, fireflies, falling leaves and snowfall are likewise
    deterministic particle functions of time;
  - sky, ground, hills and sun follow a keyframed palette timeline, which
    is what makes the chapter transitions blends instead of cuts;
  - the pad soundtrack is synthesized in `film.py` too (sine wavetable +
    two harmonics per note, per-chord envelopes), then muxed with ffmpeg.

## Re-render

Requirements: **Python 3.9+** (standard library only) and **ffmpeg** on PATH.

```bash
python3 film.py
```

This renders all frames, stitches `film.mp4` (1280×720, 25 fps, ~60 s,
H.264 + AAC), synthesizes the soundtrack and muxes it in. Expect roughly
15–25 minutes on one core — pure Python is patient work. If the audio
step fails for any reason, the script still delivers a picture-only
`film.mp4` and says so.

To look at a single moment without rendering the film:

```python
from film import build_scene
build_scene().render_preview("still.png", t=38.0)   # any time in [0, 60)
```

## Files

| File | What it is |
| --- | --- |
| `film.mp4` | The finished film |
| `film.py` | The film: tree, seasons, particles, soundtrack |
| `codefilm.py` | The render engine it runs on |
| `script.md` | Chapter/shots breakdown with timings |
| `storyboard/` | Six stills tracing the arc of the year |

## License

MIT — see [LICENSE](LICENSE). Copyright 2026 beihaiyouyu.
