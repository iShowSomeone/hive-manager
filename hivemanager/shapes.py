# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Geometry, lattice maths, colour palettes and Cairo drawing for the Hive tiles. Python port of the Hive Launcher's
# shapes.js (without the liquid-glass / refraction code and the centre-tile widgets).
#
# `cfg` is a single mutable "current configuration" object: configure() fills it once at start-up and the drawing and
# hit-testing helpers below read from it (the same arrangement as `tileConfig` in the original).

import math
import re

import cairo

from . import surfaces
from .themes import THEMES

SQ3 = math.sqrt(3)
SQ2 = math.sqrt(2)
TAU = math.pi * 2
LABEL_H = 16          # caption height under the icon
SQUIRCLE_N = 5        # superellipse exponent: Apple-style continuous corners
AXIAL_DIRS = [(1, 0), (1, -1), (0, -1), (-1, 0), (-1, 1), (0, 1)]


def clamp(value, lower, upper):
    return max(lower, min(upper, value))


def clamp01(value):
    return clamp(value, 0.0, 1.0)


def jround(value):
    """JavaScript's Math.round (halves go up), not Python's banker's rounding."""
    return int(math.floor(value + 0.5))


def ease_out_back(progress):
    overshoot = 1.4
    scale = overshoot + 1
    return 1 + scale * (progress - 1) ** 3 + overshoot * (progress - 1) ** 2


# ============================================================================ colours
_HEX = re.compile(r'^#?([0-9a-f]{6})$', re.I)


def hex_to_rgb(hex_string):
    match = _HEX.match((hex_string or '').strip())
    if not match:
        return None
    packed = int(match.group(1), 16)
    return [(packed >> 16 & 255) / 255, (packed >> 8 & 255) / 255, (packed & 255) / 255]


def mix(start, end, amount):
    return [start[0] + (end[0] - start[0]) * amount,
            start[1] + (end[1] - start[1]) * amount,
            start[2] + (end[2] - start[2]) * amount]


def css_rgba(color, alpha=1.0):
    return f'rgba({jround(color[0] * 255)}, {jround(color[1] * 255)}, {jround(color[2] * 255)}, {alpha})'


def luminance(color):
    return 0.2126 * color[0] + 0.7152 * color[1] + 0.0722 * color[2]


def resolve_palette(theme_id, accent_override='', backdrop_override='', fg_override='', surface_override=''):
    theme = THEMES.get(theme_id) or THEMES['honey']
    accent = hex_to_rgb(accent_override) or hex_to_rgb(theme['accent'])
    accent_fg = hex_to_rgb(theme['accentFg'])
    if hex_to_rgb(accent_override):
        accent_fg = [0.05, 0.05, 0.07] if luminance(accent) > 0.5 else [1, 1, 1]
    backdrop = hex_to_rgb(backdrop_override) or [channel / 255 for channel in theme['backdrop']]
    dark = theme.get('dark', True) is not False
    if hex_to_rgb(backdrop_override):
        dark = luminance(backdrop) < 0.55
    fg = hex_to_rgb(fg_override) or hex_to_rgb(theme['fg'])
    surface = hex_to_rgb(surface_override) or hex_to_rgb(theme['surface'])
    if hex_to_rgb(backdrop_override) and dark != (theme.get('dark', True) is not False):
        # a backdrop of the opposite lightness than the theme: text and panels must flip too, or they would be unreadable
        if not hex_to_rgb(fg_override):
            fg = [0.93, 0.94, 0.97] if dark else [0.12, 0.14, 0.19]
        if not hex_to_rgb(surface_override):
            surface = mix(backdrop, [1, 1, 1], 0.07) if dark else [1.0, 1.0, 1.0]
    return {
        'id': '|'.join((theme_id, accent_override or '', backdrop_override or '', fg_override or '', surface_override or '')),
        'dark': dark, 'accent': accent, 'accent_fg': accent_fg, 'surface': surface, 'fg': fg, 'backdrop': backdrop,
    }


# ============================================================================ configuration
class TileConfig:
    def __init__(self):
        self.SIZE = 62.0          # lattice cell radius
        self.STEP = 62.0 * SQ3    # distance between neighbouring tile centres
        self.HEX_R = 57.0         # drawn tile radius (SIZE - gap)
        self.BOX = 148            # square sprite box for one tile
        self.ICON = 44
        self.LABEL_W = 72
        self.BLOCK_TOP = 40
        self.ICON_CY = 62.0       # icon centre, in sprite coordinates
        self.LABEL_DY = 0.0       # caption centre relative to the tile centre (unscaled pixels)
        self.SHAPE = 'hexagon'
        self.LAYOUT = 'honeycomb'
        self.SMIN = 0.5
        self.ZOOM = 1.0
        self.TILE_SIZE = 0.9
        self.TILE_STYLE = 'gradient'
        self.TILE_OPACITY = 0.85
        self.SHEEN = True
        self.HOVER_FX = 'glow'
        self.HOVER_SCALE = 1.16
        self.BACKDROP_ALPHA = 1.0
        self.SHADOW = 0.0
        self.CORNER = 0.42
        self.BORDER_W = 2.0
        self.BORDER_STYLE = 'solid'
        self.BORDER_MODE = 'kind'
        self.BORDER_A = 0.45
        self.VIGNETTE = True
        self.PATTERN = 'none'
        self.PATTERN_A = 0.12
        self.PATTERN_SP = 24.0
        self.OPEN_ANIM = 'pop'
        self.ANIM_SPEED = 1.0
        self.HOVER_SPEED = 1.0
        self.FOLDER_PEEK = 0.55      # how far folders open on hover (0 = never)
        self.PRESS_DEPTH = 0.07      # how far a pressed tile sinks
        self.TILE_COLOR = None
        self.BORDER_COLOR = None
        self.KIND_STRENGTH = 1.0
        self.LABEL_SIZE = 1.0
        self.LABEL_FONT = 'default'
        self.LABEL_CASE = 'normal'
        self.LABEL_GLOW = 0.0
        self.LABEL_LINES = 2
        self.LABEL_BOX_H = 30      # caption block height
        self.LABEL_PX = 11.5       # caption font size in px
        self.TINT_MODE = 'original'
        self.TINT_COLOR = None
        self.TINT_STRENGTH = 1.0
        self.CENTER_STYLE = 'filled'
        self.SHOW_EMPTY = True
        self.palette = resolve_palette('honey')


cfg = TileConfig()


def configure(options):
    """Fill `cfg` from an options dict (see themes.DEFAULT_OPTIONS)."""
    size_factor = clamp(options['tile_size'], 0.6, 1.5)
    cfg.TILE_SIZE = size_factor
    cfg.SIZE = 62 * size_factor
    cfg.STEP = SQ3 * cfg.SIZE
    cfg.HEX_R = max(14.0, cfg.SIZE - clamp(options['gap'], 0, 20))
    cfg.BOX = int(math.ceil(2.1 * cfg.HEX_R)) + 20  # extra room for the shadow, glow and selection ring
    lines = int(clamp(options.get('caption_lines', 2), 1, 3))
    cfg.LABEL_LINES = lines
    cfg.LABEL_SIZE = clamp(options.get('label_size', 1.0), 0.6, 1.6)
    cfg.LABEL_PX = 11.5 * cfg.LABEL_SIZE
    cfg.LABEL_BOX_H = int(math.ceil(lines * cfg.LABEL_PX * 1.18)) + 3
    icon_base = {1: 44, 2: 38, 3: 32}[lines]
    cfg.ICON = max(16, jround(icon_base * size_factor * clamp(options['icon_scale'], 0.6, 1.5)))
    cfg.SHAPE = options['shape']
    cfg.LAYOUT = options['layout']
    cfg.SMIN = clamp(options['min_scale'], 0.12, 1)
    cfg.ZOOM = clamp(options['zoom'], 0.5, 1.8)
    cfg.TILE_STYLE = options['tile_style']
    cfg.TILE_OPACITY = clamp(options['tile_opacity'], 0.05, 1)
    cfg.SHEEN = bool(options['sheen'])
    cfg.HOVER_FX = options['hover_effect']
    cfg.HOVER_SCALE = clamp(options['hover_scale'], 1, 1.4)
    cfg.SHADOW = clamp01(options['shadow'])
    cfg.CORNER = clamp(options['corner'], 0.05, 1)
    cfg.BORDER_W = clamp(options['border_width'], 0, 6)
    cfg.BORDER_STYLE = options['border_style']
    cfg.BORDER_MODE = options['border_mode']
    cfg.BORDER_COLOR = hex_to_rgb(options.get('border_color', ''))
    if cfg.BORDER_MODE == 'custom' and cfg.BORDER_COLOR is None:
        cfg.BORDER_MODE = 'accent'
    cfg.BORDER_A = clamp01(options['border_opacity'])
    cfg.VIGNETTE = bool(options['vignette'])
    cfg.BACKDROP_ALPHA = surfaces.alphas(options)['backdrop']      # 1 = solid; 0 = the window (glass) or the theme paints behind the tiles
    cfg.PATTERN = options['pattern']
    cfg.PATTERN_A = clamp(options['pattern_opacity'], 0.02, 0.6)
    cfg.PATTERN_SP = clamp(options['pattern_spacing'], 2, 80)
    from . import animations as A
    tiles_animate = A.enabled(options)
    cfg.OPEN_ANIM = options['open_anim'] if tiles_animate else 'fade'
    cfg.ANIM_SPEED = clamp(options['anim_speed'], 0.4, 2.5) if tiles_animate else 40.0       # 40x = effectively instant
    cfg.HOVER_SPEED = 1.0 if A.enabled(options, 'anim_hover') else 40.0
    A.current = options
    cfg.FOLDER_PEEK = A.peek_amount(options)
    cfg.PRESS_DEPTH = A.press_depth(options)
    cfg.TILE_COLOR = hex_to_rgb(options.get('tile_color', ''))
    cfg.KIND_STRENGTH = {'full': 1.0, 'subtle': 0.4, 'off': 0.0}.get(options.get('kind_colors', 'full'), 1.0)
    cfg.LABEL_FONT = options.get('label_font', 'default')
    cfg.LABEL_CASE = options.get('label_case', 'normal')
    cfg.LABEL_GLOW = clamp01(options.get('label_glow', 0.0))
    cfg.TINT_MODE = options.get('icon_tint', 'original')
    cfg.TINT_COLOR = hex_to_rgb(options.get('icon_tint_color', ''))
    if cfg.TINT_MODE == 'custom' and cfg.TINT_COLOR is None:
        cfg.TINT_MODE = 'original'
    cfg.TINT_STRENGTH = clamp01(options.get('icon_tint_strength', 1.0))
    cfg.CENTER_STYLE = options.get('center_style', 'filled')
    cfg.SHOW_EMPTY = bool(options.get('show_empty', True))
    # Hive Manager captions are ALWAYS shown, so the label block (icon + caption) is laid out in every tile
    block_h = cfg.ICON + 2 + cfg.LABEL_BOX_H
    # captions must fit inside the tile at their own height, otherwise they spill over the edges
    cfg.LABEL_W = int(clamp(math.floor(2 * half_width_at(cfg.SHAPE, cfg.HEX_R, block_h / 2 - 4) - 2), 44, cfg.BOX - 10))
    cfg.BLOCK_TOP = jround((cfg.BOX - block_h) / 2)
    cfg.ICON_CY = cfg.BLOCK_TOP + cfg.ICON / 2
    cfg.LABEL_DY = cfg.BLOCK_TOP + cfg.ICON + 2 + cfg.LABEL_BOX_H / 2 - cfg.BOX / 2
    from .systemtheme import effective_theme
    cfg.palette = resolve_palette(effective_theme(options), options.get('accent_color', ''), options.get('backdrop_color', ''),
                                  options.get('text_color', ''), options.get('surface_color', ''))


# ============================================================================ shape metrics
# All shapes are defined by R = cfg.HEX_R (the hexagon's circumradius) so they share one size.
def metrics(shape, radius):
    if shape == 'circle':
        return {'h': 0.5 * SQ3 * radius * 1.04}
    if shape == 'rounded':
        side = 0.5 * SQ3 * radius * 1.02
        return {'h': side, 's': side, 'c': side * clamp(cfg.CORNER, 0.05, 1)}
    if shape == 'squircle':
        return {'h': 0.5 * SQ3 * radius * 1.06}
    if shape == 'diamond':
        return {'h': 0.5 * SQ3 * radius * 1.25}
    if shape == 'octagon':
        return {'h': 0.5 * SQ3 * radius * 1.06}
    return {'h': 0.5 * SQ3 * radius}  # hexagon


def half_width_at(shape, radius, offset_y):
    """Half the shape's width at vertical offset `offset_y` from its centre (<= 0 means "outside")."""
    abs_y = abs(offset_y)
    m = metrics(shape, radius)
    if shape == 'circle':
        return math.sqrt(max(0.0, m['h'] * m['h'] - abs_y * abs_y))
    if shape == 'rounded':
        flat = m['s'] - m['c']
        if abs_y <= flat:
            return m['s']
        return flat + math.sqrt(max(0.0, m['c'] * m['c'] - (abs_y - flat) ** 2))
    if shape == 'squircle':
        return m['h'] * max(0.0, 1 - (abs_y / m['h']) ** SQUIRCLE_N) ** (1 / SQUIRCLE_N)
    if shape == 'diamond':
        return m['h'] - abs_y
    if shape == 'octagon':
        return min(m['h'], m['h'] * SQ2 - abs_y)
    return radius - abs_y / SQ3


def shape_hit(shape, radius, offset_x, offset_y):
    """Exact point-in-shape test; (offset_x, offset_y) are offsets from the tile centre in unscaled pixels."""
    abs_y = abs(offset_y)
    if abs_y > metrics(shape, radius)['h']:
        return False
    return abs(offset_x) <= half_width_at(shape, radius, abs_y)


def _sgn_pow(value, exponent):
    return math.copysign(abs(value) ** exponent, value) if value else 0.0


def shape_path(ctx, shape, cx, cy, radius, append=False):
    """
    Build the outline of `shape` as the current cairo path. With `append` the outline is added as a new sub-path
    instead of replacing the path (used for even-odd cut-outs such as shadows).
    """
    m = metrics(shape, radius)
    if not append:
        ctx.new_path()
    if shape == 'circle':
        ctx.new_sub_path()
        ctx.arc(cx, cy, m['h'], 0, TAU)
    elif shape == 'squircle':
        steps = 96
        for vertex in range(steps + 1):
            angle = vertex / steps * TAU
            px = cx + m['h'] * _sgn_pow(math.cos(angle), 2 / SQUIRCLE_N)
            py = cy + m['h'] * _sgn_pow(math.sin(angle), 2 / SQUIRCLE_N)
            if vertex == 0:
                ctx.move_to(px, py)
            else:
                ctx.line_to(px, py)
        ctx.close_path()
    elif shape == 'rounded':
        ctx.new_sub_path()
        px = cx - m['s']
        py = cy - m['s']
        width = 2 * m['s']
        cr = m['c']
        ctx.arc(px + width - cr, py + cr, cr, -math.pi / 2, 0)
        ctx.arc(px + width - cr, py + width - cr, cr, 0, math.pi / 2)
        ctx.arc(px + cr, py + width - cr, cr, math.pi / 2, math.pi)
        ctx.arc(px + cr, py + cr, cr, math.pi, 1.5 * math.pi)
        ctx.close_path()
    elif shape == 'diamond':
        ctx.move_to(cx, cy - m['h'])
        ctx.line_to(cx + m['h'], cy)
        ctx.line_to(cx, cy + m['h'])
        ctx.line_to(cx - m['h'], cy)
        ctx.close_path()
    elif shape == 'octagon':
        circumradius = m['h'] / math.cos(math.pi / 8)  # circumradius from the apothem
        for vertex in range(8):
            angle = math.pi / 8 + vertex * math.pi / 4
            px = cx + circumradius * math.cos(angle)
            py = cy + circumradius * math.sin(angle)
            if vertex == 0:
                ctx.move_to(px, py)
            else:
                ctx.line_to(px, py)
        ctx.close_path()
    else:
        for vertex in range(6):
            angle = vertex * math.pi / 3
            px = cx + radius * math.cos(angle)
            py = cy + radius * math.sin(angle)
            if vertex == 0:
                ctx.move_to(px, py)
            else:
                ctx.line_to(px, py)
        ctx.close_path()


# ============================================================================ lattice
def ring_cells(ring):
    """Axial coordinates of the k-th hexagonal ring around the origin."""
    if ring == 0:
        return [(0, 0)]
    out = []
    q = -ring
    r = ring
    for direction in range(6):
        for _ in range(ring):
            out.append((q, r))
            q += AXIAL_DIRS[direction][0]
            r += AXIAL_DIRS[direction][1]
    return out


def build_spiral(layout, max_ring):
    """All lattice cells out to radius K, nearest-to-centre first (index 0 is always the centre)."""
    if layout == 'grid':
        out = []
        lim = (max_ring + 0.35) ** 2
        for q in range(-max_ring, max_ring + 1):
            for r in range(-max_ring, max_ring + 1):
                if q * q + r * r <= lim:
                    out.append((q, r))
        out.sort(key=lambda cell: (cell[0] ** 2 + cell[1] ** 2, math.atan2(cell[1], cell[0])))
        return out
    out = []
    for ring in range(max_ring + 1):
        out.extend(ring_cells(ring))
    return out


_SPIRALS = {}


def spiral_lattice(layout, max_ring):
    """(spiral cells, their lattice positions) for a layout and ring count, computed once per size (and per tile size):
    opening or refreshing a big folder used to rebuild and re-project thousands of cells every time."""
    key = (layout, max_ring, cfg.STEP, cfg.SIZE)
    hit = _SPIRALS.get(key)
    if hit is None:
        if len(_SPIRALS) > 12:
            _SPIRALS.clear()
        full = build_spiral(layout, max_ring)
        hit = _SPIRALS[key] = (full, [lat(layout, q, r) for q, r in full])
    return hit


def cell_ring(layout, q, r):
    """Ring index used for the staggered appear animation."""
    if layout == 'grid':
        return jround(math.hypot(q, r))
    return max(abs(q), abs(r), abs(-q - r))


def lat(layout, q, r):
    """Lattice coordinates -> lattice pixel position."""
    if layout == 'grid':
        return cfg.STEP * q, cfg.STEP * r
    return cfg.SIZE * 1.5 * q, cfg.SIZE * SQ3 * (r + q / 2)


# ============================================================================ drawing helpers
def hsv(height, sat, val):
    """HSV (all 0..1) -> [r, g, b]."""
    sector = int(math.floor(height * 6)) % 6
    fraction = height * 6 - math.floor(height * 6)
    low = val * (1 - sat)
    falling = val * (1 - fraction * sat)
    rising = val * (1 - (1 - fraction) * sat)
    return [[val, rising, low], [falling, val, low], [low, val, rising],
            [low, falling, val], [rising, low, val], [val, low, falling]][sector]


def gradient(kind, args, stops):
    result = cairo.RadialGradient(*args) if kind == 'radial' else cairo.LinearGradient(*args)
    for offset, color, alpha in stops:
        result.add_color_stop_rgba(offset, color[0], color[1], color[2], alpha)
    return result


def stroke_border(ctx, cx, cy, radius, col, alpha, width):
    """Stroke the current tile outline in the user's border style."""
    ctx.set_source_rgba(col[0], col[1], col[2], alpha)
    style = cfg.BORDER_STYLE
    if style == 'dashed':
        ctx.set_dash([width * 3 + 3, width * 2 + 3], 0)
        shape_path(ctx, cfg.SHAPE, cx, cy, radius)
        ctx.set_line_width(width)
        ctx.stroke()
        ctx.set_dash([], 0)
    elif style == 'dotted':
        ctx.set_line_cap(cairo.LINE_CAP_ROUND)
        ctx.set_dash([0.01, width * 2.2 + 3], 0)
        shape_path(ctx, cfg.SHAPE, cx, cy, radius)
        ctx.set_line_width(width * 1.4)
        ctx.stroke()
        ctx.set_dash([], 0)
        ctx.set_line_cap(cairo.LINE_CAP_BUTT)
    elif style == 'double':
        shape_path(ctx, cfg.SHAPE, cx, cy, radius)
        ctx.set_line_width(max(0.8, width * 0.6))
        ctx.stroke()
        shape_path(ctx, cfg.SHAPE, cx, cy, max(6, radius - width * 2.6 - 2))
        ctx.stroke()
    else:
        shape_path(ctx, cfg.SHAPE, cx, cy, radius)
        ctx.set_line_width(width)
        ctx.stroke()


def draw_shadow(ctx, width, height, cx, cy, radius, strength):
    """Soft drop shadow, drawn only OUTSIDE the tile."""
    ctx.save()
    ctx.rectangle(0, 0, width, height)
    shape_path(ctx, cfg.SHAPE, cx, cy, radius, True)
    ctx.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
    ctx.clip()
    for layer in range(9):
        shape_path(ctx, cfg.SHAPE, cx, cy + radius * 0.1, radius * 0.9 + layer * 1.9)
        ctx.set_source_rgba(0, 0, 0, 0.03 * strength * (1.4 if layer < 2 else 1))
        ctx.fill()
    ctx.restore()


def draw_shine(ctx, progress, radius):
    """One-shot diagonal glint sweeping across a tile (drawn around the origin, clipped to the tile outline)."""
    if progress >= 1 or cfg.HOVER_FX != 'shine':
        return
    sweep = -0.3 + 1.6 * progress
    ctx.save()
    shape_path(ctx, cfg.SHAPE, 0, 0, radius)
    ctx.clip()
    ctx.set_source(gradient('linear', [-radius, -radius, radius, radius], [
        [clamp01(sweep - 0.2), [1, 1, 1], 0],
        [clamp01(sweep), [1, 1, 1], 0.55 * (1 - progress * 0.5)],
        [clamp01(sweep + 0.2), [1, 1, 1], 0],
    ]))
    ctx.rectangle(-radius * 1.2, -radius * 1.2, radius * 2.4, radius * 2.4)
    ctx.fill()
    ctx.restore()


def border_colour(kind_color, hue):
    if cfg.BORDER_MODE == 'rainbow':
        return hsv(hue, 0.62, 0.98)
    if cfg.BORDER_MODE == 'accent':
        return cfg.palette['accent']
    if cfg.BORDER_MODE == 'custom' and cfg.BORDER_COLOR:
        return cfg.BORDER_COLOR
    return kind_color


def draw_user_border(ctx, cx, cy, radius, col, hover):
    width = cfg.BORDER_W * (1 + 0.6 * hover)
    if width <= 0.05:
        return
    stroke_border(ctx, cx, cy, radius, col, clamp01(cfg.BORDER_A + 0.5 * hover), width)


def bracket_half(shape, radius):
    """Half-extent `a` of the largest square, centred on the tile, whose corners still lie inside the tile shape."""
    low = 0.0
    high = radius
    for _ in range(14):
        mid = (low + high) / 2
        if half_width_at(shape, radius, mid) >= mid:
            low = mid
        else:
            high = mid
    return low


def draw_brackets(ctx, cx, cy, radius, col, hover):
    width = max(1.0, cfg.BORDER_W) * (1 + 0.6 * hover)
    alpha = clamp01(max(cfg.BORDER_A, 0.35) + 0.5 * hover)
    half = bracket_half(cfg.SHAPE, radius)
    tick = max(5.0, half * 0.5)
    ctx.save()
    ctx.set_line_cap(cairo.LINE_CAP_SQUARE)
    ctx.set_line_join(cairo.LINE_JOIN_MITER)
    ctx.set_line_width(width)
    ctx.set_source_rgba(col[0], col[1], col[2], alpha)
    for sx in (-1, 1):
        for sy in (-1, 1):
            ctx.move_to(cx + sx * half, cy + sy * (half - tick))
            ctx.line_to(cx + sx * half, cy + sy * half)
            ctx.line_to(cx + sx * (half - tick), cy + sy * half)
            ctx.stroke()
    ctx.restore()


# ============================================================================ tiles
def draw_tile(ctx, width, height, body, kind_color, hover=0.0, selected=False, hue=0.0):
    """
    One file / folder tile (the "app tile" branch of drawCell, non-liquid styles): body fill, hover effect, sheen, bevel,
    border. `body` is the tile's base colour, `kind_color` its file-type colour (border and hover glow). Drawn into a
    sprite once per (kind, hover level, selected) - see sprites.py.
    """
    pal = cfg.palette
    cx = width / 2
    cy = height / 2
    radius = cfg.HEX_R
    top = cy - radius
    bottom = cy + radius
    style = cfg.TILE_STYLE
    opacity = cfg.TILE_OPACITY
    base = mix(body, [1, 1, 1], 0.1) if pal['dark'] else body
    low = body if pal['dark'] else mix(body, pal['fg'], 0.08)
    border_col = border_colour(kind_color, hue)
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)

    if cfg.SHADOW > 0:
        draw_shadow(ctx, width, height, cx, cy, radius, cfg.SHADOW)

    # 1. body fill
    shape_path(ctx, cfg.SHAPE, cx, cy, radius)
    if style == 'neon':
        ctx.set_source_rgba(body[0] * 0.6, body[1] * 0.6, body[2] * 0.6, clamp01(opacity * 1.05))
    elif style == 'soft':
        ctx.set_source(gradient('linear', [cx - radius, cy - radius, cx + radius, cy + radius], [
            [0, mix(body, [1, 1, 1], 0.07), opacity],
            [1, mix(body, [0, 0, 0], 0.14), opacity],
        ]))
    elif style == 'holo':
        ctx.set_source(gradient('linear', [cx, top, cx, bottom], [
            [0, mix(body, [1, 1, 1], 0.2), opacity * 0.5],
            [1, body, opacity * 0.35],
        ]))
    elif style in ('solid', 'brackets'):
        ctx.set_source_rgba(body[0], body[1], body[2], opacity)
    elif style == 'glass':
        ctx.set_source(gradient('linear', [cx, top, cx, bottom], [
            [0, mix(body, [1, 1, 1], 0.3), opacity * 0.5],
            [1, body, opacity * 0.25],
        ]))
    elif style == 'outline':
        ctx.set_source_rgba(body[0], body[1], body[2], 0)
    elif style == 'accent':
        ctx.set_source(gradient('linear', [cx, top, cx, bottom], [
            [0, mix(pal['accent'], [1, 1, 1], 0.15), opacity * 0.6],
            [1, mix(pal['accent'], [0, 0, 0], 0.4), opacity * 0.75],
        ]))
    else:  # gradient
        ctx.set_source(gradient('linear', [cx, top, cx, bottom], [
            [0, base, clamp01(opacity * 0.94)],
            [1, low, clamp01(opacity * 1.08)],
        ]))
    ctx.fill_preserve()

    # 2. clipped extras: hover effect, holographic sheen, gloss
    ctx.save()
    ctx.clip_preserve()
    ctx.new_path()
    if hover > 0.01 and cfg.HOVER_FX == 'glow':
        ctx.set_source(gradient('radial', [cx, cy, 0, cx, cy, radius * 1.05], [
            [0, kind_color, 0.38 * hover],
            [1, kind_color, 0.04 * hover],
        ]))
        ctx.rectangle(0, 0, width, height)
        ctx.fill()
    elif hover > 0.01 and cfg.HOVER_FX == 'fill':
        ctx.set_source_rgba(kind_color[0], kind_color[1], kind_color[2], 0.3 * hover)
        ctx.rectangle(0, 0, width, height)
        ctx.fill()
    elif hover > 0.01 and cfg.HOVER_FX == 'invert':
        ctx.set_source_rgba(border_col[0], border_col[1], border_col[2], 0.92 * hover)
        ctx.rectangle(0, 0, width, height)
        ctx.fill()
    if style == 'holo':
        stops = []
        for index, offset in enumerate((0, 0.25, 0.5, 0.75, 1)):
            stops.append([offset, hsv((0.92 + hue * 0.4 + index * 0.17) % 1, 0.55, 1), 0.26])
        ctx.set_source(gradient('linear', [cx - radius, cy - radius, cx + radius, cy + radius], stops))
        ctx.rectangle(0, 0, width, height)
        ctx.fill()
    if cfg.SHEEN:
        strength = 1.7 if style == 'glass' else 1
        ctx.set_source(gradient('linear', [cx, top, cx, cy], [
            [0, [1, 1, 1], clamp01((0.13 if pal['dark'] else 0.55) * strength)],
            [1, [1, 1, 1], 0],
        ]))
        ctx.rectangle(0, 0, width, height)
        ctx.fill()
    ctx.restore()

    # 3. soft (neumorphic) bevel
    if style == 'soft':
        shape_path(ctx, cfg.SHAPE, cx, cy, max(6, radius - 1.5))
        ctx.set_source(gradient('linear', [cx - radius, cy - radius, cx + radius, cy + radius], [
            [0, [1, 1, 1], 0.32], [0.5, [1, 1, 1], 0], [1, [0, 0, 0], 0.38],
        ]))
        ctx.set_line_width(3)
        ctx.stroke()

    # 4. border (the neon style glows in the border colour instead)
    if style == 'neon':
        border_width = cfg.BORDER_W * (1 + 0.6 * hover)
        boost = 0.6 + 0.8 * hover
        for glow_width, alpha in ((7, 0.08), (4.5, 0.15), (2.5, 0.28)):
            shape_path(ctx, cfg.SHAPE, cx, cy, radius)
            ctx.set_source_rgba(border_col[0], border_col[1], border_col[2], clamp01(alpha * boost))
            ctx.set_line_width(glow_width + border_width)
            ctx.stroke()
        stroke_border(ctx, cx, cy, radius, mix(border_col, [1, 1, 1], 0.35), clamp01(0.85 + 0.15 * hover), max(1.4, border_width))
    elif style == 'brackets':
        draw_brackets(ctx, cx, cy, radius, border_col, hover)
    else:
        draw_user_border(ctx, cx, cy, radius, border_col, hover)

    # 5. selection ring: a bright inner line and an accent halo just outside the tile
    if selected:
        shape_path(ctx, cfg.SHAPE, cx, cy, radius + 2.5)
        ctx.set_source_rgba(pal['accent'][0], pal['accent'][1], pal['accent'][2], 0.95)
        ctx.set_line_width(2.4)
        ctx.stroke()
        shape_path(ctx, cfg.SHAPE, cx, cy, max(6, radius - 1.5))
        ctx.set_source_rgba(1, 1, 1, 0.75)
        ctx.set_line_width(1.4)
        ctx.stroke()


def draw_logo_tile(ctx, width, height, hover=0.0, selected=False):
    """The centre tile: a solid accent slab ('filled') or an accent outline ('outline')."""
    pal = cfg.palette
    cx = width / 2
    cy = height / 2
    radius = cfg.HEX_R
    accent = pal['accent']
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)
    if cfg.SHADOW > 0:
        draw_shadow(ctx, width, height, cx, cy, radius, cfg.SHADOW)
    shape_path(ctx, cfg.SHAPE, cx, cy, radius)
    if cfg.CENTER_STYLE == 'outline':
        ctx.set_source_rgba(accent[0], accent[1], accent[2], 0.07 + 0.18 * hover)
        ctx.fill_preserve()
        ctx.set_source_rgba(accent[0], accent[1], accent[2], 0.9)
        ctx.set_line_width(max(1.2, cfg.BORDER_W))
        ctx.stroke()
    else:
        ctx.set_source(gradient('linear', [cx, cy - radius, cx, cy + radius], [
            [0, mix(accent, [1, 1, 1], 0.28 + 0.1 * hover), 0.98],
            [1, mix(accent, [0, 0, 0], 0.22 - 0.1 * hover), 0.98],
        ]))
        ctx.fill_preserve()
        ctx.set_source_rgba(1, 1, 1, 0.3)
        ctx.set_line_width(1.5)
        ctx.stroke()
    if selected:
        shape_path(ctx, cfg.SHAPE, cx, cy, radius + 2.5)
        ctx.set_source_rgba(1, 1, 1, 0.9)
        ctx.set_line_width(2.4)
        ctx.stroke()


def draw_empty_tile(ctx, width, height):
    """A faint empty lattice cell (the launcher's show-empty), so the hive looks complete."""
    pal = cfg.palette
    cx = width / 2
    cy = height / 2
    fg = pal['fg']
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)
    shape_path(ctx, cfg.SHAPE, cx, cy, cfg.HEX_R)
    ctx.set_source_rgba(fg[0], fg[1], fg[2], 0.035)
    ctx.fill_preserve()
    ctx.set_source_rgba(fg[0], fg[1], fg[2], 0.09)
    ctx.set_line_width(1)
    ctx.stroke()


# ============================================================================ backdrop
def draw_backdrop_pattern(ctx, width, height, kind, alpha, spacing, col):
    """
    Backdrop pattern, drawn ONCE (cached with the vignette): graph paper = fine lines with a heavier line every 5th,
    scanlines = thin horizontal lines, dots = a dot lattice.
    """
    step = max(2 if kind == 'scanlines' else 6, spacing)  # the number of primitives stays bounded
    ctx.save()
    ctx.set_antialias(cairo.ANTIALIAS_NONE)
    if kind == 'grid-paper':
        ctx.set_line_width(1)
        ctx.set_source_rgba(col[0], col[1], col[2], clamp01(alpha * 0.5))
        x = 0.5
        while x < width:
            ctx.move_to(x, 0)
            ctx.line_to(x, height)
            x += step
        y = 0.5
        while y < height:
            ctx.move_to(0, y)
            ctx.line_to(width, y)
            y += step
        ctx.stroke()
        major = step * 5
        ctx.set_source_rgba(col[0], col[1], col[2], clamp01(alpha * 1.25))
        x = 0.5
        while x < width:
            ctx.move_to(x, 0)
            ctx.line_to(x, height)
            x += major
        y = 0.5
        while y < height:
            ctx.move_to(0, y)
            ctx.line_to(width, y)
            y += major
        ctx.stroke()
    elif kind == 'scanlines':
        ctx.set_line_width(1)
        ctx.set_source_rgba(col[0], col[1], col[2], clamp01(alpha * 0.7))
        y = 0.5
        while y < height:
            ctx.move_to(0, y)
            ctx.line_to(width, y)
            y += step
        ctx.stroke()
    elif kind == 'dots':
        ctx.set_antialias(cairo.ANTIALIAS_DEFAULT)
        ctx.set_source_rgba(col[0], col[1], col[2], clamp01(alpha * 1.1))
        dsp = max(step, math.sqrt(width * height / 30000))  # at most ~30000 dots
        dot_radius = max(0.8, dsp * 0.06)
        y = dsp / 2
        while y < height:
            x = dsp / 2
            while x < width:
                ctx.new_sub_path()
                ctx.arc(x, y, dot_radius, 0, TAU)
                x += dsp
            y += dsp
        ctx.fill()
    ctx.restore()


def draw_backdrop(ctx, width, height):
    """Backdrop pattern + soft vignette / centre glow painted behind the tiles (the launcher's drawVignette)."""
    pal = cfg.palette
    if cfg.PATTERN != 'none':
        draw_backdrop_pattern(ctx, width, height, cfg.PATTERN, cfg.PATTERN_A, cfg.PATTERN_SP,
                              pal['fg'] if cfg.PATTERN == 'dots' else pal['accent'])
    if not cfg.VIGNETTE:
        return
    cx = width / 2
    cy = height / 2
    rad = math.hypot(width, height) / 2
    dark = pal['dark']
    ctx.set_source(gradient('radial', [cx, cy, 0, cx, cy, rad], [
        [0, pal['accent'], 0.1 if dark else 0.12],
        [0.55, pal['accent'], 0.0],
        [1, mix(pal['backdrop'], [0, 0, 0], 0.6 if dark else 0), 0.5 if dark else 0],
    ]))
    ctx.rectangle(0, 0, width, height)
    ctx.fill()
