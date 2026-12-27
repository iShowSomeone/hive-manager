# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Tile captions. A caption is rendered to a small ImageSurface (Pango, middle-ellipsised so a file's extension stays
# visible) and cached per tile and size level; the canvas then paints it 1:1, so text stays crisp at every fisheye scale.

import math

import cairo

from .log import log_warn

try:
    import gi
    gi.require_version('Pango', '1.0')
    gi.require_version('PangoCairo', '1.0')
    from gi.repository import Pango, PangoCairo
    HAVE_PANGO = True
except (ImportError, ValueError) as exc:  # pragma: no cover - depends on the system
    Pango = PangoCairo = None
    HAVE_PANGO = False
    log_warn(f'Pango unavailable, captions use a basic fallback: {exc}')


_FAMILIES = {'default': 'Sans', 'monospace': 'Monospace', 'serif': 'Serif'}


def snap(value, scale):
    """`value` (logical px) rounded to a whole DEVICE pixel at `scale`. Text whose origin is half a pixel off is smeared over two pixel
    rows / columns: that was the uneven blur (one-line captions happened to land on the grid, two-line ones did not)."""
    return math.floor(value * scale + 0.5) / scale


def _placements(layout, height, scale):
    """[(line, x, baseline)] with every origin on a whole device pixel (centred lines included), or None when Pango cannot say."""
    try:
        unit = float(Pango.SCALE)
        _, total = layout.get_size()
        top = snap(max(0.0, (height - total / unit) / 2), scale)
        walker = layout.get_iter()
        placed = []
        for _ in range(8):
            _ink, logical = walker.get_line_extents()
            placed.append((walker.get_line_readonly(), snap(logical.x / unit, scale), snap(top + walker.get_baseline() / unit, scale)))
            if not walker.next_line():
                break
        return placed
    except Exception:
        return None


def render_label(text, width, height, font_px, color, scale, lines=1, font='default', case='normal', glow=0.0,
                 glow_color=None, bold=False):
    """
    Caption surface of logical size (width, height): centred, up to `lines` lines (middle ellipsis, so a file's extension
    stays visible), a faint dark shadow for legibility and an optional coloured glow. `scale` is the device scale.
    """
    if case == 'upper':
        text = text.upper()
    elif case == 'lower':
        text = text.lower()
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(math.ceil(width * scale)), int(math.ceil(height * scale)))
    surface.set_device_scale(scale, scale)
    ctx = cairo.Context(surface)
    glow_color = glow_color or color
    if HAVE_PANGO:
        try:        # grey anti-aliasing (a colour-fringed LCD mode cannot survive being a texture) and whole-pixel glyph advances
            options = cairo.FontOptions()
            options.set_antialias(cairo.ANTIALIAS_GRAY)
            options.set_hint_metrics(cairo.HINT_METRICS_ON)
            ctx.set_font_options(options)
        except Exception:
            pass
        layout = PangoCairo.create_layout(ctx)
        description = Pango.FontDescription()
        description.set_family(_FAMILIES.get(font, 'Sans'))
        description.set_weight(Pango.Weight.BOLD if bold else Pango.Weight.NORMAL)
        description.set_absolute_size(font_px * Pango.SCALE)
        layout.set_font_description(description)
        layout.set_width(int(width * Pango.SCALE))
        layout.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        layout.set_alignment(Pango.Alignment.CENTER)
        if lines > 1:
            layout.set_wrap(Pango.WrapMode.WORD_CHAR)
            layout.set_height(-lines)
        else:
            layout.set_single_paragraph_mode(True)
        layout.set_text(text, -1)
        placed = _placements(layout, height, scale)
        pixel = 1.0 / scale                                   # one device pixel in logical units
        if placed is None:                                    # unusual Pango: the old, centred drawing
            _, text_h = layout.get_pixel_size()
            top = snap(max(0.0, (height - text_h) / 2), scale)

            def paint(dx, dy):
                ctx.move_to(dx, top + dy)
                PangoCairo.show_layout(ctx, layout)
        else:
            def paint(dx, dy):
                for line, x, baseline in placed:
                    ctx.move_to(x + dx, baseline + dy)
                    PangoCairo.show_layout_line(ctx, line)
        if glow > 0:
            for dx, dy in ((-1.5, 0), (1.5, 0), (0, -1.5), (0, 1.5), (-1, -1), (1, 1), (-1, 1), (1, -1)):
                ctx.set_source_rgba(glow_color[0], glow_color[1], glow_color[2], 0.22 * glow)
                paint(dx, dy)
        ctx.set_source_rgba(0, 0, 0, 0.40)                    # the shadow is exactly one device pixel away: a 0.8 px offset made a second, fuzzy copy
        paint(pixel, pixel)
        ctx.set_source_rgba(color[0], color[1], color[2], 0.97)
        paint(0, 0)
        return surface
    # Fallback: cairo "toy" text (one line), truncated by character count
    ctx.select_font_face(_FAMILIES.get(font, 'Sans'), cairo.FONT_SLANT_NORMAL,
                         cairo.FONT_WEIGHT_BOLD if bold else cairo.FONT_WEIGHT_NORMAL)
    ctx.set_font_size(font_px)
    shown = text
    while len(shown) > 3 and ctx.text_extents(shown)[2] > width:
        half = max(1, (len(shown) - 1) // 2 - 1)
        shown = shown[:half] + '\u2026' + shown[-half:]
    extents = ctx.text_extents(shown)
    ctx.move_to(snap((width - extents[2]) / 2 - extents[0], scale), snap((height + font_px * 0.7) / 2, scale))
    ctx.set_source_rgba(color[0], color[1], color[2], 0.97)
    ctx.show_text(shown)
    return surface
