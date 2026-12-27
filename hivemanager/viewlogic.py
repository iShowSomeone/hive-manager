# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The arithmetic behind the Grid view (Nautilus-style icon grid) and the Miller Columns view, kept free of GTK so it is unit-tested:
# tile sizes per zoom level, arrow-key movement on a grid, the chain of folders shown as columns, and which columns can be re-used
# when the location changes by one level.

import os

GRID_ZOOMS = ('small', 'medium', 'large', 'huge')
GRID_ICON_PX = {'small': 48, 'medium': 64, 'large': 96, 'huge': 128}
MILLER_MIN_W, MILLER_MAX_W, MILLER_DEFAULT_W = 160, 480, 240
VIEW_ORDER = ('list', 'grid', 'columns', 'hive')


GRID_SPACING = {'tight': (-10, -6), 'normal': (0, 0), 'roomy': (18, 12)}


def grid_metrics(zoom, spacing='normal', name_lines='auto'):
    """(icon px, tile width, tile height, caption lines) of a grid tile; unknown names mean 'medium' / 'normal' / 'auto'.
    `spacing` widens or narrows the tile around the picture; `name_lines` 1-3 overrides how many lines a name may take."""
    zoom = zoom if zoom in GRID_ICON_PX else 'medium'
    icon = GRID_ICON_PX[zoom]
    lines = 2 if icon < 96 else 3
    if str(name_lines) in ('1', '2', '3'):
        lines = int(name_lines)
    extra_w, extra_h = GRID_SPACING.get(spacing, (0, 0))
    width = max(84, icon + 36 + extra_w)
    height = icon + 16 + lines * 17 + 10 + extra_h
    return icon, width, height, lines


GRID_COLUMN_CEILING = 96
GRID_COLUMN_START = 8           # until the width is known


def column_cap(width, tile_width):
    """The `max-columns` to give a Gtk.GridView: the number of tiles that fit in `width` (a cell is never narrower than the tile, so this never limits the layout).
    It must not be a big fixed number: GTK realises about 32 rows of `max-columns` tiles before it shows anything, so a cap of 96
    meant ~3000 tiles built and filled on the main thread (an 18 s freeze on a 6000-file folder) while ~12 are ever visible."""
    if not width or width <= 0:
        return GRID_COLUMN_START
    return max(2, min(GRID_COLUMN_CEILING, int(width // max(1, tile_width))))


def cycle_zoom(zoom, direction):
    """The neighbouring zoom level (direction +1 bigger, -1 smaller, 0 back to 'medium'); stays at the ends."""
    if direction == 0:
        return 'medium'
    index = GRID_ZOOMS.index(zoom) if zoom in GRID_ZOOMS else 1
    return GRID_ZOOMS[max(0, min(len(GRID_ZOOMS) - 1, index + (1 if direction > 0 else -1)))]


def columns_from_rows(placed):
    """How many tiles share a row, from [(y, ...)] of the tiles that are on screen: the most crowded row (a partly filled last row is
    never the widest). 1 when nothing is known."""
    counts = {}
    for item in placed:
        key = int(round(item[0] / 4.0))                       # tiles of one row differ by sub-pixel amounts at most
        counts[key] = counts.get(key, 0) + 1
    return max(counts.values()) if counts else 1


def grid_move(current, key, columns, count, page_rows=4):
    """Target index after an arrow / page / home / end key on a grid of `count` tiles with `columns` per row.
    `current` None (nothing focused yet) starts at the first tile for forward keys and the last for backward ones."""
    if count <= 0:
        return None
    last = count - 1
    columns = max(1, int(columns))
    if current is None:
        return last if key in ('up', 'left', 'end', 'pageup') else 0
    current = max(0, min(last, current))
    if key == 'left':
        return max(0, current - 1)
    if key == 'right':
        return min(last, current + 1)
    if key == 'up':
        return current - columns if current - columns >= 0 else current
    if key == 'down':
        if current + columns <= last:
            return current + columns
        return last if current // columns < last // columns else current       # short last row: land on its final tile
    if key == 'pageup':
        return max(current % columns, current - columns * max(1, page_rows)) if current >= columns else current
    if key == 'pagedown':
        return min(last, current + columns * max(1, page_rows))
    if key == 'home':
        return 0
    if key == 'end':
        return last
    return current


def miller_chain(location):
    """['/', '/home', '/home/me', ...] up to and including `location`; [] for anything that is not an absolute folder path."""
    if not location or not os.path.isabs(location):
        return []
    parts = [p for p in os.path.normpath(location).split(os.sep) if p]
    chain, built = ['/'], ''
    for part in parts:
        built += '/' + part
        chain.append(built)
    return chain


def reusable_prefix(old, new):
    """How many leading columns of `old` can stay when the chain becomes `new` (identical paths, in order)."""
    count = 0
    for before, after in zip(old, new):
        if before != after:
            break
        count += 1
    return count


def clamp_miller_width(value):
    try:
        return max(MILLER_MIN_W, min(MILLER_MAX_W, int(value)))
    except (TypeError, ValueError):
        return MILLER_DEFAULT_W


def filter_entries(entries, query, enabled=True):
    """The type-to-search filter every list-like view applies: entries matching `query`, best match first (all entries when off)."""
    if not query or not enabled:
        return list(entries)
    from . import lens
    needle = query.casefold()
    ranked = []
    for index, entry in enumerate(entries):
        rank = lens.rank_match(entry.name_cf, needle)
        if rank is not None:
            ranked.append((rank, index))
    ranked.sort()
    return [entries[index] for _rank, index in ranked]


LIST_ICON_PX = {'small': 16, 'medium': 24, 'large': 32, 'huge': 48}
GRID_CAPTIONS = ('none', 'size', 'modified', 'type')


def list_icon_px(options, auto_px):
    """Icon size of the List and Columns views: the option `list_icon_size` (small 16 / medium 24 / large 32 / huge 48 px) or, for 'auto',
    what the row density gives (`auto_px`)."""
    return LIST_ICON_PX.get(options.get('list_icon_size', 'auto'), auto_px)


def list_row_px(options, auto_row, icon_px):
    """Row height that still fits the icon."""
    return max(auto_row, icon_px + 10)


MILLER_GRIP_W = 6


def miller_columns_before(grip_left, column_width, grip_width=MILLER_GRIP_W):
    """How many equal columns (each with its handle) lie up to and including the handle whose left edge is `grip_left` in the strip."""
    unit = max(1, column_width + grip_width)
    return max(1, int(round((grip_left + grip_width) / unit)))


def miller_drag_width(start, moved, count=1):
    """New column width while dragging a handle: all `count` columns before it grow together, so the handle follows the pointer."""
    return clamp_miller_width(start + moved / max(1, int(count)))


def slide_offset(old_position, new_position, columns, cell_w, cell_h, old_scroll=0.0, new_scroll=0.0):
    """(dx, dy) a row / tile must be drawn displaced by so it starts where it WAS (position `old_position` in the previous result) and glides
    to `new_position`. `columns` = tiles per row (1 in a list); cells are cell_w x cell_h; the scroll offsets compensate a view that scrolled."""
    columns = max(1, int(columns))
    old_col, old_row = old_position % columns, old_position // columns
    new_col, new_row = new_position % columns, new_position // columns
    return ((old_col - new_col) * cell_w, (old_row - new_row) * cell_h - (old_scroll - new_scroll))
