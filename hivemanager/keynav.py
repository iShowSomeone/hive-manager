# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Keyboard navigation over the lattice (port of keynav.js). Pure functions on "cells" that have lattice positions
# `tx` / `ty`.

import math

LEAP_STEPS = 4   # Ctrl / Shift + arrow
PAGE_STEPS = 6   # PageUp / PageDown


def nearest_to(cells, x, y):
    """The cell closest to the lattice point (x, y), or None."""
    best = None
    bd = math.inf
    for c in cells:
        d = (c.tx - x) ** 2 + (c.ty - y) ** 2
        if d < bd:
            bd = d
            best = c
    return best


def step_from(cells, cur, dx, dy):
    """
    The neighbour of `cur` in direction (dx, dy) (each -1, 0 or 1), or None at the edge of the lattice. Cells must lie
    ahead of `cur` along the direction; the ones that stay close to the line win, which is what makes Up/Down on a
    honeycomb (and Left/Right zig-zagging across it) feel natural.
    """
    length = math.hypot(dx, dy) or 1.0
    ux = dx / length
    uy = dy / length
    best = None
    bc = math.inf
    for c in cells:
        if c is cur:
            continue
        vx = c.tx - cur.tx
        vy = c.ty - cur.ty
        along = vx * ux + vy * uy
        if along <= 1:
            continue
        cost = along + 1.5 * abs(vx * uy - vy * ux)
        if cost < bc:
            bc = cost
            best = c
    return best


def leap_from(cells, cur, dx, dy, steps):
    """Repeat step_from() up to `steps` times; stops early at the edge. Returns the last cell reached or None."""
    at = cur
    moved = None
    for _ in range(steps):
        nxt = step_from(cells, at, dx, dy)
        if nxt is None:
            break
        at = nxt
        moved = nxt
    return moved


def cycle(items, cur, direction):
    """Next (direction = 1) or previous (-1) entry of `items`, wrapping. With no current item: first / last."""
    n = len(items)
    if n == 0:
        return None
    try:
        i = items.index(cur)
    except ValueError:
        return items[0] if direction >= 0 else items[n - 1]
    return items[(i + direction) % n]
