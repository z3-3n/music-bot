"""خريطة العالم: تنولد من «بذرة» العالم (محفوظة بالقاعدة) ← نفس الخريطة دايماً، حتى بعد الريستارت.

رموز المربعات:
  g سهول  f غابة  F أرض خصبة  m جبال  w ماء  n أرض الحياد
  G عرق ذهب  I منجم حديد  S محجر  E أحجار نادرة   (موارد طبيعية — مناطق توسع بالمراحل الجاية)
"""
from __future__ import annotations

import math
import random

from zina.kingdom import config as C

TERRAIN = {
    "g": "سهول", "f": "غابة", "F": "أرض خصبة", "m": "جبال", "w": "ماء", "n": "أرض الحياد",
    "G": "عرق ذهب", "I": "منجم حديد", "S": "محجر", "E": "أحجار نادرة",
}
SPAWNABLE = frozenset("gfF")
NODES = "GISE"


def _noise(rng: random.Random, w: int, h: int, cell: int) -> list[list[float]]:
    """ضوضاء ناعمة (value noise بتنعيم) — بدون مكتبات."""
    gw, gh = w // cell + 2, h // cell + 2
    grid = [[rng.random() for _ in range(gw)] for _ in range(gh)]
    out = [[0.0] * w for _ in range(h)]
    for y in range(h):
        gy, ty = divmod(y / cell, 1)
        gy = int(gy)
        sy = ty * ty * (3 - 2 * ty)
        for x in range(w):
            gx, tx = divmod(x / cell, 1)
            gx = int(gx)
            sx = tx * tx * (3 - 2 * tx)
            top = grid[gy][gx] * (1 - sx) + grid[gy][gx + 1] * sx
            bottom = grid[gy + 1][gx] * (1 - sx) + grid[gy + 1][gx + 1] * sx
            out[y][x] = top * (1 - sy) + bottom * sy
    return out


def generate(seed: int, w: int = C.WORLD_W, h: int = C.WORLD_H) -> str:
    rng = random.Random(seed)
    big, small, wet = _noise(rng, w, h, 16), _noise(rng, w, h, 6), _noise(rng, w, h, 12)
    cx, cy = (w - 1) / 2, (h - 1) / 2
    tiles = []
    for y in range(h):
        for x in range(w):
            if max(abs(x - cx), abs(y - cy)) <= C.NEUTRAL_RADIUS:
                tiles.append("n")
                continue
            edge = min(x, y, w - 1 - x, h - 1 - y) / 6             # البحر حول أطراف العالم
            elevation = big[y][x] * 0.7 + small[y][x] * 0.3 - max(0.0, 1 - edge) * 0.35
            if elevation < 0.3:
                tiles.append("w")
            elif elevation > 0.74:
                tiles.append("m")
            elif wet[y][x] > 0.62:
                tiles.append("f")
            elif wet[y][x] < 0.3:
                tiles.append("F")
            else:
                tiles.append("g")
    for i, tile in enumerate(tiles):                             # موارد طبيعية متفرقة على اليابسة
        if tile in "gfm" and rng.random() < 0.035:
            tiles[i] = ("S" if tile == "m" else rng.choice("GIE" if tile == "f" else "GIS"))
    return "".join(tiles)


def tile_at(terrain: str, x: int, y: int, w: int = C.WORLD_W) -> str:
    return terrain[y * w + x]


def distance(ax: int, ay: int, bx: int, by: int) -> int:
    return max(abs(ax - bx), abs(ay - by))


def spawn_problem(terrain: str, x, y, capitals, w: int = C.WORLD_W, h: int = C.WORLD_H) -> str | None:
    """None لو الموقع ينفع عاصمة، وإلا سبب الرفض."""
    if not isinstance(x, int) or not isinstance(y, int) or isinstance(x, bool) or isinstance(y, bool):
        return "bad_spot"
    if not (C.EDGE_MARGIN <= x < w - C.EDGE_MARGIN and C.EDGE_MARGIN <= y < h - C.EDGE_MARGIN):
        return "spot_edge"
    tile = tile_at(terrain, x, y, w)
    if tile == "n":
        return "spot_neutral"
    if tile not in SPAWNABLE:
        return "spot_terrain"
    if any(distance(x, y, ox, oy) < C.MIN_SPACING for ox, oy in capitals):
        return "spot_taken"
    return None


def suggest(terrain: str, capitals, rng: random.Random | None = None,
            w: int = C.WORLD_W, h: int = C.WORLD_H) -> tuple[int, int] | None:
    """موقع فاضي عشوائي (يفضّل اللي قريب من ممالك ثانية عشان ما يكون معزول تماماً)."""
    rng = rng or random.Random()
    taken = list(capitals)
    spots = [(x, y) for y in range(C.EDGE_MARGIN, h - C.EDGE_MARGIN)
             for x in range(C.EDGE_MARGIN, w - C.EDGE_MARGIN)
             if spawn_problem(terrain, x, y, taken, w, h) is None]
    if not spots:
        return None
    rng.shuffle(spots)
    if taken:
        spots.sort(key=lambda s: min(distance(s[0], s[1], ox, oy) for ox, oy in taken))
        return spots[rng.randrange(min(len(spots), 40))]
    cx, cy = w / 2, h / 2
    spots.sort(key=lambda s: abs(math.hypot(s[0] - cx, s[1] - cy) - C.NEUTRAL_RADIUS * 2.2))
    return spots[rng.randrange(min(len(spots), 40))]


def territory_radius(castle_level: int) -> int:
    """نصف قطر أرض المملكة حول عاصمتها حسب مستوى القلعة (رسم الحدود بالخريطة)."""
    radius = C.TERRITORY_RADIUS
    for level, r in C.TERRITORY_GROWTH:
        if castle_level >= level:
            radius = r
    return radius

