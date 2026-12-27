# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Tile sprite cache. Python is too slow to run ~30 Cairo calls per tile per frame, so each distinct tile look
# (kind, hover level, selected, border hue) is drawn ONCE into an ImageSurface and the canvas just paints it scaled -
# one call per tile per frame. Same idea as the launcher's glass atlas, without the glass.

from collections import OrderedDict
import math

import cairo

from . import shapes as S
from .filetypes import BASE_KIND, kind_color

HOVER_LEVELS = 3        # hover is bucketed into 0..HOVER_LEVELS sprites
HUE_BUCKETS = 12        # only used by the 'rainbow' border mode


def make_surface(width, height, scale):
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(math.ceil(width * scale)), int(math.ceil(height * scale)))
    surface.set_device_scale(scale, scale)
    return surface


def tile_colors(kind, hover=0.0):
    """(body, border colour, glyph, ink) for a file kind under the current palette / preset."""
    cfg = S.cfg
    pal = cfg.palette
    raw = kind.partition('+')[0]
    kind = BASE_KIND.get(raw, raw)
    base = kind_color(raw, pal['accent'])
    if kind not in ('folder', 'home', 'place', 'bookmark'):
        base = S.mix(pal['accent'], base, cfg.KIND_STRENGTH)
    surface = cfg.TILE_COLOR or pal['surface']
    body = S.mix(surface, base, 0.30 * cfg.KIND_STRENGTH if kind not in ('folder', 'home', 'place', 'bookmark') else 0.30)
    glyph = S.mix(base, [1, 1, 1], 0.22) if pal['dark'] else S.mix(base, [0, 0, 0], 0.15)
    if cfg.TINT_MODE == 'accent':
        glyph = S.mix(glyph, pal['accent'], cfg.TINT_STRENGTH)
    elif cfg.TINT_MODE == 'custom' and cfg.TINT_COLOR:
        glyph = S.mix(glyph, cfg.TINT_COLOR, cfg.TINT_STRENGTH)
    ink = S.mix(body, [0, 0, 0], 0.55)
    if cfg.HOVER_FX == 'invert' and hover > 0:
        glyph = S.mix(glyph, ink, hover)
    return body, base, glyph, ink


def render_sprite(kind, hover_level, selected, hue_bucket, scale):
    """Sprite for `kind` (a file / place kind, 'logo-up', 'logo-home' or 'empty'), BOX x BOX logical pixels."""
    from .icons import draw_icon
    box = S.cfg.BOX
    hover = min(1.0, hover_level / HOVER_LEVELS)
    peek = S.cfg.FOLDER_PEEK
    if hover_level > HOVER_LEVELS:
        openness = 1.0
    else:
        openness = peek * hover if peek > 0 else 0.0
    surface = make_surface(box, box, scale)
    ctx = cairo.Context(surface)
    if kind == 'empty':
        S.draw_empty_tile(ctx, box, box)
        return surface
    if kind.startswith('logo'):
        S.draw_logo_tile(ctx, box, box, hover, selected)
        pal = S.cfg.palette
        glyph = pal['accent'] if S.cfg.CENTER_STYLE == 'outline' else pal['accent_fg']
        draw_icon(ctx, 'up' if kind == 'logo-up' else 'hive', box / 2, S.cfg.ICON_CY, S.cfg.ICON,
                  glyph, S.mix(pal['accent'], [0, 0, 0], 0.4))
        return surface
    body, base, glyph, ink = tile_colors(kind, hover)
    hue = (hue_bucket + 0.5) / HUE_BUCKETS
    S.draw_tile(ctx, box, box, body, base, hover, selected, hue)
    draw_icon(ctx, kind, box / 2, S.cfg.ICON_CY, S.cfg.ICON, glyph, ink, openness)
    return surface


def _surface_bytes(surface):
    try:
        return surface.get_width() * surface.get_height() * 4
    except Exception:
        return 0


class SpriteCache:
    """Tile sprites, least-recently-used first out. The budget (MB) follows the resource profile (resources.PLANS['sprite_mb']);
    a view needs only the sprites on screen, anything else is cheap to draw again."""

    def __init__(self, budget_mb=None):
        self._items = OrderedDict()
        self._scale = 2
        self._bytes = 0
        self._budget = int((budget_mb or self._profile_budget()) * 1024 * 1024)

    @staticmethod
    def _profile_budget():
        try:
            from . import resources, runtime
            return resources.plan(getattr(runtime, 'options', None)).get('sprite_mb', 24)
        except Exception:
            return 24

    def reset(self, scale):
        self._items = OrderedDict()
        self._bytes = 0
        self._scale = scale
        self._budget = int(self._profile_budget() * 1024 * 1024)

    def __len__(self):
        return len(self._items)

    def clear(self):
        """Drop every sprite (memory release); they are drawn again when needed."""
        self._items = OrderedDict()
        self._bytes = 0

    def get(self, kind, hover_level, selected, hue_bucket=0):
        key = (kind, hover_level, selected, hue_bucket)
        sprite = self._items.get(key)
        if sprite is not None:
            self._items.move_to_end(key)
            return sprite
        sprite = render_sprite(kind, hover_level, selected, hue_bucket, self._scale)
        self._items[key] = sprite
        self._bytes += _surface_bytes(sprite)
        while self._bytes > self._budget and len(self._items) > 24:        # never fewer than a screenful of distinct looks
            _old_key, old = self._items.popitem(last=False)
            self._bytes -= _surface_bytes(old)
        return sprite


def compose_thumb(source, scale):
    """A thumbnail (cairo surface) cover-fitted into the tile outline, with a dark scrim at the bottom for the caption."""
    box = S.cfg.BOX
    surface = make_surface(box, box, scale)
    ctx = cairo.Context(surface)
    radius = S.cfg.HEX_R - max(1.5, S.cfg.BORDER_W) - 0.5
    S.shape_path(ctx, S.cfg.SHAPE, box / 2, box / 2, radius)
    ctx.clip()
    width, height = source.get_width(), source.get_height()
    zoom = max(2 * radius / max(1, width), 2 * radius / max(1, height))
    ctx.save()
    ctx.translate(box / 2 - width * zoom / 2, box / 2 - height * zoom / 2)
    ctx.scale(zoom, zoom)
    ctx.set_source_surface(source, 0, 0)
    ctx.paint()
    ctx.restore()
    ctx.set_source(S.gradient('linear', [0, box / 2 + radius * 0.1, 0, box / 2 + radius], [[0, [0, 0, 0], 0.0], [1, [0, 0, 0], 0.75]]))
    ctx.rectangle(0, 0, box, box)
    ctx.fill()
    return surface
