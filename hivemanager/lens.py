# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Pure maths with no GTK / Cairo imports (so it is unit-tested against the original JavaScript).

from functools import lru_cache
import math
import re


def project(vx, vy, r0, smin):
    """
    The fisheye of Hive Launcher's _tick(): a lattice offset (vx, vy) from the view centre becomes a screen offset
    k * (vx, vy) and a local tile scale s. Returns (k, s, d).
        s  = smin + (1 - smin) / (1 + (d / r0)^2)
        dm = smin * d + (1 - smin) * r0 * atan(d / r0)      (the integral of s, so tiles stay tightly packed)
    """
    d = math.hypot(vx, vy)
    s = smin + (1 - smin) / (1 + (d / r0) ** 2)
    dm = smin * d + (1 - smin) * r0 * math.atan(d / r0)
    k = dm / d if d > 0.001 else 1.0
    return k, s, d


def spiral_count(layout, ring):
    """How many cells build_spiral(layout, ring) yields."""
    if layout == 'grid':
        lim = (ring + 0.35) ** 2
        return sum(1 for q in range(-ring, ring + 1) for r in range(-ring, ring + 1) if q * q + r * r <= lim)
    return 3 * ring * (ring + 1) + 1


def choose_rings(layout, count):
    """The smallest ring radius whose lattice holds `count` cells (the launcher capped this at 9; Hive Manager does not)."""
    if layout == 'grid':
        ring = max(1, int(math.sqrt(max(1, count) / math.pi)) - 1)
    else:
        ring = max(1, int((-3 + math.sqrt(9 + 12 * (max(1, count) - 1))) / 6) - 1)
    while spiral_count(layout, ring) < count:
        ring += 1
    return ring


def rank_match(name_cf, query_cf):
    """Search rank of a case-folded name: 0 = prefix, 1 = starts a word, 2 = substring, None = no match."""
    if not query_cf:
        return None
    if name_cf.startswith(query_cf):
        return 0
    start = name_cf.find(query_cf)
    if start < 0:
        return None
    while start >= 0:
        if not name_cf[start - 1].isalnum():
            return 1
        start = name_cf.find(query_cf, start + 1)
    return 2


_DIGITS = re.compile(r'(\d+)')


@lru_cache(maxsize=60000)
def natural_key(text):
    """Sort key: 'file2' < 'file10'. Split parts alternate str / digits, so the list entries always compare.
    Cached: a refresh sorts the same names again and again (the returned list must never be mutated)."""
    return [int(t) if i % 2 else t for i, t in enumerate(_DIGITS.split(text.casefold()))]
