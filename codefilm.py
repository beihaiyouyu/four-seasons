"""codefilm - a tiny, dependency-free render engine for code-generated animation.

A scene is defined in pure Python: layered shapes, gradients and sprites whose
position, scale and opacity are driven by keyframes over time.  Frames are
rendered to PNG with a hand-written encoder (zlib + struct, RGB), and when
``ffmpeg`` is available on PATH the frames are stitched into an MP4.

Only the Python standard library is used.  Requires Python 3.9+.

Quick start::

    from codefilm import Scene, Sprite, SpriteElement, Keyframes, ease_in_out

    scene = Scene(640, 360, duration=2.0, background=(16, 18, 40))
    glow = Sprite.radial_glow(160, (255, 180, 80))
    scene.add(SpriteElement(
        glow,
        x=Keyframes([(0.0, 80), (2.0, 560)], easing=ease_in_out),
        y=180, opacity=Keyframes([(0.0, 0.0), (0.4, 1.0), (2.0, 1.0)]),
    ))
    scene.render_mp4("out.mp4")
"""

import math
import os
import shutil
import struct
import subprocess
import tempfile
import zlib

__all__ = [
    "linear", "ease_in", "ease_out", "ease_in_out",
    "clamp", "lerp", "lerp_color",
    "Keyframes", "Canvas", "Sprite", "RowSprite",
    "SpriteElement", "Scene", "write_png",
]

# ---------------------------------------------------------------------------
# Small numeric helpers and easing functions
# ---------------------------------------------------------------------------

def clamp(v, lo=0.0, hi=1.0):
    """Clamp *v* into the range [lo, hi]."""
    return lo if v < lo else hi if v > hi else v


def lerp(a, b, u):
    """Linear interpolation between *a* and *b* by fraction *u*."""
    return a + (b - a) * u


def lerp_color(c1, c2, u):
    """Interpolate between two (r, g, b) colors, returning an int tuple."""
    return tuple(int(round(lerp(a, b, u))) for a, b in zip(c1, c2))


def linear(u):
    """Identity easing."""
    return u


def ease_in(u):
    """Quadratic ease-in (slow start)."""
    return u * u


def ease_out(u):
    """Quadratic ease-out (slow end)."""
    return 1.0 - (1.0 - u) * (1.0 - u)


def ease_in_out(u):
    """Smoothstep ease-in-out."""
    return u * u * (3.0 - 2.0 * u)


def _as_keyframes(value, default_easing=linear):
    """Wrap a plain number in a constant Keyframes, pass Keyframes through."""
    if isinstance(value, Keyframes):
        return value
    return Keyframes([(0.0, float(value))], easing=default_easing)


# ---------------------------------------------------------------------------
# Keyframes
# ---------------------------------------------------------------------------

class Keyframes:
    """A scalar value animated over time by (time, value) keyframe points.

    Between two points the value is interpolated; the easing function is
    applied to the local fraction of each segment.  Outside the keyed range
    the value clamps to the first/last keyframe.
    """

    def __init__(self, points, easing=linear):
        if not points:
            raise ValueError("Keyframes needs at least one point")
        self.points = sorted((float(t), float(v)) for t, v in points)
        self.easing = easing

    def value(self, t):
        """Sample the animated value at time *t* (seconds)."""
        pts = self.points
        if t <= pts[0][0]:
            return pts[0][1]
        if t >= pts[-1][0]:
            return pts[-1][1]
        for (t0, v0), (t1, v1) in zip(pts, pts[1:]):
            if t0 <= t <= t1:
                u = 0.0 if t1 == t0 else (t - t0) / (t1 - t0)
                return lerp(v0, v1, self.easing(u))
        return pts[-1][1]  # pragma: no cover - unreachable

    __call__ = value


# ---------------------------------------------------------------------------
# PNG encoding (RGB, filter 0 per scanline)
# ---------------------------------------------------------------------------

def _png_chunk(tag, data):
    return (struct.pack(">I", len(data)) + tag + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))


def encode_png(width, height, rgb):
    """Encode raw RGB bytes (width*height*3) as a PNG byte string."""
    stride = width * 3
    raw = bytearray((stride + 1) * height)
    for y in range(height):
        o = y * (stride + 1)
        raw[o] = 0  # filter: none
        raw[o + 1:o + 1 + stride] = rgb[y * stride:(y + 1) * stride]
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n"
            + _png_chunk(b"IHDR", ihdr)
            + _png_chunk(b"IDAT", zlib.compress(bytes(raw), 6))
            + _png_chunk(b"IEND", b""))


def write_png(path, width, height, rgb):
    """Write raw RGB bytes to *path* as a PNG file."""
    with open(path, "wb") as fh:
        fh.write(encode_png(width, height, rgb))


# ---------------------------------------------------------------------------
# Canvas - the framebuffer everything draws into
# ---------------------------------------------------------------------------

class Canvas:
    """An RGB framebuffer with fast span/slice-based drawing primitives.

    Pixel data lives in ``self.data`` (a bytearray of width*height*3).
    Most primitives fill whole scanline spans with slice assignment, which
    keeps pure-Python rendering fast enough for 720p.
    """

    def __init__(self, width, height):
        self.width = width
        self.height = height
        self.data = bytearray(width * height * 3)

    # -- whole-frame operations -------------------------------------------

    def fill(self, color):
        """Fill the whole canvas with a solid (r, g, b) color."""
        self.data[:] = bytes(color) * (self.width * self.height)

    def set_background(self, rgb_bytes):
        """Copy a pre-rendered full-frame RGB buffer into the canvas."""
        self.data[:] = rgb_bytes

    def fill_vertical_gradient(self, top, bottom):
        """Fill with a vertical gradient from *top* to *bottom* color."""
        w, h = self.width, self.height
        for y in range(h):
            u = y / (h - 1) if h > 1 else 0.0
            row = bytes(lerp_color(top, bottom, u)) * w
            o = y * w * 3
            self.data[o:o + w * 3] = row

    # -- span / shape primitives ------------------------------------------

    def fill_span(self, y, x0, x1, color):
        """Fill pixels x0..x1 (inclusive) on row *y* with *color*."""
        if y < 0 or y >= self.height:
            return
        x0 = max(0, x0)
        x1 = min(self.width - 1, x1)
        if x0 > x1:
            return
        n = x1 - x0 + 1
        o = (y * self.width + x0) * 3
        self.data[o:o + n * 3] = bytes(color) * n

    def draw_spans(self, spans, color, dx=0):
        """Fill precomputed (y, x0, x1) spans, optionally shifted by *dx*."""
        px = bytes(color)
        w = self.width
        for y, x0, x1 in spans:
            x0 += dx
            x1 += dx
            if x0 < 0:
                x0 = 0
            if x1 >= w:
                x1 = w - 1
            if x0 > x1 or y < 0 or y >= self.height:
                continue
            n = x1 - x0 + 1
            o = (y * w + x0) * 3
            self.data[o:o + n * 3] = px * n

    def fill_circle(self, cx, cy, r, color):
        """Fill a circle via scanline spans."""
        px = bytes(color)
        w, h = self.width, self.height
        r2 = r * r
        for yy in range(max(0, cy - r), min(h, cy + r + 1)):
            dy = yy - cy
            dx = int(math.sqrt(r2 - dy * dy))
            x0 = max(0, cx - dx)
            x1 = min(w - 1, cx + dx)
            if x0 > x1:
                continue
            n = x1 - x0 + 1
            o = (yy * w + x0) * 3
            self.data[o:o + n * 3] = px * n

    def set_pixel(self, x, y, color):
        """Set a single pixel (bounds-checked)."""
        if 0 <= x < self.width and 0 <= y < self.height:
            o = (y * self.width + x) * 3
            self.data[o:o + 3] = bytes(color)

    def blend_pixel(self, x, y, color, alpha):
        """Alpha-blend *color* over a single pixel; alpha in [0, 1]."""
        if alpha <= 0.0 or not (0 <= x < self.width and 0 <= y < self.height):
            return
        o = (y * self.width + x) * 3
        if alpha >= 1.0:
            self.data[o:o + 3] = bytes(color)
            return
        ia = 1.0 - alpha
        d = self.data
        d[o] = int(color[0] * alpha + d[o] * ia)
        d[o + 1] = int(color[1] * alpha + d[o + 1] * ia)
        d[o + 2] = int(color[2] * alpha + d[o + 2] * ia)

    # -- sprite blitting ----------------------------------------------------

    def blit_alpha(self, sprite, x, y, opacity=1.0):
        """Alpha-blend an RGBA :class:`Sprite` at top-left (*x*, *y*)."""
        if opacity <= 0.0:
            return
        sw, sh, data = sprite.width, sprite.height, sprite.data
        x0 = max(0, x)
        y0 = max(0, y)
        x1 = min(self.width, x + sw)
        y1 = min(self.height, y + sh)
        if x0 >= x1 or y0 >= y1:
            return
        dst = self.data
        w = self.width
        for yy in range(y0, y1):
            srow = (yy - y) * sw
            drow = yy * w
            for xx in range(x0, x1):
                si = (srow + (xx - x)) * 4
                a = data[si + 3]
                if a == 0:
                    continue
                di = (drow + xx) * 3
                if a == 255 and opacity >= 1.0:
                    dst[di] = data[si]
                    dst[di + 1] = data[si + 1]
                    dst[di + 2] = data[si + 2]
                else:
                    af = (a / 255.0) * opacity
                    ia = 1.0 - af
                    dst[di] = int(data[si] * af + dst[di] * ia)
                    dst[di + 1] = int(data[si + 1] * af + dst[di + 1] * ia)
                    dst[di + 2] = int(data[si + 2] * af + dst[di + 2] * ia)

    def blit_rows(self, rowsprite, x, y):
        """Blit an opaque :class:`RowSprite` at top-left (*x*, *y*).

        Each row is a pre-rendered RGB byte string copied with a single
        slice assignment - the fastest way to stamp a detailed opaque
        sprite (e.g. a shaded planet) into the frame.
        """
        w = self.width
        for i, (xoff, row) in enumerate(rowsprite.rows):
            yy = y + i
            if yy < 0 or yy >= self.height:
                continue
            sx = x + xoff
            n = len(row) // 3
            if sx < 0:
                row = row[-sx * 3:]
                n += sx
                sx = 0
            if sx + n > w:
                row = row[:(w - sx) * 3]
                n = w - sx
            if n <= 0:
                continue
            o = (yy * w + sx) * 3
            self.data[o:o + n * 3] = row

    # -- output -------------------------------------------------------------

    def to_png_bytes(self):
        return encode_png(self.width, self.height, self.data)

    def save_png(self, path):
        write_png(path, self.width, self.height, self.data)


# ---------------------------------------------------------------------------
# Sprites
# ---------------------------------------------------------------------------

class Sprite:
    """An RGBA image used as a stamp (glow, moon, soft shapes...).

    ``data`` is a bytes object of width*height*4.  Build sprites once and
    reuse them across frames - per-frame cost is only the blit.
    """

    def __init__(self, width, height, data):
        if len(data) != width * height * 4:
            raise ValueError("sprite data size mismatch")
        self.width = width
        self.height = height
        self.data = bytes(data)

    @classmethod
    def from_function(cls, width, height, fn):
        """Build a sprite by calling fn(x, y) -> (r, g, b, a) per pixel."""
        buf = bytearray(width * height * 4)
        i = 0
        for y in range(height):
            for x in range(width):
                r, g, b, a = fn(x, y)
                buf[i] = r
                buf[i + 1] = g
                buf[i + 2] = b
                buf[i + 3] = a
                i += 4
        return cls(width, height, buf)

    @classmethod
    def radial_glow(cls, size, color, power=2.0):
        """A soft radial glow: full color/alpha at center, fading out."""
        c = size / 2.0
        r, g, b = color

        def fn(x, y):
            d = math.hypot(x - c + 0.5, y - c + 0.5) / c
            a = max(0.0, 1.0 - d) ** power
            return (r, g, b, int(255 * a))

        return cls.from_function(size, size, fn)

    @classmethod
    def disc(cls, diameter, fn):
        """A filled disc sprite; fn(nx, ny) -> (r, g, b) gets normalized
        coordinates in [-1, 1]; pixels outside the disc are transparent.
        Useful for shaded spheres (planets, moons)."""
        c = diameter / 2.0

        def px(x, y):
            nx = (x - c + 0.5) / c
            ny = (y - c + 0.5) / c
            if nx * nx + ny * ny > 1.0:
                return (0, 0, 0, 0)
            r, g, b = fn(nx, ny)
            return (r, g, b, 255)

        return cls.from_function(diameter, diameter, px)

    def scaled(self, factor):
        """Nearest-neighbor scaled copy of this sprite."""
        if factor == 1.0:
            return self
        nw = max(1, int(round(self.width * factor)))
        nh = max(1, int(round(self.height * factor)))
        src = self.data
        sw = self.width
        buf = bytearray(nw * nh * 4)
        for yy in range(nh):
            sy = min(self.height - 1, int(yy / factor))
            for xx in range(nw):
                sx = min(sw - 1, int(xx / factor))
                si = (sy * sw + sx) * 4
                di = (yy * nw + xx) * 4
                buf[di:di + 4] = src[si:si + 4]
        return Sprite(nw, nh, buf)


class RowSprite:
    """An opaque sprite stored as pre-rendered RGB rows.

    ``rows`` is a list of (x_offset, row_rgb_bytes) - one per scanline,
    covering only the non-empty part of that row.  Built once, stamped per
    frame with :meth:`Canvas.blit_rows` at memcpy-like speed.
    """

    def __init__(self, width, height, rows):
        self.width = width
        self.height = height
        self.rows = rows

    @classmethod
    def from_function(cls, width, height, fn):
        """Build from fn(x, y) -> (r, g, b) or None for transparent pixels."""
        rows = []
        for y in range(height):
            start = None
            buf = bytearray()
            for x in range(width):
                px = fn(x, y)
                if px is None:
                    if start is not None:
                        break  # rows are single contiguous runs
                    continue
                if start is None:
                    start = x
                buf += bytes(px)
            rows.append((start if start is not None else 0, bytes(buf)))
        return cls(width, height, rows)


# ---------------------------------------------------------------------------
# Elements
# ---------------------------------------------------------------------------

class SpriteElement:
    """An element that stamps a sprite with keyframed position/scale/opacity.

    ``x``, ``y``, ``scale`` and ``opacity`` each accept a plain number or a
    :class:`Keyframes`.  Position refers to the sprite's anchor point
    (default: its center).
    """

    def __init__(self, sprite, x=0.0, y=0.0, scale=1.0, opacity=1.0,
                 anchor=(0.5, 0.5)):
        self.sprite = sprite
        self.x = _as_keyframes(x)
        self.y = _as_keyframes(y)
        self.scale = _as_keyframes(scale)
        self.opacity = _as_keyframes(opacity)
        self.anchor = anchor
        self._scaled_cache = {}

    def _sprite_at_scale(self, s):
        key = round(s, 2)
        if key not in self._scaled_cache:
            self._scaled_cache[key] = self.sprite.scaled(key)
        return self._scaled_cache[key]

    def draw(self, canvas, t):
        o = self.opacity.value(t)
        if o <= 0.0:
            return
        spr = self._sprite_at_scale(self.scale.value(t))
        px = self.x.value(t) - self.anchor[0] * spr.width
        py = self.y.value(t) - self.anchor[1] * spr.height
        canvas.blit_alpha(spr, int(round(px)), int(round(py)), o)


# ---------------------------------------------------------------------------
# Scene
# ---------------------------------------------------------------------------

class Scene:
    """A scene: size, duration, a background and an ordered list of elements.

    ``background`` may be:
      * an (r, g, b) tuple - solid fill,
      * a (top, bottom) pair of colors - vertical gradient,
      * a callable ``fn(canvas, t)`` for full control.

    Elements are drawn in the order added.  An element is any object with
    ``draw(canvas, t)`` or any plain callable ``fn(canvas, t)``.
    """

    def __init__(self, width, height, duration, fps=25, background=(0, 0, 0)):
        self.width = width
        self.height = height
        self.duration = float(duration)
        self.fps = fps
        self.background = background
        self.elements = []

    def add(self, element):
        """Append an element (drawn after all previously added ones)."""
        self.elements.append(element)
        return element

    def render_frame(self, t):
        """Render the frame at time *t* and return it as a :class:`Canvas`."""
        canvas = Canvas(self.width, self.height)
        bg = self.background
        if callable(bg):
            bg(canvas, t)
        elif isinstance(bg, tuple) and len(bg) == 2 and isinstance(bg[0], tuple):
            canvas.fill_vertical_gradient(bg[0], bg[1])
        else:
            canvas.fill(bg)
        for el in self.elements:
            draw = getattr(el, "draw", None)
            if draw is not None:
                draw(canvas, t)
            else:
                el(canvas, t)
        return canvas

    def render_preview(self, path, t=None):
        """Render one frame (default: mid-scene) to a PNG file."""
        if t is None:
            t = self.duration / 2.0
        self.render_frame(t).save_png(path)

    def render_frames(self, directory):
        """Render all frames as PNGs into *directory*; returns frame count."""
        os.makedirs(directory, exist_ok=True)
        n = int(round(self.duration * self.fps))
        for i in range(n):
            frame = self.render_frame(i / self.fps)
            frame.save_png(os.path.join(directory, "frame_%04d.png" % i))
        return n

    def render_mp4(self, path, keep_frames=False):
        """Render the scene to an MP4 (25 fps by default) via ffmpeg.

        Frames are rendered into a temporary directory and stitched with
        libx264/yuv420p.  Raises RuntimeError if ffmpeg is not on PATH
        (the rendered frames are kept and their location is reported).
        """
        tmp = tempfile.mkdtemp(prefix="codefilm_")
        n = self.render_frames(tmp)
        ffmpeg = shutil.which("ffmpeg")
        if ffmpeg is None:
            raise RuntimeError(
                "ffmpeg not found on PATH; %d frames were rendered to %s"
                % (n, tmp))
        cmd = [ffmpeg, "-y", "-framerate", str(self.fps),
               "-i", os.path.join(tmp, "frame_%04d.png"),
               "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18",
               "-movflags", "+faststart", path]
        subprocess.run(cmd, check=True, capture_output=True)
        if not keep_frames:
            shutil.rmtree(tmp, ignore_errors=True)
        return path
