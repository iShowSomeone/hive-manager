# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The two ways the canvas can paint a frame.
#
#   GpuRenderer   turns every sprite / caption / thumbnail into a Gdk texture ONCE and then only appends textured nodes with
#                 a transform to a Gtk.Snapshot each frame, so scaling, blending and compositing run on the GPU. This is the
#                 default: the per-frame Python cost is a few GObject calls per tile instead of rasterising ~180 sprites and
#                 uploading a full-window image.
#   CairoRenderer the previous approach (everything composed in software through cairo). Kept as an automatic fallback if
#                 the GPU path ever raises, and selectable with --renderer cairo.
#
# Both read the same canvas state (visible cells, draw order, selection band) and share the sprite cache.

import math
import sys

import cairo

from . import shapes as S
from .log import log_warn
from .shapes import cfg, clamp01
from .sprites import HOVER_LEVELS, SpriteCache

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Gdk', '4.0')
from gi.repository import GLib, Gdk  # noqa: E402

try:
    gi.require_version('Graphene', '1.0')
    from gi.repository import Graphene
    GPU_OK = True
except (ImportError, ValueError) as exc:  # pragma: no cover - depends on the system
    GPU_OK = False
    Graphene = None
    log_warn(f'GPU renderer unavailable: {exc}')


def snap(value, scale):
    """`value` (logical pixels) rounded to a whole DEVICE pixel at `scale`, so text lands exactly on the pixel grid (fractional scales: 1.25, 1.5 ...)."""
    return math.floor(value * scale + 0.5) / scale


LABEL_FLOOR = 0.72       # captions never shrink below this fraction of their size, so they stay readable
LABEL_EXACT = 0.07       # a caption rendered within 7 % of the size it is shown at is painted 1:1 (see label_rel)


def label_rel(shown, level):
    """Scale at which a caption bitmap rendered for `level` is painted when the tile asks for `shown`. Anything within LABEL_EXACT is
    painted at exactly 1.0: stretching a text bitmap by even 3 % resamples every glyph, and because every tile of the fisheye wants a
    slightly different size, almost every caption used to be stretched by a different amount (some crisp, most soft). Only a caption
    that is far out of date (re-render budget used up while the lens moves fast) is still scaled, for a frame or two."""
    rel = shown / level
    return 1.0 if abs(rel - 1.0) <= LABEL_EXACT else rel


SPRITE_LEVELS = HOVER_LEVELS


def surface_to_texture(surface):
    """cairo ImageSurface (ARGB32, premultiplied) -> Gdk.MemoryTexture."""
    surface.flush()
    width, height, stride = surface.get_width(), surface.get_height(), surface.get_stride()
    fmt = (Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED if sys.byteorder == 'little' else Gdk.MemoryFormat.A8R8G8B8_PREMULTIPLIED)
    return Gdk.MemoryTexture.new(width, height, fmt, GLib.Bytes.new(bytes(surface.get_data())), stride)


def draw_order(canvas):
    """Visible cells back-to-front: ordinary tiles, then selected ones, then the hovered one on top."""
    plain, selected, top = [], [], []
    for cell in canvas.visible:
        if cell is canvas.hovered:
            top.append(cell)
        elif cell.selected or cell is canvas.focus:
            selected.append(cell)
        else:
            plain.append(cell)
    return plain + selected + top


def cell_state(canvas, cell):
    """-> (sprite kind, hover level, selected flag, hue bucket) that identify the sprite to use for `cell`."""
    level = int(round(clamp01(cell.hover) * SPRITE_LEVELS))
    if cfg.FOLDER_PEEK > 0 and cell.kind == 'tile' and (cell.opened or cell.press > 0.3) and cell.sprite_kind.partition('+')[0].startswith('folder'):
        level = SPRITE_LEVELS + 1           # the extra level draws the folder fully open
    hue_bucket = cell.hue_bucket if cfg.BORDER_MODE == 'rainbow' else 0
    return cell.sprite_kind, level, bool(cell.selected or (cell is canvas.focus and cell.kind == 'logo')), hue_bucket


class CairoRenderer:
    name = 'cairo'

    def __init__(self):
        self.sprites = SpriteCache()
        self._backdrop = None
        self._backdrop_key = None
        self._message = (None, None)

    def sprite_scale(self, device_scale):
        return max(2, device_scale)

    def reset(self, device_scale):
        self.sprites.reset(self.sprite_scale(device_scale))
        self._backdrop_key = None
        self._message = (None, None)

    def sprite_surface(self, canvas, cell):
        return self.sprites.get(*cell_state(canvas, cell))

    def draw(self, snapshot, canvas, width, height):
        ctx = snapshot.append_cairo(Graphene.Rect().init(0, 0, width, height))
        self.draw_cairo(ctx, canvas, width, height)

    def draw_cairo(self, ctx, canvas, width, height):
        pal = cfg.palette
        scale = max(2, canvas.device_scale)
        canvas.begin_labels()
        backdrop = pal['backdrop']
        ctx.set_source_rgba(backdrop[0], backdrop[1], backdrop[2], cfg.BACKDROP_ALPHA)
        ctx.paint()
        self._paint_backdrop(ctx, width, height, scale)
        for cell in draw_order(canvas):
            self._paint_cell(ctx, canvas, cell)
        band = canvas.band
        if band:
            accent = pal['accent']
            x0, y0, x1, y1 = band
            ctx.rectangle(min(x0, x1), min(y0, y1), abs(x1 - x0), abs(y1 - y0))
            ctx.set_source_rgba(accent[0], accent[1], accent[2], 0.16)
            ctx.fill_preserve()
            ctx.set_source_rgba(accent[0], accent[1], accent[2], 0.8)
            ctx.set_line_width(1)
            ctx.stroke()
        text = canvas.message
        if text:
            if self._message[0] != text:
                self._message = (text, canvas.message_surface(text))
            ctx.set_source_surface(self._message[1], math.floor(width / 2 - 160), math.floor(height / 2 + cfg.STEP * 0.95))
            ctx.paint()

    def _paint_backdrop(self, ctx, width, height, scale):
        key = (width, height, scale, cfg.palette['id'], cfg.PATTERN, cfg.VIGNETTE, cfg.PATTERN_A, cfg.PATTERN_SP)
        if key != self._backdrop_key:
            surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(width * scale), int(height * scale))
            surface.set_device_scale(scale, scale)
            S.draw_backdrop(cairo.Context(surface), width, height)
            self._backdrop = surface
            self._backdrop_key = key
        ctx.set_source_surface(self._backdrop, 0, 0)
        ctx.paint()

    def _paint_cell(self, ctx, canvas, cell):
        total = cell.stot
        half = cfg.BOX / 2
        sprite = self.sprites.get(*cell_state(canvas, cell))
        ctx.save()
        ctx.translate(cell.sx, cell.sy + cell.dy)
        if cell.rot:
            ctx.rotate(cell.rot)
        ctx.scale(total, total)
        ctx.set_source_surface(sprite, -half, -half)
        if cell.alpha < 0.999:
            ctx.paint_with_alpha(cell.alpha)
        else:
            ctx.paint()
        if cell.thumb is not None:
            ctx.set_source_surface(cell.thumb, -half, -half)
            ctx.paint_with_alpha(cell.alpha)
        if cell is canvas.hovered and cell.shine < 1:
            S.draw_shine(ctx, cell.shine, cfg.HEX_R)
        for index, (red, green, blue) in enumerate(cell.tags):
            cx, cy = cfg.HEX_R * 0.62 - index * 11, -cfg.HEX_R * 0.62
            ctx.new_path()
            ctx.arc(cx, cy, 5.2, 0, S.TAU)
            ctx.set_source_rgba(0, 0, 0, 0.55)
            ctx.fill()
            ctx.new_path()
            ctx.arc(cx, cy, 3.9, 0, S.TAU)
            ctx.set_source_rgba(red, green, blue, 1)
            ctx.fill()
        ctx.restore()
        if total < 0.3 or cell.kind == 'empty':
            return
        total = cell.ltot or total                      # captions ignore the hover zoom: same size, same wrapping, same place
        scale = max(total, LABEL_FLOOR)
        label, level = canvas.label_for(cell, scale)
        if label is None:
            return
        eff = canvas.text_scale
        ox, oy = getattr(canvas, 'text_origin', (0.0, 0.0))
        logical_w, logical_h = label.get_width() / eff, label.get_height() / eff
        ctx.save()
        ctx.translate(snap(ox + cell.sx, eff) - ox, snap(oy + cell.sy + cell.dy + cfg.LABEL_DY * total, eff) - oy)    # whole DEVICE pixels of the WINDOW
        rel = label_rel(scale, level)                                                               # 1.0 unless the caption is far out of date
        if rel != 1.0:
            ctx.scale(rel, rel)
        ctx.set_source_surface(label, -snap(logical_w / 2, eff), -snap(logical_h / 2, eff))
        ctx.paint_with_alpha(cell.alpha)
        ctx.restore()


class GpuRenderer:
    name = 'gpu'

    def __init__(self):
        if not GPU_OK:
            raise RuntimeError('Graphene / Gdk not available')
        self.sprites = SpriteCache()
        self._sprite_tex = {}
        self._backdrop_tex = None
        self._backdrop_key = None
        self._message = (None, None)
        self._point = Graphene.Point()
        self._rect_box = None
        self._color = Gdk.RGBA()
        self._scaled = None
        self._nearest = None
        self._tag_tex = {}

    def sprite_scale(self, device_scale):
        return max(1, device_scale)

    def reset(self, device_scale):
        self.sprites.reset(self.sprite_scale(device_scale))
        self._sprite_tex = {}
        self._tag_tex = {}
        self._backdrop_key = None
        self._message = (None, None)
        self._rect_box = Graphene.Rect().init(-cfg.BOX / 2, -cfg.BOX / 2, cfg.BOX, cfg.BOX)

    def sprite_surface(self, canvas, cell):
        return self.sprites.get(*cell_state(canvas, cell))

    def _tag_texture(self, color):
        texture = self._tag_tex.get(color)
        if texture is None:
            surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 24, 24)
            surface.set_device_scale(2, 2)
            ctx = cairo.Context(surface)
            ctx.arc(6, 6, 5.2, 0, S.TAU)
            ctx.set_source_rgba(0, 0, 0, 0.55)
            ctx.fill()
            ctx.arc(6, 6, 3.9, 0, S.TAU)
            ctx.set_source_rgba(color[0], color[1], color[2], 1)
            ctx.fill()
            texture = self._tag_tex[color] = surface_to_texture(surface)
        return texture

    def _texture(self, snapshot, texture, rect, scaled):
        if scaled:
            snapshot.append_scaled_texture(texture, scaled, rect)
        else:
            snapshot.append_texture(texture, rect)

    def _exact_texture(self, snapshot, texture, rect, scaled):
        """A texture that is painted 1 pixel : 1 pixel (captions): NEAREST, so it can never be smeared by a filter, wherever it lands."""
        if scaled and self._nearest:
            snapshot.append_scaled_texture(texture, self._nearest, rect)
        else:
            snapshot.append_texture(texture, rect)

    def draw(self, snapshot, canvas, width, height):
        if self._rect_box is None:
            self.reset(canvas.device_scale)
        if self._scaled is None:
            try:  # GTK >= 4.10 can mip-map when scaling down, which keeps small tiles smooth
                from gi.repository import Gsk
                self._scaled = Gsk.ScalingFilter.TRILINEAR if hasattr(snapshot, 'append_scaled_texture') else False
                self._nearest = Gsk.ScalingFilter.NEAREST if self._scaled else None
            except (ImportError, AttributeError):
                self._scaled = False
        scaled = self._scaled or None
        pal = cfg.palette
        full = Graphene.Rect().init(0, 0, width, height)
        backdrop = pal['backdrop']
        self._color.red, self._color.green, self._color.blue, self._color.alpha = backdrop[0], backdrop[1], backdrop[2], cfg.BACKDROP_ALPHA
        snapshot.append_color(self._color, full)
        key = (width, height, canvas.device_scale, cfg.palette['id'], cfg.PATTERN, cfg.VIGNETTE, cfg.PATTERN_A, cfg.PATTERN_SP)
        if key != self._backdrop_key:
            scale = max(1, canvas.device_scale)
            surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(width * scale), int(height * scale))
            surface.set_device_scale(scale, scale)
            S.draw_backdrop(cairo.Context(surface), width, height)
            self._backdrop_tex = surface_to_texture(surface)
            self._backdrop_key = key
        snapshot.append_texture(self._backdrop_tex, full)

        point = self._point
        box = self._rect_box
        canvas.begin_labels()
        for cell in draw_order(canvas):
            state = cell_state(canvas, cell)
            texture = self._sprite_tex.get(state)
            if texture is None:
                texture = self._sprite_tex[state] = surface_to_texture(self.sprites.get(*state))
            fade = cell.alpha < 0.999
            snapshot.save()
            snapshot.translate(point.init(cell.sx, cell.sy + cell.dy))
            if cell.rot:
                snapshot.rotate(math.degrees(cell.rot))
            snapshot.scale(cell.stot, cell.stot)
            if fade:
                snapshot.push_opacity(cell.alpha)
            self._texture(snapshot, texture, box, scaled)
            if cell.thumb is not None:
                if cell.thumb_tex is None:
                    cell.thumb_tex = surface_to_texture(cell.thumb)
                self._texture(snapshot, cell.thumb_tex, box, scaled)
            for index, color in enumerate(cell.tags):
                dot = self._tag_texture(color)
                snapshot.append_texture(dot, Graphene.Rect().init(cfg.HEX_R * 0.62 - index * 11 - 6, -cfg.HEX_R * 0.62 - 6, 12, 12))
            if fade:
                snapshot.pop()
            snapshot.restore()
            if cell.stot < 0.3 or cell.kind == 'empty':
                continue
            lt = cell.ltot or cell.stot                 # captions ignore the hover zoom
            ls = max(lt, LABEL_FLOOR)
            label, level = canvas.label_for(cell, ls)
            if label is None:
                continue
            if cell.label_tex is None:
                cell.label_tex = surface_to_texture(label)
            eff = canvas.text_scale
            ox, oy = getattr(canvas, 'text_origin', (0.0, 0.0))
            logical_w, logical_h = label.get_width() / eff, label.get_height() / eff
            label_rect = Graphene.Rect().init(-snap(logical_w / 2, eff), -snap(logical_h / 2, eff), logical_w, logical_h)     # 1 texture pixel = 1 device pixel
            snapshot.save()
            snapshot.translate(point.init(snap(ox + cell.sx, eff) - ox, snap(oy + cell.sy + cell.dy + cfg.LABEL_DY * lt, eff) - oy))
            rel = label_rel(ls, level)
            if rel != 1.0:
                snapshot.scale(rel, rel)
            if fade:
                snapshot.push_opacity(cell.alpha)
            if rel == 1.0:
                self._exact_texture(snapshot, cell.label_tex, label_rect, scaled)
            else:
                self._texture(snapshot, cell.label_tex, label_rect, scaled)
            if fade:
                snapshot.pop()
            snapshot.restore()

        band = canvas.band
        if band:
            accent = pal['accent']
            x0, y0, x1, y1 = min(band[0], band[2]), min(band[1], band[3]), max(band[0], band[2]), max(band[1], band[3])
            rect = Graphene.Rect().init(x0, y0, max(1, x1 - x0), max(1, y1 - y0))
            self._color.red, self._color.green, self._color.blue, self._color.alpha = accent[0], accent[1], accent[2], 0.16
            snapshot.append_color(self._color, rect)
            self._color.alpha = 0.8
            for edge in ((x0, y0, x1 - x0, 1), (x0, y1 - 1, x1 - x0, 1), (x0, y0, 1, y1 - y0), (x1 - 1, y0, 1, y1 - y0)):
                snapshot.append_color(self._color, Graphene.Rect().init(*edge))

        text = canvas.message
        if text:
            if self._message[0] != text:
                self._message = (text, surface_to_texture(canvas.message_surface(text)))
            snapshot.append_texture(self._message[1], Graphene.Rect().init(
                math.floor(width / 2 - 160), math.floor(height / 2 + cfg.STEP * 0.95), 320, 26))


def make_renderer(name):
    """-> a renderer instance; 'gpu' falls back to cairo when the GPU path cannot be created."""
    if name == 'gpu':
        try:
            return GpuRenderer()
        except Exception as exc:
            log_warn(f'falling back to the cairo renderer: {exc}')
    return CairoRenderer()
