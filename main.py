#!/usr/bin/env python3
"""One Egg, One Legendary Breakfast.

Renders a top-down photograph-style illustration of the dish and writes it
to <output>/entry.png: one egg, whipped into a cloud and baked over a
pantry shakshuka of tomato, pepper and onion, with toast soldiers for
dipping. Pure Python standard library, no network, fully deterministic.
"""

import math
import os
import struct
import zlib

W = 1024
H = 1024


# --------------------------------------------------------------------------
# Deterministic pseudo-random numbers (fixed seed LCG, no time, no os.urandom)
# --------------------------------------------------------------------------
class Rng:
    def __init__(self, seed=20261205):
        self.s = seed

    def next(self):
        self.s = (1103515245 * self.s + 12345) & 0x7FFFFFFF
        return self.s

    def uniform(self, lo, hi):
        return lo + (self.next() / 0x7FFFFFFF) * (hi - lo)

    def randint(self, lo, hi):
        return lo + self.next() % (hi - lo + 1)


# --------------------------------------------------------------------------
# Raster canvas: rows of RGB bytes, drawn with scanline fills (fast enough
# in pure Python because whole spans are assigned at once).
# --------------------------------------------------------------------------
class Img:
    def __init__(self, w, h, color=(0, 0, 0)):
        self.w = w
        self.h = h
        row = bytes(color) * w
        self.px = [bytearray(row) for _ in range(h)]

    def _clip_x(self, x0, x1):
        return max(0, x0), min(self.w, x1)

    def hline(self, y, x0, x1, color):
        if y < 0 or y >= self.h:
            return
        a, b = self._clip_x(x0, x1)
        if b <= a:
            return
        self.px[y][a * 3:b * 3] = bytes(color) * (b - a)

    def rect(self, x0, y0, x1, y1, color):
        for y in range(max(0, y0), min(self.h, y1)):
            self.hline(y, x0, x1, color)

    def vgrad_rect(self, x0, y0, x1, y1, top, bottom):
        """Vertical gradient rectangle, colour interpolated per row."""
        for y in range(max(0, y0), min(self.h, y1)):
            t = (y - y0) / max(1, (y1 - y0 - 1))
            c = tuple(round(top[i] + (bottom[i] - top[i]) * t) for i in range(3))
            self.hline(y, x0, x1, c)

    def circle(self, cx, cy, r, color):
        for y in range(max(0, cy - r), min(self.h, cy + r + 1)):
            dy = y - cy
            dx = int(math.sqrt(max(0, r * r - dy * dy)))
            self.hline(y, cx - dx, cx + dx + 1, color)

    def circle_vgrad(self, cx, cy, r, top, bottom):
        """Filled circle whose colour varies from `top` at the top row to
        `bottom` at the bottom row (a cheap radial-ish gloss)."""
        for y in range(max(0, cy - r), min(self.h, cy + r + 1)):
            dy = y - cy
            dx = int(math.sqrt(max(0, r * r - dy * dy)))
            t = (y - (cy - r)) / max(1, 2 * r)
            c = tuple(round(top[i] + (bottom[i] - top[i]) * t) for i in range(3))
            self.hline(y, cx - dx, cx + dx + 1, c)

    def ring(self, cx, cy, r0, r1, color):
        for y in range(max(0, cy - r1), min(self.h, cy + r1 + 1)):
            dy = y - cy
            d1 = int(math.sqrt(max(0, r1 * r1 - dy * dy)))
            d0 = int(math.sqrt(max(0, r0 * r0 - dy * dy))) if abs(dy) < r0 else 0
            self.hline(y, cx - d1, cx - d0, color)
            self.hline(y, cx + d0, cx + d1 + 1, color)

    def ellipse(self, cx, cy, rx, ry, color):
        for y in range(max(0, cy - ry), min(self.h, cy + ry + 1)):
            dy = (y - cy) / ry
            dx = int(rx * math.sqrt(max(0.0, 1.0 - dy * dy)))
            self.hline(y, cx - dx, cx + dx + 1, color)

    def blend_px(self, x, y, color, alpha):
        """Alpha-blend one pixel (alpha 0..1)."""
        if 0 <= x < self.w and 0 <= y < self.h:
            row = self.px[y]
            i = x * 3
            for k in range(3):
                row[i + k] = round(row[i + k] * (1 - alpha) + color[k] * alpha)

    def blob(self, cx, cy, r, color, alpha=1.0):
        """Soft-edged blob: solid core, one blended rim row band."""
        self.circle(cx, cy, r, color)
        if alpha < 1.0:
            for y in range(max(0, cy - r - 1), min(self.h, cy + r + 2)):
                dy = y - cy
                dx = int(math.sqrt(max(0, (r + 1) * (r + 1) - dy * dy)))
                for x in (cx - dx, cx + dx):
                    self.blend_px(x, y, color, alpha * 0.5)

    def rotated_rect(self, cx, cy, w, h, angle_deg, color, edge=None):
        """Filled rotated rectangle (degrees, clockwise positive)."""
        a = math.radians(angle_deg)
        ca, sa = math.cos(a), math.sin(a)
        hw, hh = w / 2.0, h / 2.0
        xs = []
        ys = []
        for sx, sy in ((-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)):
            xs.append(cx + sx * ca - sy * sa)
            ys.append(cy + sx * sa + sy * ca)
        y0, y1 = int(min(ys)), int(max(ys)) + 1
        for y in range(max(0, y0), min(self.h, y1)):
            # intersect scanline with the four edges
            inter = []
            for i in range(4):
                x1, y1v = xs[i], ys[i]
                x2, y2v = xs[(i + 1) % 4], ys[(i + 1) % 4]
                if (y1v <= y < y2v) or (y2v <= y < y1v):
                    t = (y - y1v) / (y2v - y1v)
                    inter.append(x1 + t * (x2 - x1))
            if len(inter) >= 2:
                self.hline(y, int(min(inter)), int(max(inter)) + 1, color)
        if edge is not None:
            # thin crust outline: redraw the four edges as short hlines
            for i in range(4):
                x1, y1v = xs[i], ys[i]
                x2, y2v = xs[(i + 1) % 4], ys[(i + 1) % 4]
                steps = int(max(abs(x2 - x1), abs(y2v - y1v))) + 1
                for s in range(steps + 1):
                    t = s / steps
                    self.blend_px(round(x1 + t * (x2 - x1)),
                                  round(y1v + t * (y2v - y1v)), edge, 0.9)


# --------------------------------------------------------------------------
# Tiny 5x7 bitmap font (only the glyphs the caption needs)
# --------------------------------------------------------------------------
FONT = {
    "A": ("01110", "10001", "10001", "11111", "10001", "10001", "10001"),
    "C": ("01110", "10001", "10000", "10000", "10000", "10001", "01110"),
    "D": ("11100", "10010", "10001", "10001", "10001", "10010", "11100"),
    "E": ("11111", "10000", "10000", "11110", "10000", "10000", "11111"),
    "G": ("01110", "10001", "10000", "10111", "10001", "10001", "01110"),
    "H": ("10001", "10001", "10001", "11111", "10001", "10001", "10001"),
    "K": ("10001", "10010", "10100", "11000", "10100", "10010", "10001"),
    "L": ("10000", "10000", "10000", "10000", "10000", "10000", "11111"),
    "N": ("10001", "11001", "10101", "10011", "10001", "10001", "10001"),
    "O": ("01110", "10001", "10001", "10001", "10001", "10001", "01110"),
    "S": ("01111", "10000", "10000", "01110", "00001", "00001", "11110"),
    "U": ("10001", "10001", "10001", "10001", "10001", "10001", "01110"),
    " ": ("00000", "00000", "00000", "00000", "00000", "00000", "00000"),
    ".": ("00000", "00000", "00000", "00000", "00000", "01100", "01100"),
    "-": ("00000", "00000", "00000", "01110", "00000", "00000", "00000"),
}


def draw_text(img, text, cx, y, scale, color):
    """Centred one-line caption in the bitmap font."""
    gw = 6 * scale  # 5 px glyph + 1 px gap, scaled
    total = len(text) * gw - scale
    x = cx - total // 2
    for ch in text:
        glyph = FONT.get(ch, FONT[" "])
        for r, bits in enumerate(glyph):
            for c, bit in enumerate(bits):
                if bit == "1":
                    img.rect(x + c * scale, y + r * scale,
                             x + (c + 1) * scale, y + (r + 1) * scale, color)
        x += gw


# --------------------------------------------------------------------------
# The dish
# --------------------------------------------------------------------------
def render():
    rng = Rng()
    img = Img(W, H)

    # --- Wooden table: warm vertical gradient + plank seams + grain -----
    img.vgrad_rect(0, 0, W, H, (146, 96, 54), (104, 66, 34))
    for py in (170, 341, 512, 683, 854):
        img.rect(0, py, W, py + 3, (84, 52, 26))
        img.rect(0, py + 3, W, py + 4, (160, 110, 64))
    for _ in range(26):  # faint grain streaks
        gy = rng.randint(20, H - 20)
        gx = rng.randint(0, W - 300)
        gl = rng.randint(120, 300)
        img.rect(gx, gy, gx + gl, gy + 2, (120, 80, 44))

    # --- Linen napkin peeking out under the plate -----------------------
    img.rotated_rect(512, 540, 800, 800, 4, (122, 138, 104))
    img.rotated_rect(512, 540, 772, 772, 4, (138, 154, 118))

    # --- Plate shadow, then the plate ------------------------------------
    img.ellipse(518, 500, 386, 366, (96, 62, 32))
    img.circle(512, 480, 372, (232, 228, 220))          # plate body
    img.circle(512, 480, 352, (253, 251, 246))          # plate face
    img.ring(512, 480, 330, 352, (238, 234, 226))       # rim groove
    img.circle(512, 480, 318, (250, 248, 243))          # inner well

    # --- Shakshuka sauce --------------------------------------------------
    img.circle(512, 480, 296, (176, 62, 34))
    for _ in range(60):  # sauce texture: darker and lighter blobs
        a = rng.uniform(0, 2 * math.pi)
        d = rng.uniform(0, 275)
        bx = 512 + int(d * math.cos(a))
        by = 480 + int(d * math.sin(a))
        br = rng.randint(4, 18)
        shade = rng.randint(0, 2)
        col = ((158, 52, 28), (190, 78, 38), (204, 100, 46))[shade]
        img.circle(bx, by, br, col)
    # pepper and onion pieces in the sauce
    for _ in range(14):
        a = rng.uniform(0, 2 * math.pi)
        d = rng.uniform(60, 260)
        px = 512 + int(d * math.cos(a))
        py = 480 + int(d * math.sin(a))
        img.rotated_rect(px, py, rng.randint(22, 40), rng.randint(8, 14),
                         rng.randint(0, 179), (226, 122, 58))
    for _ in range(10):
        a = rng.uniform(0, 2 * math.pi)
        d = rng.uniform(60, 250)
        px = 512 + int(d * math.cos(a))
        py = 480 + int(d * math.sin(a))
        img.rotated_rect(px, py, rng.randint(18, 34), rng.randint(7, 11),
                         rng.randint(0, 179), (238, 214, 170))

    # --- Toast soldiers, leaning on the plate's right rim ----------------
    for (tx, ty, ang) in ((818, 330, -38), (846, 420, -24), (838, 512, -10)):
        img.rotated_rect(tx, ty, 150, 52, ang, (138, 90, 32))    # crust
        img.rotated_rect(tx, ty, 138, 40, ang, (217, 158, 62))   # crumb
        img.rotated_rect(tx, ty, 138, 40, ang, (228, 176, 84))   # crumb light

    # --- The cloud egg: one egg whipped into a fluffy white mound --------
    cx, cy = 512, 470
    for _ in range(46):  # fluffy puffs
        a = rng.uniform(0, 2 * math.pi)
        d = rng.uniform(0, 118)
        px = cx + int(d * math.cos(a))
        py = cy + int(d * math.sin(a) * 0.92)
        pr = rng.randint(26, 58)
        shade = rng.randint(0, 2)
        col = ((255, 255, 255), (247, 240, 228), (238, 228, 210))[shade]
        img.circle(px, py, pr, col)
    img.circle(cx, cy, 148, (255, 255, 255))  # tidy the mound's outline
    for _ in range(30):  # re-puff the edge so it reads as cloud, not disc
        a = rng.uniform(0, 2 * math.pi)
        px = cx + int(138 * math.cos(a))
        py = cy + int(128 * math.sin(a))
        img.circle(px, py, rng.randint(16, 30), (252, 248, 240))
    # golden yolk, glossy, set in the middle of the cloud
    img.circle_vgrad(cx, cy - 6, 74, (255, 196, 84), (232, 128, 12))
    img.circle(cx, cy - 6, 58, (247, 172, 44))
    img.ellipse(cx - 26, cy - 34, 26, 14, (255, 233, 168))  # gloss highlight
    img.ellipse(cx + 18, cy + 22, 12, 7, (255, 214, 120))

    # --- Garnish: herbs, feta, chilli flakes ------------------------------
    for _ in range(26):
        a = rng.uniform(0, 2 * math.pi)
        d = rng.uniform(150, 285)
        hx = 512 + int(d * math.cos(a))
        hy = 480 + int(d * math.sin(a))
        img.circle(hx, hy, rng.randint(3, 6), (46, 110, 52))
    for _ in range(8):
        a = rng.uniform(0, 2 * math.pi)
        d = rng.uniform(0, 120)
        hx = cx + int(d * math.cos(a))
        hy = cy + int(d * math.sin(a))
        img.circle(hx, hy, rng.randint(2, 4), (58, 128, 62))
    for _ in range(16):  # crumbled feta
        a = rng.uniform(0, 2 * math.pi)
        d = rng.uniform(160, 280)
        fx = 512 + int(d * math.cos(a))
        fy = 480 + int(d * math.sin(a))
        img.rect(fx - 4, fy - 4, fx + 4, fy + 4, (250, 246, 236))
    for _ in range(18):  # chilli flakes
        a = rng.uniform(0, 2 * math.pi)
        d = rng.uniform(150, 280)
        fx = 512 + int(d * math.cos(a))
        fy = 480 + int(d * math.sin(a))
        img.rect(fx - 3, fy - 2, fx + 3, fy + 2, (178, 32, 22))

    # --- Steam rising off the hot dish ------------------------------------
    for sx in (430, 512, 594):
        for y in range(90, 330):
            t = (y - 90) / 240.0
            wx = sx + int(16 * math.sin(y / 34.0 + sx))
            fade = 0.10 * (1 - t) + 0.02
            for dx in range(-5, 6):
                img.blend_px(wx + dx, y, (255, 250, 240), fade * (1 - abs(dx) / 6.0))

    # --- Caption: the idea, in plain words for the judge ------------------
    draw_text(img, "ONE EGG . CLOUD-EGG SHAKSHUKA", 512, 962, 3, (52, 34, 16))

    return img


# --------------------------------------------------------------------------
# PNG encoding (filter 0 rows, zlib level 9: byte-identical every run)
# --------------------------------------------------------------------------
def png_bytes(img):
    def chunk(kind, data):
        out = struct.pack(">I", len(data)) + kind + data
        return out + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", img.w, img.h, 8, 2, 0, 0, 0)
    raw = bytearray()
    for row in img.px:
        raw.append(0)
        raw += row
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
            + chunk(b"IEND", b""))


def main():
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")
    os.makedirs(out_dir, exist_ok=True)
    data = png_bytes(render())
    path = os.path.join(out_dir, "entry.png")
    with open(path, "wb") as f:
        f.write(data)
    print(f"wrote {path} ({len(data)} bytes, {W}x{H})")


if __name__ == "__main__":
    main()
