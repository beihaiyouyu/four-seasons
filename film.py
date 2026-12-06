"""Four Seasons - a lone tree through the year.

A ~60-second code-animated short film rendered with the bundled codefilm
engine (pure Python standard library; ffmpeg only stitches/muxes).

One procedurally grown tree keeps the exact same trunk/branch skeleton for
the whole film.  Only foliage, particles, light and palette change with the
seasons, so the tree reads as one consistent character:

    0-15s   Spring  leaves sprout, blossom petals drift, a soft rain shower
    15-30s  Summer  deep green canopy, high sun, a bird crosses, fireflies
    30-45s  Autumn  gold/red leaves fall in wind gusts, leaf-covered ground
    45-60s  Winter  bare branches, snowfall, snow settles; a red cardinal
                    stays behind, and the film ends on a single green bud

There is no text in frame.  A generative ambient pad (stdlib wavetable
synthesis) is muxed in as the soundtrack.

Run:  python3 film.py     ->  film.mp4  (1280x720, 25 fps, ~60 s)
"""

import math
import os
import subprocess
import wave

from codefilm import (Scene, Sprite, clamp, lerp, lerp_color, ease_in_out)

W, H, FPS, DUR = 1280, 720, 25, 60.0
HERE = os.path.dirname(os.path.abspath(__file__))


# ---------------------------------------------------------------------------
# Deterministic helpers
# ---------------------------------------------------------------------------

def h01(i, salt=0.0):
    """Deterministic hash of an index -> [0, 1)."""
    v = math.sin(i * 127.1 + salt * 311.7) * 43758.5453
    return v - math.floor(v)


def smooth(a, b, x):
    """Smoothstep ramp: 0 below a, 1 above b."""
    u = clamp((x - a) / (b - a))
    return u * u * (3.0 - 2.0 * u)


def mixc(c1, c2, u):
    return lerp_color(c1, c2, clamp(u))


# Seasonal phase factors (global timeline)
def winter_u(t):
    return smooth(44.0, 49.0, t)


def autumn_u(t):
    return smooth(29.5, 36.0, t) * (1.0 - winter_u(t))


def dusk_u(t):
    """Late-summer golden dusk, ~25.5-30s."""
    return smooth(25.0, 28.0, t) * (1.0 - smooth(29.5, 31.5, t))


# ---------------------------------------------------------------------------
# Palette timeline: (t, sky_top, sky_bottom, ground, hill)
# ---------------------------------------------------------------------------

PAL_STOPS = [
    (0.0,  (116, 168, 218), (198, 226, 242), (104, 176, 88),  (140, 180, 150)),
    (8.0,  (110, 175, 225), (205, 232, 245), (96, 182, 84),   (130, 178, 148)),
    (11.0, (103, 126, 154), (172, 188, 199), (92, 160, 80),   (118, 148, 133)),
    (14.0, (110, 175, 225), (206, 233, 246), (97, 183, 85),   (131, 179, 149)),
    (22.0, (64, 138, 224),  (168, 214, 246), (74, 156, 74),   (110, 168, 130)),
    (27.0, (72, 110, 178),  (240, 190, 130), (80, 140, 70),   (112, 150, 115)),
    (31.0, (92, 128, 178),  (238, 204, 150), (158, 132, 74),  (150, 140, 105)),
    (38.0, (96, 124, 172),  (232, 198, 148), (150, 126, 72),  (146, 136, 104)),
    (43.0, (102, 122, 160), (220, 190, 150), (140, 118, 80),  (135, 128, 110)),
    (47.0, (140, 158, 182), (224, 231, 240), (214, 224, 233), (178, 190, 204)),
    (52.0, (148, 164, 186), (226, 233, 242), (232, 238, 244), (190, 200, 212)),
    (60.0, (150, 166, 188), (233, 239, 246), (234, 240, 246), (192, 202, 214)),
]


def sample_stops(stops, t):
    """Lerp every color field of a stop list at time t."""
    if t <= stops[0][0]:
        return stops[0][1:]
    for (t0, *c0), (t1, *c1) in zip(stops, stops[1:]):
        if t <= t1:
            u = (t - t0) / (t1 - t0) if t1 > t0 else 0.0
            u = u * u * (3.0 - 2.0 * u)
            return tuple(lerp_color(a, b, u) for a, b in zip(c0, c1))
    return stops[-1][1:]


def palette(t):
    top, bot, ground, hill = sample_stops(PAL_STOPS, t)
    return {"top": top, "bot": bot, "ground": ground, "hill": hill}


# Sun timeline: (t, x, y, glow_opacity, core_color)
SUN_STOPS = [
    (0.0,  1085.0, 208.0, 0.55, (255, 246, 205)),
    (14.0, 1065.0, 130.0, 0.75, (255, 248, 210)),
    (22.0, 1050.0, 112.0, 0.85, (255, 250, 215)),
    (27.0, 975.0,  188.0, 0.90, (255, 224, 150)),
    (31.0, 1005.0, 252.0, 0.70, (255, 214, 130)),
    (43.0, 1040.0, 235.0, 0.55, (255, 205, 130)),
    (47.0, 1150.0, 150.0, 0.30, (238, 241, 245)),
    (60.0, 1150.0, 150.0, 0.30, (238, 241, 245)),
]


def sun_state(t):
    if t <= SUN_STOPS[0][0]:
        s = SUN_STOPS[0]
        return s[1], s[2], s[3], s[4]
    for a, b in zip(SUN_STOPS, SUN_STOPS[1:]):
        if t <= b[0]:
            u = (t - a[0]) / (b[0] - a[0]) if b[0] > a[0] else 0.0
            u = u * u * (3.0 - 2.0 * u)
            return (lerp(a[1], b[1], u), lerp(a[2], b[2], u),
                    lerp(a[3], b[3], u), lerp_color(a[4], b[4], u))
    s = SUN_STOPS[-1]
    return s[1], s[2], s[3], s[4]


# ---------------------------------------------------------------------------
# Landscape geometry (fixed for the whole film)
# ---------------------------------------------------------------------------

def ground_y(x):
    """Top edge of the ground at column x."""
    return (604.0 + 9.0 * math.sin(x * 0.004 + 1.7)
            + 5.0 * math.sin(x * 0.0113 + 0.4)
            - 10.0 * math.exp(-(((x - 640) / 260.0) ** 2)))


def _row_spans(y_fn, y_lo, y_hi):
    """Precompute one (y, x0, x1) span per row where y_fn(x) <= y."""
    spans = []
    for y in range(y_lo, y_hi):
        x0 = None
        x1 = None
        for x in range(0, W, 4):
            if y_fn(x) <= y:
                if x0 is None:
                    x0 = x
                x1 = x
        if x0 is not None:
            spans.append((y, max(0, x0 - 2), min(W - 1, x1 + 2)))
    return spans


GROUND_SPANS = _row_spans(ground_y, 580, H)


def ridge_y(x):
    return 566.0 + 22.0 * math.sin(x * 0.0021 + 0.5) + 10.0 * math.sin(x * 0.0057 + 2.0)


HILL_SPANS = _row_spans(ridge_y, 520, 645)

# Grass blades (spring/summer texture on the ground)
GRASS = []
for _i in range(420):
    _gx = h01(_i, 41) * W
    _gy = ground_y(_gx) + 3 + h01(_i, 42) * 95
    GRASS.append((_gx, _gy, 3 + int(h01(_i, 43) * 5), h01(_i, 44)))

# Snow sparkles (winter texture on the ground)
SPARKLES = []
for _i in range(110):
    _sx = h01(_i, 51) * W
    SPARKLES.append((_sx, ground_y(_sx) + 3 + h01(_i, 52) * 100))


# ---------------------------------------------------------------------------
# The tree: grown once, identical skeleton in every frame
# ---------------------------------------------------------------------------

def build_tree():
    """Returns (branch stamp lists, leaf anchor list).

    Each branch is a list of (x, y, r, sway_weight) stamp points.
    Each leaf anchor is a dict with position + deterministic variation.
    """
    branches = []
    anchors = []

    def branch(x, y, ang, length, width, depth):
        ex = x + math.sin(ang) * length
        ey = y - math.cos(ang) * length
        steps = max(2, int(length / 3))
        pts = []
        for i in range(steps + 1):
            u = i / steps
            px = lerp(x, ex, u)
            py = lerp(y, ey, u)
            r = max(1.5, (width * (1.0 - u) + width * 0.62 * u) / 2.0)
            wgt = clamp((618.0 - py) / 470.0) ** 1.7
            pts.append((px, py, r, wgt))
        branches.append(pts)
        if depth >= 3:
            anchors.append((ex, ey))
            if depth >= 5:
                anchors.append((lerp(x, ex, 0.55), lerp(y, ey, 0.55)))
        if depth >= 6 or length < 16:
            return
        n = 2
        for k in range(n):
            spread = ((k - (n - 1) / 2.0) * (0.46 + 0.16 * h01(depth * 10 + k, 3))
                      + (h01(k, depth * 3 + 1) - 0.5) * 0.16)
            branch(ex, ey, ang + spread,
                   length * (0.74 + 0.08 * h01(k, depth + 7)),
                   width * 0.64, depth + 1)

    # Trunk: a slightly leaning, tapered column.
    trunk = []
    steps = 44
    for i in range(steps + 1):
        u = i / steps
        px = 640.0 + 6.0 * math.sin(u * 2.2)
        py = 618.0 - 150.0 * u
        r = (30.0 * (1.0 - u) + 17.0 * u) / 2.0
        trunk.append((px, py, r, clamp((618.0 - py) / 470.0) ** 1.7))
    branches.append(trunk)
    top_x, top_y = trunk[-1][0], trunk[-1][1]
    for ang in (-0.52, 0.0, 0.52):
        branch(top_x, top_y, ang, 118.0, 15.0, 1)
    return branches, anchors


BRANCHES, _ANCHORS = build_tree()

# Leaves: a subsample of anchors, each with its own lifecycle variation.
LEAVES = []
for _i, (ax, ay) in enumerate(_ANCHORS):
    if h01(_i, 5) >= 0.60 and _i % 3:
        continue
    LEAVES.append({
        "x": ax + (h01(_i, 6) - 0.5) * 22,
        "y": ay + (h01(_i, 7) - 0.5) * 18,
        "phase": h01(_i, 8),
        "r": 7.0 + h01(_i, 9) * 6.0,
        "blossom": h01(_i, 10) < 0.30,
        "green": mixc((52, 140, 60), (86, 168, 74), h01(_i, 11)),
        "autumn": [(232, 170, 60), (226, 120, 45), (198, 70, 50),
                   (214, 150, 55)][int(h01(_i, 12) * 4) % 4],
        "fall_start": 33.0 + h01(_i, 13) * 9.0,
        "fall_dur": 3.0 + h01(_i, 14) * 1.6,
        "wgt": clamp((618.0 - ay) / 470.0) ** 1.7,
    })
    # A companion leaf near most anchors, so the canopy reads full.
    if h01(_i, 16) < 0.8:
        comp = dict(LEAVES[-1])
        comp["x"] = comp["x"] + (h01(_i, 17) - 0.5) * 30
        comp["y"] = comp["y"] + (h01(_i, 18) - 0.5) * 22
        comp["r"] = comp["r"] * 0.78
        comp["fall_start"] = comp["fall_start"] + 0.4
        LEAVES.append(comp)

# A bare twig cluster that carries red berries in winter.
BERRIES = []
for _i, (ax, ay) in enumerate(_ANCHORS):
    if 300 < ay < 420 and h01(_i, 15) < 0.10:
        BERRIES.append((ax, ay))
BERRIES = BERRIES[:6]

# Perch point for the winter cardinal: the branch stamp nearest a target.
_perch_target = (706.0, 372.0)
CARDINAL_POS = min(
    (p for pts in BRANCHES for p in pts),
    key=lambda p: (p[0] - _perch_target[0]) ** 2 + (p[1] - _perch_target[1]) ** 2)
CARDINAL_POS = (CARDINAL_POS[0], CARDINAL_POS[1] - CARDINAL_POS[2] - 20)

# The final bud grows on the highest leaf anchor.
BUD_POS = min(_ANCHORS, key=lambda p: p[1])


# ---------------------------------------------------------------------------
# Sprites (built once)
# ---------------------------------------------------------------------------

GLOW_WARM = Sprite.radial_glow(340, (255, 224, 150), power=2.2)
GLOW_PALE = Sprite.radial_glow(340, (232, 238, 246), power=2.2)
FIREFLY_GLOW = Sprite.radial_glow(30, (255, 240, 160), power=1.8)
BUD_GLOW = Sprite.radial_glow(56, (165, 255, 175), power=1.8)


def _cloud_sprite():
    blobs = [(90, 70, 55), (150, 55, 70), (215, 68, 58), (150, 82, 62),
             (255, 78, 40)]

    def fn(x, y):
        a = 0.0
        for cx, cy, r in blobs:
            d = math.hypot(x - cx, y - cy) / r
            a = max(a, max(0.0, 1.0 - d) ** 1.6)
        return (255, 255, 255, int(190 * a))

    return Sprite.from_function(330, 120, fn)


CLOUD = _cloud_sprite()
CLOUDS = [(120, 70, 6.0, 0.85), (760, 130, 4.0, 0.65), (430, 45, 8.0, 0.5)]

# Bitmap sprites: '.' is transparent.
BIRD_A = [
    "#............#",
    ".##........##.",
    "..##......##..",
    "...###..###...",
    ".....####.....",
]
BIRD_B = [
    ".....####.....",
    "...###..###...",
    "..##......##..",
    ".##........##.",
    "#............#",
]

CARDINAL = [
    ".......RR.......",
    "......RRRR......",
    ".....ORRRR......",
    "....KRRRRRR.....",
    "...RRRRRRRRR....",
    "..RRRDDDRRRRR...",
    "..RRRDDDDRRR....",
    "...RRRRRRR......",
    "....RRRRR.......",
    "....R...R.......",
    "...D.....D......",
]
CARDINAL_COLORS = {"R": (203, 42, 46), "D": (148, 24, 30),
                   "O": (240, 140, 40), "K": (30, 26, 28)}


def draw_bitmap(cv, rows, x, y, scale, color_map):
    for ry, row in enumerate(rows):
        for rx, ch in enumerate(row):
            if ch == ".":
                continue
            col = color_map(ch) if callable(color_map) else color_map[ch]
            for sy in range(scale):
                cv.fill_span(int(y + ry * scale + sy),
                             int(x + rx * scale), int(x + (rx + 1) * scale - 1),
                             col)


# ---------------------------------------------------------------------------
# Wind
# ---------------------------------------------------------------------------

def bend_at(t):
    """Horizontal bend (px at canopy top) from breeze + autumn gusts."""
    base = 2.5 + 1.5 * math.sin(t * 0.5)
    gust_env = smooth(30.0, 34.0, t) * (1.0 - smooth(43.0, 46.0, t))
    gust = gust_env * (7.0 + 6.0 * math.sin(t * 0.9) + 4.0 * math.sin(t * 2.3 + 1.0))
    calm = 1.0 - 0.7 * winter_u(t)
    return (base + max(0.0, gust)) * calm


# ---------------------------------------------------------------------------
# Scene elements (drawn in order)
# ---------------------------------------------------------------------------

def draw_background(cv, t):
    pal = palette(t)
    cv.fill_vertical_gradient(pal["top"], pal["bot"])
    # Sun: warm/pale glow sprites + core disc.
    sx, sy, glow_o, core = sun_state(t)
    wn = winter_u(t)
    if glow_o * (1.0 - wn) > 0.02:
        cv.blit_alpha(GLOW_WARM, int(sx - 170), int(sy - 170), glow_o * (1.0 - wn))
    if glow_o * wn > 0.02:
        cv.blit_alpha(GLOW_PALE, int(sx - 170), int(sy - 170), glow_o * wn * 0.9)
    cv.fill_circle(int(sx), int(sy), 42, core)
    # Clouds drift slowly and wrap around.
    cloud_o = 0.85 - 0.35 * wn
    for i, (cx, cy, speed, o) in enumerate(CLOUDS):
        x = (cx + t * speed) % (W + 380) - 380
        cv.blit_alpha(CLOUD, int(x), int(cy), cloud_o * o)


def draw_hills(cv, t):
    cv.draw_spans(HILL_SPANS, palette(t)["hill"])


def draw_bird(cv, t):
    """One bird silhouette crosses the summer sky (~19-22.5s)."""
    if not (19.0 <= t <= 22.5):
        return
    u = (t - 19.0) / 3.5
    x = lerp(-90.0, 1370.0, u)
    y = 168.0 + 26.0 * math.sin(u * math.pi * 3.0) + 24.0 * u
    rows = BIRD_A if int(t / 0.18) % 2 == 0 else BIRD_B
    draw_bitmap(cv, rows, x, y, 3, lambda ch: (38, 40, 52))


def draw_ground(cv, t):
    pal = palette(t)
    cv.draw_spans(GROUND_SPANS, pal["ground"])
    wn = winter_u(t)
    # Grass texture fades as autumn/winter take over.
    grass_o = (1.0 - smooth(28.0, 34.0, t)) * (1.0 - wn)
    if grass_o > 0.05:
        col = mixc(pal["ground"], (46, 120, 44), 0.55)
        for gx, gy, gh, ph in GRASS:
            if ph > grass_o:
                continue
            sway = int(math.sin(t * 1.4 + ph * 20.0) * 1.5)
            for k in range(gh):
                cv.set_pixel(int(gx) + (sway if k > gh // 2 else 0), int(gy) - k, col)
    # Snow sparkles appear with the snow cover.
    if wn > 0.4:
        for i, (sx, sy) in enumerate(SPARKLES):
            if h01(i, 53) < wn:
                cv.set_pixel(int(sx), int(sy), (255, 255, 255))


def leaf_color(lf, t):
    """Current color of a leaf: blossom/spring green -> summer -> autumn."""
    au = smooth(30.0, 40.0, t + (lf["phase"] - 0.5) * 4.0)
    col = mixc(lf["green"], lf["autumn"], au)
    if t < 9.0:  # spring: pale new green, blossom anchors start pink
        fresh = mixc((152, 212, 110), lf["green"], smooth(1.0, 8.0, t))
        col = mixc(fresh, col, smooth(8.0, 12.0, t))
        if lf["blossom"]:
            pink = mixc((246, 190, 205), col, smooth(3.0, 8.5, t))
            col = mixc(pink, col, smooth(8.0, 12.0, t))
    return col


def draw_foliage(cv, t, bend):
    """Leaves on the tree, falling leaves, and the leaf-covered ground."""
    wn = winter_u(t)
    snowcov = smooth(46.0, 53.0, t)
    for i, lf in enumerate(LEAVES):
        grow = smooth(0.5, 5.0, t - lf["phase"] * 3.0)
        if grow <= 0.0:
            continue
        col = leaf_color(lf, t)
        r = lf["r"] * grow
        fs = lf["fall_start"]
        if t < fs:
            # On the branch: swaying with the wind.
            dx = bend * lf["wgt"] + math.sin(t * 1.3 + lf["phase"] * 21.0) * 1.6
            x = lf["x"] + dx
            y = lf["y"] + math.sin(t * 1.1 + lf["phase"] * 13.0) * 1.2
            if r >= 2.0:
                cv.fill_circle(int(x), int(y), int(r), col)
                cv.fill_circle(int(x - r * 0.25), int(y - r * 0.25),
                               max(1, int(r * 0.55)),
                               mixc(col, (255, 255, 235), 0.18))
            continue
        # Falling or landed.
        ft = t - fs
        u = clamp(ft / lf["fall_dur"])
        gy = ground_y(lf["x"]) + 3.0 + lf["phase"] * 9.0
        if u < 1.0:
            y = lf["y"] + (gy - lf["y"]) * (u ** 1.55)
            x = (lf["x"] + bend * lf["wgt"]
                 + math.sin(ft * 2.2 + lf["phase"] * 31.0) * 15.0 * u
                 + bend * 2.2 * u)
            cv.fill_circle(int(x), int(y), max(2, int(r * 0.9)), col)
        else:
            # Landed: a flat litter leaf, buried progressively by snow.
            if h01(i, 7) < snowcov:
                continue
            lb = bend_at(fs + lf["fall_dur"])  # wind as it was at landing
            x = (lf["x"] + lb * lf["wgt"]
                 + math.sin(lf["fall_dur"] * 2.2 + lf["phase"] * 31.0) * 15.0
                 + lb * 2.2)
            dark = mixc(col, (90, 70, 45), 0.35)
            cv.fill_span(int(gy), int(x - r), int(x + r), dark)
            cv.fill_span(int(gy) + 1, int(x - r * 0.7), int(x + r * 0.7), dark)


def draw_tree(cv, t, bend):
    wn = winter_u(t)
    bark = mixc((94, 74, 60), (106, 94, 86), wn)
    snowacc = smooth(46.0, 54.0, t)
    idx = 0
    for pts in BRANCHES:
        for (x, y, r, wgt) in pts:
            dx = bend * wgt
            cv.fill_circle(int(x + dx), int(y), max(1, int(r)), bark)
            if snowacc > 0.0 and r >= 2.6 and h01(idx, 31) < snowacc:
                cv.fill_circle(int(x + dx), int(y - r * 0.55),
                               max(1, int(r * 0.72)), (240, 246, 252))
            idx += 1


def draw_winter_life(cv, t):
    """Red berries + the cardinal that stays through winter, then the bud."""
    wn = winter_u(t)
    if wn > 0.25:
        for (bx, by) in BERRIES:
            cv.fill_circle(int(bx), int(by), 3, (196, 40, 44))
    if t > 45.5:
        bob = int(math.sin(t * 2.0) * 1.2) if t < 57.0 else 0
        draw_bitmap(cv, CARDINAL, CARDINAL_POS[0], CARDINAL_POS[1] + bob, 2,
                    CARDINAL_COLORS)
    # The last seconds: a single green bud swells on the highest twig.
    bu = smooth(56.5, 59.0, t)
    if bu > 0.0:
        bx, by = BUD_POS
        cv.blit_alpha(BUD_GLOW, int(bx - 28), int(by - 28), 0.38 * bu)
        cv.fill_circle(int(bx), int(by), max(1, int(1.5 + 3.5 * bu)),
                       (110, 205, 95))


def draw_particles(cv, t):
    # --- Spring: drifting blossom petals (4-14s) ---
    if 4.0 <= t <= 14.5:
        fade = smooth(4.0, 5.5, t) * (1.0 - smooth(13.5, 14.5, t))
        for i in range(34):
            ax, ay = _ANCHORS[int(h01(i, 61) * len(_ANCHORS)) % len(_ANCHORS)]
            age = (t * 0.9 + i * 1.37) % 9.0
            u = age / 9.0
            x = ax + age * 16.0 + math.sin(age * 1.8 + i) * 22.0
            y = ay + age * 44.0
            if y > 610:
                continue
            a = fade * (1.0 - u * 0.6)
            cv.blend_pixel(int(x), int(y), (246, 188, 205), a)
            cv.blend_pixel(int(x) + 1, int(y), (246, 188, 205), a * 0.8)
            cv.blend_pixel(int(x), int(y) + 1, (238, 168, 188), a * 0.8)
    # --- Spring: a soft rain shower (~9.5-13.5s) ---
    rain = smooth(9.5, 10.5, t) * (1.0 - smooth(12.8, 13.6, t))
    if rain > 0.02:
        for i in range(130):
            x = (h01(i, 11) * W + t * 34.0) % W
            y = (h01(i, 12) * H + t * 800.0) % H
            for k in range(3):
                cv.blend_pixel(int(x - k), int(y - 3 * k), (212, 228, 242),
                               0.5 * rain)
    # --- Late summer: fireflies in the dusk ---
    du = dusk_u(t)
    if du > 0.02:
        for i in range(22):
            cx = 240.0 + h01(i, 71) * 800.0
            cy = 400.0 + h01(i, 72) * 170.0
            x = cx + math.sin(t * 0.5 + i * 1.9) * 42.0
            y = cy + math.cos(t * 0.37 + i * 2.6) * 24.0
            pulse = 0.5 + 0.5 * math.sin(t * 2.1 + i * 1.7)
            cv.blit_alpha(FIREFLY_GLOW, int(x - 15), int(y - 15),
                          du * (0.15 + 0.5 * pulse))
    # --- Winter: snowfall ---
    sn = smooth(45.0, 48.0, t)
    if sn > 0.02:
        thin = 1.0 - 0.55 * smooth(57.0, 60.0, t)  # quieter at the very end
        for i in range(240):
            if h01(i, 83) > sn * thin + 0.05:
                continue
            speed = 26.0 + h01(i, 22) * 30.0
            x = (h01(i, 21) * W + math.sin(t * 0.7 + i) * 20.0 + t * 6.0) % W
            y = (h01(i, 23) * H + t * speed) % H
            r = 1 + int(h01(i, 24) * 3)
            if r == 1:
                cv.set_pixel(int(x), int(y), (235, 242, 250))
            else:
                cv.fill_circle(int(x), int(y), r - 1, (242, 247, 252))


def build_scene():
    scene = Scene(W, H, DUR, fps=FPS, background=draw_background)
    scene.add(draw_hills)
    scene.add(draw_bird)
    scene.add(draw_ground)

    def tree_and_foliage(cv, t):
        bend = bend_at(t)
        draw_tree(cv, t, bend)
        draw_foliage(cv, t, bend)

    scene.add(tree_and_foliage)
    scene.add(draw_winter_life)
    scene.add(draw_particles)
    return scene


# ---------------------------------------------------------------------------
# Generative ambient pad soundtrack (stdlib wavetable synthesis)
# ---------------------------------------------------------------------------

# One chord every 7.5 s; each rings for 10 s so chords crossfade.
CHORDS = [
    [130.81, 261.63, 329.63, 392.00, 493.88],   # Cmaj7   - spring
    [110.00, 220.00, 261.63, 329.63, 392.00],   # Am7     - spring
    [87.31, 174.61, 220.00, 261.63, 329.63],    # Fmaj7   - summer
    [98.00, 196.00, 246.94, 293.66, 440.00],    # Gadd9   - summer
    [110.00, 220.00, 261.63, 329.63],           # Am      - autumn
    [82.41, 164.81, 196.00, 246.94, 329.63],    # Em      - autumn
    [130.81, 196.00, 261.63, 329.63, 493.88],   # Cmaj7   - winter
    [130.81, 196.00, 261.63, 329.63, 587.33],   # Cmaj9   - the bud
]
SR = 22050
_TABLE = [math.sin(2.0 * math.pi * i / 8192.0) for i in range(8192)]
_PARTIALS = [(1, 1.0), (2, 0.22), (3, 0.07)]


def synth_pad(path):
    """Render the 60 s pad to a mono WAV at *path*."""
    n_total = int(DUR * SR)
    master = [0.0] * n_total
    slot = 7.5
    chord_len = 10.0
    for ci, notes in enumerate(CHORDS):
        start = int(ci * slot * SR)
        length = int(chord_len * SR)
        # Precompute per-note phase increments per partial.
        voices = []
        for f in notes:
            for mult, gain in _PARTIALS:
                inc = f * mult * 8192.0 / SR
                voices.append((inc, gain / len(notes)))
        phases = [h01(ci * 17 + vi, 91) * 8192.0 for vi in range(len(voices))]
        for n in range(length):
            idx = start + n
            if idx >= n_total:
                break
            tt = n / SR
            env = smooth(0.0, 2.2, tt) * (1.0 - smooth(chord_len - 2.8,
                                                       chord_len, tt))
            if env <= 0.0:
                continue
            s = 0.0
            for vi, (inc, gain) in enumerate(voices):
                p = phases[vi] + inc * n
                s += _TABLE[int(p) & 8191] * gain
            master[idx] += s * env
    # Global fade in/out + gentle master gain, then quantize to int16.
    import array
    out = array.array("h", bytes(2 * n_total))
    peak = 0.32
    for i, v in enumerate(master):
        g = smooth(0.0, 4.0, i / SR) * (1.0 - smooth(DUR - 4.0, DUR, i / SR))
        s = int(clamp(v * g * peak, -1.0, 1.0) * 32767)
        out[i] = s
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes(out.tobytes())
    return path


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    scene = build_scene()
    picture = os.path.join(HERE, "_picture.mp4")
    print("Rendering %d frames (%dx%d @ %dfps)..."
          % (int(DUR * FPS), W, H, FPS))
    scene.render_mp4(picture)

    final = os.path.join(HERE, "film.mp4")
    pad = os.path.join(HERE, "_pad.wav")
    try:
        print("Synthesising ambient pad...")
        synth_pad(pad)
        print("Muxing soundtrack...")
        subprocess.run(
            ["ffmpeg", "-y", "-i", picture, "-i", pad,
             "-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-ac", "2",
             "-shortest", final],
            check=True, capture_output=True)
        os.remove(picture)
        os.remove(pad)
    except Exception as exc:  # audio is a bonus; never lose the picture
        print("Audio step failed (%s); delivering picture-only film." % exc)
        os.replace(picture, final)
    print("Done:", final)


if __name__ == "__main__":
    main()
