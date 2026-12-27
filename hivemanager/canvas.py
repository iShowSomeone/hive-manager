# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The Hive canvas: one widget that paints the current location as a honeycomb with the fisheye lens (the counterpart of
# HiveOverlay's frame loop in hive.js: _tick, _hit, pointer / scroll / key handling, search layout). Tiles are drawn by a
# renderer (render.py: GPU textures by default, cairo as fallback) from cached sprites / captions / thumbnails.
#
# Interaction model: click selects (Ctrl toggles, Shift selects a range), double-click opens (or single-click when the
# "single click" option is on), dragging a tile starts a file drag-and-drop, dragging empty space / the middle button / the
# scroll wheel pans, Shift+drag on empty space draws a rubber band.

import math
import time

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Gdk', '4.0')
from gi.repository import Gdk, GLib, Gio, GObject, Gtk  # noqa: E402

from . import thumbs as thumbs_mod  # noqa: E402
from . import accessibility, clicks, keynav, lens, render, resources, runtime  # noqa: E402
from . import selection as selection_logic  # noqa: E402
from . import shapes as S  # noqa: E402
from .filetypes import PLACE_SPECIALS, glyph_of  # noqa: E402
from .labels import render_label  # noqa: E402
from .log import log_error, log_warn  # noqa: E402
from .perflog import perf  # noqa: E402
from .shapes import cfg, clamp, clamp01  # noqa: E402
from .sprites import HUE_BUCKETS, compose_thumb  # noqa: E402

DRAG_THRESHOLD = 6        # px before a press on empty space becomes a pan / a press on a tile becomes a drag
KBD_SLACK = 8             # px the pointer may move before it takes hover back from the keyboard
SCROLL_STEP = 70          # lattice px per scroll notch
SNAP_DELAY_MS = 240       # after scrolling stops, snap the nearest tile to the centre
MIN_VISIBLE_SCALE = 0.06
THUMBS_PER_FRAME = 3
THUMB_REQUESTS_PER_FRAME = 6


LABEL_BUDGET = 14            # captions re-rendered per frame while the fisheye / zoom changes their size


LABEL_STEP = 16.0           # caption sizes come in 1/16 steps (<= 3 % off what the fisheye asks for); the bitmap is NEVER stretched to close the gap


def quantize_label_level(want):
    """Caption render size relative to the tile size: `want` rounded to 1/16 steps and kept within 0.5 .. 2.0."""
    return max(0.5, min(2.0, round(float(want) * LABEL_STEP) / LABEL_STEP))


class Cell:
    """One tile of the lattice. kind: 'logo' (centre tile), 'tile' (a file / folder / place) or 'empty' (decoration)."""
    __slots__ = ('kind', 'entry', 'sprite_kind', 'title', 'ring', 'hue', 'hue_bucket',
                 'tx', 'ty', 'lx', 'ly', 'vis', 'tvis', 'hover', 'thover', 'press', 'tpress', 'shine',
                 'sx', 'sy', 'stot', 'ltot', 'alpha', 'rot', 'dy', 'opened', 'selected', 'label', 'label_tex', 'label_level', 'thumb', 'thumb_tex', 'thumb_state', 'tags')

    def __init__(self, kind, entry, title, sprite_kind, ring, px, py):
        self.kind = kind
        self.entry = entry
        self.title = title
        self.sprite_kind = sprite_kind
        self.ring = ring
        self.hue = (math.atan2(py, px) / S.TAU + 1) % 1 if (px or py) else 0.0
        self.hue_bucket = int(self.hue * HUE_BUCKETS) % HUE_BUCKETS
        self.opened = False          # a folder that was clicked stays open until the new listing replaces it
        self.tx = self.lx = px
        self.ty = self.ly = py
        self.vis = self.tvis = 1.0
        self.hover = self.thover = 0.0
        self.press = self.tpress = 0.0
        self.shine = 1.0
        self.sx = self.sy = 0.0
        self.stot = 0.0
        self.ltot = 0.0              # size the CAPTION is laid out at: the tile size without the hover / press effect, so text never changes on hover
        self.alpha = 1.0
        self.rot = 0.0
        self.dy = 0.0
        self.selected = False
        self.label = self.label_tex = None
        self.label_level = 1.0    # the size (relative to the tile size) the caption surface was rendered for
        self.thumb = self.thumb_tex = None
        self.thumb_state = 0      # 0 = not requested, 1 = requested / failed
        self.tags = ()            # up to three (r, g, b) colour-tag dots


class HiveCanvas(Gtk.Widget):
    __gtype_name__ = 'HiveCanvas'

    def __init__(self, options):
        super().__init__()
        self.options = options
        self.set_hexpand(True)
        self.set_vexpand(True)
        self.set_focusable(False)
        self.set_overflow(Gtk.Overflow.HIDDEN)

        # callbacks wired up by the window
        self.on_activate = lambda entry: None            # entry is None for the centre tile ("go up")
        self.on_activate_many = lambda entries: None
        self.on_context = lambda entry, x, y: None       # entry is None for a right-click on empty space
        self.on_hover = lambda entry: None
        self.on_selection = lambda entries: None
        self.on_query = lambda text: None
        self.on_up = lambda: None
        self.on_drop = lambda paths, target_entry, copy: None   # target_entry None = the current folder
        self.on_meter = lambda text: None
        self.on_middle_click = lambda entry: None        # middle-click on a tile (open in a new tab)
        self.thumbs = None                                # a thumbs.ThumbLoader, set by the window

        # model
        self._cells = []
        self._lat = []
        self._order = []
        self._kd = 1
        self._query = ''
        self.local_filter = True      # False while a deep (recursive) search supplies the results itself
        self.extra_message = ''
        self._computed_message = ''
        self._hovered = None
        self._focus = None
        self._sel = []
        self._anchor = None
        self._last_click = None
        self._kbd_lock = None
        self._kbd_pointer = None
        self._max_pan = 100.0
        self._single_click = bool(options.get('single_click', False))

        # view state
        self._pan = [0.0, 0.0]
        self._pan_t = [0.0, 0.0]
        self._appear = 1.0
        self._appear_t = 1.0
        self._visible = []
        self._dragging = False
        self._press = None
        self._pointer = None            # last pointer position over the canvas (re-hover after pans / glides)
        self._was_moving = False
        self._band = None
        self._band_base = []
        self._drag_paths = []
        self._tick_id = 0
        self._last_time = 0
        self._idle = 0
        self._width = 0
        self._height = 0
        self._r0 = 330.0
        self._snap_timer = 0
        self._message_cache = (None, None)

        # rendering / measuring
        self._renderer = None
        self._renderer_name = options.get('renderer', 'gpu')
        self._device_scale = 1
        self._text_scale = 1.0        # the REAL (fractional) scale of the window: captions are rendered at exactly this, so they are never resampled
        self._label_budget = LABEL_BUDGET
        self._text_origin = (0.0, 0.0)
        self.fallback_reason = ''
        self.meter_on = False
        self.samples = None            # a list while benchmarking: (tick_ms, draw_ms, frame_ms)
        self._meter = {'tick': 0.0, 'draw': 0.0, 'frame': 0.0, 'n': 0, 'last': 0}
        self._last_tick_ms = 0.0

        self._build_controllers()

    # ------------------------------------------------------------------ properties used by the renderers
    @property
    def visible(self):
        return self._visible

    @property
    def hovered(self):
        return self._hovered

    @property
    def focus(self):
        return self._focus

    @property
    def band(self):
        return self._band

    @property
    def device_scale(self):
        return self._device_scale

    @property
    def message(self):
        return self._computed_message or self.extra_message

    @property
    def query(self):
        return self._query

    @property
    def renderer_name(self):
        return self._renderer.name if self._renderer else self._renderer_name

    def message_surface(self, text):
        dim = S.mix(cfg.palette['fg'], cfg.palette['backdrop'], 0.35)
        return render_label(text, 320, 26, 15, dim, self._text_scale, font=cfg.LABEL_FONT)

    @property
    def text_scale(self):
        return self._text_scale

    def query_text_scale(self):
        """The window's real scale factor, fractional where the system has one (125 %, 150 % ...). get_scale_factor() only knows whole
        numbers (it rounds UP), so a 1.25x display used to receive 2x captions that were then shrunk by the compositor: blurry text."""
        try:
            native = self.get_native()
            surface = native.get_surface() if native is not None else None
            if surface is not None and hasattr(surface, 'get_scale'):
                return max(1.0, float(surface.get_scale()))
        except Exception:
            pass
        try:
            return float(max(1, self.get_scale_factor()))
        except Exception:
            return 1.0

    @property
    def text_origin(self):
        """Where this widget's (0, 0) lies in the window surface, in logical pixels (only differs from 0 when it is not on the device grid)."""
        return self._text_origin

    def begin_labels(self):
        """Once per frame: how many captions may be RE-rendered at a better size this frame (a first render is always allowed).
        Also notes where the canvas sits on the window's pixel grid: at 125 % / 150 % a widget at logical x = 251 starts at device pixel
        313.75, so text snapped to the CANVAS grid would still be smeared; snapping happens in WINDOW coordinates (render.snap)."""
        self._label_budget = LABEL_BUDGET
        eff = self._text_scale
        if abs(eff - round(eff)) < 1e-3:
            self._text_origin = (0.0, 0.0)
            return
        try:
            native = self.get_native()
            graphene = render.Graphene
            ok, point = self.compute_point(native, graphene.Point().init(0, 0)) if native is not None and graphene is not None else (False, None)
            self._text_origin = (float(point.x), float(point.y)) if ok else (0.0, 0.0)
        except Exception:
            self._text_origin = (0.0, 0.0)

    def label_for(self, cell, want):
        """(surface, level) of the caption for `cell` shown at relative size `want` (fisheye / animation scale). The caption is rendered
        at the size it is shown at, rounded to 1/8 steps, and painted at (want / level) ~ 1, so text is crisp at any tile size, fisheye
        position and screen scale instead of being a fixed-size bitmap stretched by `want`. Refinement is rationed per frame."""
        if not cell.title:
            return None, 1.0
        level = quantize_label_level(want)
        if cell.label is not None and (cell.label_level == level or self._label_budget <= 0):
            return cell.label, cell.label_level
        if cell.label is not None:
            self._label_budget -= 1
        pal = cfg.palette
        cell.label = render_label(cell.title, cfg.LABEL_W * level, cfg.LABEL_BOX_H * level, cfg.LABEL_PX * level, pal['fg'],
                                  self._text_scale, cfg.LABEL_LINES, cfg.LABEL_FONT, cfg.LABEL_CASE, cfg.LABEL_GLOW, pal['accent'])
        cell.label_level = level
        cell.label_tex = None
        return cell.label, level

    # ------------------------------------------------------------------ controllers
    def _build_controllers(self):
        click = Gtk.GestureClick.new()
        click.set_button(0)
        click.connect('released', self._on_released)
        self.add_controller(click)

        drag = Gtk.GestureDrag.new()
        drag.set_button(0)
        drag.connect('drag-begin', self._on_drag_begin)
        drag.connect('drag-update', self._on_drag_update)
        drag.connect('drag-end', self._on_drag_end)
        self.add_controller(drag)

        motion = Gtk.EventControllerMotion.new()
        motion.connect('motion', self._on_motion)
        motion.connect('leave', self._on_leave)
        self.add_controller(motion)

        scroll = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.BOTH_AXES)
        scroll.connect('scroll', self._on_scroll)
        self.add_controller(scroll)

        source = Gtk.DragSource.new()
        source.set_actions(Gdk.DragAction.COPY | Gdk.DragAction.MOVE)
        source.connect('prepare', self._on_drag_prepare)
        source.connect('drag-begin', self._on_dnd_begin)
        source.connect('drag-end', self._on_dnd_end)
        self.add_controller(source)

        try:
            target = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY | Gdk.DragAction.MOVE)
        except TypeError:
            target = Gtk.DropTarget.new(Gdk.FileList.__gtype__, Gdk.DragAction.COPY | Gdk.DragAction.MOVE)
        target.connect('motion', self._on_drop_motion)
        target.connect('leave', self._on_drop_leave)
        target.connect('drop', self._on_drop)
        self.add_controller(target)

    # ------------------------------------------------------------------ public API
    def selected_entries(self):
        return [c.entry for c in self._sel if c.entry is not None]

    def focused_entry(self):
        cell = self._hovered or self._focus
        return cell.entry if cell is not None and cell.kind == 'tile' else None

    def anchor_for(self, path):
        for cell in self._visible:
            if cell.entry is not None and cell.entry.path == path:
                return cell.sx, cell.sy, cfg.HEX_R * cell.stot
        return None

    def focus_anchor(self):
        cell = self._focus or self._hovered
        if cell is None or cell.entry is None:
            return None
        return cell.sx, cell.sy, cfg.HEX_R * max(cell.stot, 0.3)

    def count(self):
        return sum(1 for c in self._cells if c.kind == 'tile')

    def set_tags(self, mapping):
        """mapping: {path: [tag names]}; tiles show up to three coloured dots."""
        from . import tags as tag_colors
        for cell in self._cells:
            if cell.entry is not None:
                names = mapping.get(cell.entry.path, ())
                cell.tags = tuple(tag_colors.color_of(n) for n in list(names)[:3])
        self.queue_draw()

    def set_single_click(self, value):
        self._single_click = bool(value)

    def sync_options(self):
        """Called when this view comes back on screen: pick up behaviour options that changed while it was hidden."""
        self.set_single_click(self.options.get('single_click', False))
        wanted = self.options.get('renderer', 'gpu')
        if wanted != self._renderer_name:
            if self._renderer is not None:
                self.set_renderer(wanted)
            else:
                self._renderer_name = wanted

    def shown_entries(self):
        return [c.entry for c in self._order if c.kind == 'tile']

    def set_renderer(self, name):
        from .render import make_renderer
        self._renderer = make_renderer(name)
        self._renderer_name = self._renderer.name
        self._device_scale = max(1, self.get_scale_factor())
        self._text_scale = self.query_text_scale()
        self._renderer.reset(self._device_scale)
        for cell in self._cells:
            cell.label_tex = cell.thumb_tex = None
        self.queue_draw()

    def reset_caches(self):
        """Call after the look changed (S.configure): sprites, captions and thumbnails are redrawn."""
        self._message_cache = (None, None)
        if self._renderer:
            self._renderer.reset(self._device_scale)
        for cell in self._cells:
            cell.label = cell.label_tex = None
            cell.thumb = cell.thumb_tex = None
            cell.thumb_state = 0
        if self.thumbs:
            self.thumbs.clear()
        self._wake()

    def set_entries(self, entries, title, can_up, keep_view=False, select_paths=None, keep_query=False):
        """
        Show `entries` (already sorted / filtered). keep_view=True (a refresh of the same place) keeps the pan and lets
        existing tiles glide to their new places; otherwise the view resets and the tiles pop in.
        """
        old = {c.entry.path: c for c in self._cells if c.entry is not None}
        keep_paths = [c.entry.path for c in self._sel] if keep_view else []
        count = len(entries) + 1
        ring_count = lens.choose_rings(cfg.LAYOUT, count)
        full, full_lat = S.spiral_lattice(cfg.LAYOUT, ring_count)
        # complete the last ring with faint empty cells (the launcher's show-empty), but never for huge folders
        keep = len(full) if (cfg.SHOW_EMPTY and count <= 900) else count
        spiral = full[:keep]
        self._kd = ring_count
        self._lat = full_lat[:keep]
        self._max_pan = max(1, ring_count) * cfg.STEP * 0.92

        cells = [Cell('logo', None, title, 'logo-up' if can_up else 'logo-home', 0, *self._lat[0])]
        for index, entry in enumerate(entries, start=1):
            q, r = spiral[index]
            cell = Cell('tile', entry, entry.name, glyph_of(entry), S.cell_ring(cfg.LAYOUT, q, r), *self._lat[index])
            previous = old.get(entry.path) if keep_view else None
            if previous is not None:
                cell.lx, cell.ly, cell.vis = previous.lx, previous.ly, previous.vis
                if previous.title == cell.title:
                    cell.label, cell.label_tex = previous.label, previous.label_tex
                cell.thumb, cell.thumb_tex, cell.thumb_state = previous.thumb, previous.thumb_tex, previous.thumb_state
                cell.tags = previous.tags
            elif keep_view:
                cell.vis = 0.0
            cells.append(cell)
        for index in range(count, len(spiral)):
            q, r = spiral[index]
            empty = Cell('empty', None, '', 'empty', S.cell_ring(cfg.LAYOUT, q, r), *self._lat[index])
            empty.vis = 0.0 if keep_view else 1.0
            cells.append(empty)
        self._cells = cells
        accessibility.describe(self, f'{title}: ' + '%d items' % (count - 1), 'Honeycomb view of the files; arrow keys move, Enter opens')
        self._hovered = None
        self._focus = None
        self._sel = []
        self._anchor = None
        self._kbd_lock = None
        self._visible = []
        self._press = None
        self._band = None

        if not keep_view:
            if not keep_query:
                self._query = ''
                self.on_query('')
            self._appear = 0.0
            self._appear_t = 1.0
            self._pan = [0.0, 0.0]
            self._pan_t = [0.0, 0.0]
        self._apply_layout(keep_view)

        wanted = list(select_paths or keep_paths)
        if wanted:
            self.select_paths(wanted, pan=not keep_view or bool(select_paths))
            if select_paths and not keep_view:
                self._pan = list(self._pan_t)  # arrive already centred: no swoosh from the origin
        self._wake()

    def select_paths(self, paths, pan=True):
        wanted = set(paths)
        found = [c for c in self._cells if c.entry is not None and c.entry.path in wanted]
        if not found:
            return False
        self._set_selection(found, found[-1])
        self._focus_cell(found[-1], pan, select=False)
        return True

    def select_all(self):
        tiles = [c for c in self._order if c.kind == 'tile']
        self._set_selection(tiles, tiles[0] if tiles else None)

    def invert_selection(self):
        tiles = [c for c in self._order if c.kind == 'tile']
        self._set_selection(selection_logic.invert(self._sel, tiles), self._anchor)

    def clear_selection(self):
        self._set_selection([], None)

    def set_query(self, text):
        if text == self._query:
            return
        self._query = text
        self.on_query(text)
        self._apply_layout(False)
        self._wake()

    # ------------------------------------------------------------------ layout (search ranking + lattice placement)
    def _apply_layout(self, keep_view):
        self._computed_message = ''
        filtering = bool(self._query) and self.local_filter
        if not filtering:
            for index, cell in enumerate(self._cells):
                cell.tx, cell.ty = self._lat[index]
                cell.tvis = 1.0
            self._order = [c for c in self._cells if c.kind != 'empty']
            if len(self._order) == 1 and not self.extra_message:
                self._computed_message = 'Nothing here'
        else:
            query = self._query.casefold()
            ranked = []
            for index, cell in enumerate(self._cells):
                if cell.kind != 'tile':
                    continue
                rank = lens.rank_match(cell.entry.name_cf, query)
                if rank is not None:
                    ranked.append((rank, index, cell))
            ranked.sort(key=lambda item: (item[0], item[1]))
            found = [item[2] for item in ranked]
            for cell in self._cells:
                cell.tvis = 0.0
            for index, cell in enumerate(found):
                cell.tx, cell.ty = self._lat[index]
                cell.tvis = 1.0
            self._order = found
            if not found:
                self._computed_message = 'No matches'
        if not keep_view:
            self._pan_t = [0.0, 0.0]
            self._cancel_snap()
            if filtering and self._order:
                self._set_selection([], None)
                self._set_hover(self._order[0])
                self._kbd_lock = self._order[0]
            else:
                self._set_hover(None)
        self._wake()

    # ------------------------------------------------------------------ hover / selection / focus
    def _set_hover(self, cell):
        if cell is self._hovered:
            return
        if self._hovered is not None:
            self._hovered.thover = 0.0
        self._hovered = cell
        if cell is not None:
            cell.thover = 1.0
            cell.shine = 0.0
        self.on_hover(cell.entry if cell is not None and cell.kind == 'tile' else None)
        self._wake()

    def _set_selection(self, cells, anchor):
        for cell in self._sel:
            cell.selected = False
        self._sel = [c for c in cells if c.kind == 'tile']
        for cell in self._sel:
            cell.selected = True
        self._anchor = anchor if anchor is not None else (self._sel[-1] if self._sel else None)
        self.on_selection(self.selected_entries())
        self.queue_draw()

    def _focus_cell(self, cell, pan=True, select=True):
        """Keyboard / programmatic focus: highlight (+ select) + bring to the view centre."""
        self._kbd_lock = cell
        self._kbd_pointer = None
        self._focus = cell
        self._set_hover(cell)
        if select:
            self._set_selection([cell] if cell.kind == 'tile' else [], cell)
        if pan:
            self._pan_t = [cell.tx, cell.ty]
            self._clamp_pan()
        self._wake()

    def _press_cell(self, cell):
        for c in self._cells:
            if c.tpress:
                c.tpress = 0.0
        if cell is not None:
            cell.tpress = 1.0
        self._wake()

    # ------------------------------------------------------------------ hit testing
    def _hit(self, px, py):
        best = None
        best_d = math.inf
        shape = cfg.SHAPE
        radius = cfg.HEX_R
        for cell in self._visible:
            if cell.stot < 0.12 or cell.tvis < 0.5 or cell.kind == 'empty':
                continue
            dx = (px - cell.sx) / cell.stot
            dy = (py - cell.sy - cell.dy) / cell.stot
            if S.shape_hit(shape, radius, dx, dy):
                d = dx * dx + dy * dy
                if d < best_d:
                    best_d = d
                    best = cell
        return best

    # ------------------------------------------------------------------ pan helpers
    def _clamp_pan(self):
        limit = self._max_pan
        self._pan_t[0] = clamp(self._pan_t[0], -limit, limit)
        self._pan_t[1] = clamp(self._pan_t[1], -limit, limit)

    def _cancel_snap(self):
        if self._snap_timer:
            GLib.source_remove(self._snap_timer)
            self._snap_timer = 0

    def _schedule_snap(self):
        self._cancel_snap()
        self._snap_timer = GLib.timeout_add(SNAP_DELAY_MS, self._snap_to_nearest)

    def _snap_to_nearest(self):
        self._snap_timer = 0
        pool = [c for c in self._order if c.tvis >= 0.5]
        cell = keynav.nearest_to(pool, self._pan_t[0], self._pan_t[1])
        if cell is not None:
            self._pan_t = [cell.tx, cell.ty]
            self._clamp_pan()
            self._wake()
        return False

    # ------------------------------------------------------------------ pointer input
    @staticmethod
    def _modifiers(gesture):
        try:
            state = gesture.get_current_event_state()
        except Exception:
            return False, False
        return bool(state & Gdk.ModifierType.CONTROL_MASK), bool(state & Gdk.ModifierType.SHIFT_MASK)

    def _on_drag_begin(self, gesture, x, y):
        self._cancel_snap()
        root = self.get_root()
        if root is not None:
            root.set_focus(None)  # a click on the canvas takes keyboard focus back from the path bar
        cell = self._hit(x, y)
        button = gesture.get_current_button()
        ctrl, shift = self._modifiers(gesture)
        if button == 1 and cell is not None and cell.kind == 'tile':
            mode = 'tile'
        elif button == 1 and shift and cell is None:
            mode = 'band'
        else:
            mode = 'pan'
        self._press = {'button': button, 'cell': cell, 'moved': False, 'handled': False, 'mode': mode, 'x': x, 'y': y,
                       'pan0': list(self._pan_t), 'last': (0.0, 0.0), 'vx': 0.0, 'vy': 0.0, 'ctrl': ctrl, 'shift': shift}
        self._kbd_lock = None
        if button == 1:
            self._press_cell(cell if mode == 'tile' else None)
        if mode == 'band':
            self._band_base = list(self._sel) if ctrl else []

    def _on_drag_update(self, gesture, off_x, off_y):
        press = self._press
        if not press:
            return
        # a press on a tile may wobble up to GTK's drag threshold and is still a click (it was 6 px against GTK's 8: a click that moved
        # 7 px was neither a click nor a drag); empty space turns into a pan a little sooner
        limit = max(DRAG_THRESHOLD, clicks.drag_threshold()) if press['mode'] == 'tile' else DRAG_THRESHOLD
        if not press['moved'] and math.hypot(off_x, off_y) > limit:
            press['moved'] = True
            self._press_cell(None)
            if press['mode'] == 'pan':
                self._dragging = True
                self._set_hover(None)
                self.set_cursor_from_name('grabbing')
        if not press['moved']:
            return
        if press['mode'] == 'pan':
            self._pan_t = [press['pan0'][0] - off_x, press['pan0'][1] - off_y]
            self._clamp_pan()
            press['vx'] = 0.6 * press['vx'] + 0.4 * (press['last'][0] - off_x)
            press['vy'] = 0.6 * press['vy'] + 0.4 * (press['last'][1] - off_y)
            press['last'] = (off_x, off_y)
            self._wake()
        elif press['mode'] == 'band':
            self._band = (press['x'], press['y'], press['x'] + off_x, press['y'] + off_y)
            x0, x1 = sorted((self._band[0], self._band[2]))
            y0, y1 = sorted((self._band[1], self._band[3]))
            inside = [c for c in self._visible if c.kind == 'tile' and x0 <= c.sx <= x1 and y0 <= c.sy <= y1]
            merged = list(self._band_base) + [c for c in inside if c not in self._band_base]
            self._set_selection(merged, merged[-1] if merged else None)
            self.queue_draw()

    def _on_drag_end(self, gesture, off_x, off_y):
        press = self._press
        self._press_cell(None)
        if self._band is not None:
            self._band = None
            self.queue_draw()
        was_pan = bool(press and press['moved'] and self._dragging)
        self._dragging = False
        if press and press['moved']:
            self._press = None          # a finished drag must not keep blocking hover (the 'hover dies after a pan' bug)
        if was_pan:
            self.set_cursor_from_name(None)
            # a little glide in the direction of the throw, then snap the nearest tile to the centre
            self._pan_t = [self._pan_t[0] + press['vx'] * 6, self._pan_t[1] + press['vy'] * 6]
            self._clamp_pan()
            self._schedule_snap()
            self._wake()

    def _on_released(self, gesture, n_press, x, y):
        press = self._press
        if not press or press['handled'] or press['moved']:
            return
        press['handled'] = True
        cell = press['cell']              # the pointer stayed within the drag threshold: the click belongs to what was pressed, even if a tile
        button = press['button']          # that grows under the pointer or glides makes the hit test at release come out differently
        ctrl, shift = self._modifiers(gesture)
        ctrl = ctrl or press['ctrl']
        shift = shift or press['shift']
        if button == 1:
            self._left_click(cell, n_press, ctrl, shift, x, y)
        elif button == 2:
            if cell is not None and cell.kind == 'tile':
                self.on_middle_click(cell.entry)
        elif button == 3:
            if cell is not None and cell.kind == 'tile':
                if not cell.selected:
                    self._set_selection([cell], cell)
                self._focus = cell
                self.on_context(cell.entry, x, y)
            elif cell is None:
                self.on_context(None, x, y)

    def _left_click(self, cell, n_press, ctrl, shift, x=0.0, y=0.0):
        if cell is None:
            if not (ctrl or shift):
                self._set_selection([], None)
                self._focus = None
            self._last_click = None
            return
        if cell.kind == 'logo':
            self._focus = cell
            self._set_selection([], None)
            if n_press % 2 == 0 or self._single_click:
                self._activate(cell)
            return
        tiles = [c for c in self._order if c.kind == 'tile']
        if ctrl or shift:
            chosen, anchor = selection_logic.click(self._sel, tiles, self._anchor, cell, ctrl, shift)
            self._set_selection(chosen, anchor)
            self._focus = cell
            self._last_click = None
            return
        double = self._is_double(cell, n_press, x, y)
        self._focus = cell
        if not cell.selected or len(self._sel) != 1:
            self._set_selection([cell], cell)
        if double or self._single_click:
            self._last_click = None
            self._activate_selection()
        else:
            self._last_click = (cell.entry.path if cell.entry else None, time.monotonic(), x, y)

    def _is_double(self, cell, n_press, x, y):
        """The second click on the same tile. GTK counts presses itself, but only when both are within its distance and time; this check
        is the same idea with Hive's tolerance, and it survives a folder refresh between the two clicks (cells are rebuilt then)."""
        last, self._last_click = self._last_click, None
        if not last or not cell.entry or last[0] != cell.entry.path:
            return False
        distance, seconds = clicks.double_click_limits()
        return time.monotonic() - last[1] <= seconds and math.hypot(x - last[2], y - last[3]) <= distance * 1.5

    def _on_motion(self, controller, x, y):
        self._pointer = (x, y)
        if self._dragging or (self._press and self._press['moved']):
            return
        cell = self._hit(x, y)
        if cell is not None and cell.kind == 'empty':
            cell = None
        if self._kbd_lock is not None and cell is not self._kbd_lock:
            # the keyboard owns the highlight until the pointer really moves away
            if self._kbd_pointer is None:
                self._kbd_pointer = (x, y)
                return
            if math.hypot(x - self._kbd_pointer[0], y - self._kbd_pointer[1]) < KBD_SLACK:
                return
        self._kbd_pointer = None
        self._kbd_lock = None
        self._set_hover(cell)
        self.set_cursor_from_name('pointer' if cell is not None else None)

    def _rehover(self):
        """Tiles moved under a stationary pointer (pan glide, snap, scroll): work out what is under it now."""
        if self._pointer is None or self._dragging or self._kbd_lock is not None or (self._press and self._press['moved']):
            return
        cell = self._hit(*self._pointer)
        if cell is not None and cell.kind == 'empty':
            cell = None
        self._set_hover(cell)
        self.set_cursor_from_name('pointer' if cell is not None else None)

    def _on_leave(self, controller):
        self._pointer = None
        if self._kbd_lock is None and not self._dragging:
            self._set_hover(None)
        self.set_cursor_from_name(None)

    def _on_scroll(self, controller, dx, dy):
        self._cancel_snap()
        self._set_hover(None)
        self._kbd_lock = None
        self._pan_t[0] += dx * SCROLL_STEP
        self._pan_t[1] += dy * SCROLL_STEP
        self._clamp_pan()
        self._schedule_snap()
        self._wake()
        return True

    # ------------------------------------------------------------------ drag and drop
    def _on_drag_prepare(self, source, x, y):
        press = self._press
        cell = self._hit(x, y)
        if cell is None or cell.kind != 'tile' or cell.entry.special in PLACE_SPECIALS or not cell.entry.path:
            return None
        if press is not None and press.get('mode') != 'tile':
            return None
        if not cell.selected:
            self._set_selection([cell], cell)
        paths = [c.entry.path for c in self._sel if c.entry.special != 'trashed' and c.entry.path]
        if not paths:
            return None
        self._drag_paths = paths
        files = Gdk.FileList.new_from_list([Gio.File.new_for_path(p) for p in paths])
        return Gdk.ContentProvider.new_for_value(GObject.Value(Gdk.FileList.__gtype__, files))

    def _on_dnd_begin(self, source, drag):
        self._press_cell(None)
        if self._press:
            self._press['moved'] = True
        try:
            cell = self._sel[0] if self._sel else None
            if cell is not None and self._renderer is not None:
                texture = render.surface_to_texture(self._renderer.sprite_surface(self, cell))
                Gtk.DragIcon.set_from_paintable(drag, texture, int(cfg.BOX / 2), int(cfg.BOX / 2))
        except Exception as exc:
            log_warn(f'no drag icon: {exc!r}')

    def _on_dnd_end(self, source, drag, delete_data):
        self._drag_paths = []
        self._press = None
        self._dragging = False
        self._on_drop_leave(None)

    def _drop_cell(self, x, y):
        cell = self._hit(x, y)
        if cell is not None and cell.kind == 'logo':
            return cell                        # the centre tile = the folder you are in: dropping on it moves the items one level UP
        if cell is not None and cell.kind == 'tile' and cell.entry.is_dir and (cell.entry.special is None or (cell.entry.special in PLACE_SPECIALS and cell.entry.path)) \
                and not cell.selected:
            return cell
        return None

    def _on_drop_motion(self, target, x, y):
        cell = self._drop_cell(x, y)
        self._kbd_lock = None
        self._set_hover(cell)
        return Gdk.DragAction.MOVE if self._drag_paths else Gdk.DragAction.COPY

    def _on_drop_leave(self, target):
        if self._hovered is not None and not self._dragging:
            self._set_hover(None)

    def _on_drop(self, target, value, x, y):
        try:
            paths = [f.get_path() for f in value.get_files() if f.get_path()]
        except Exception as exc:
            log_error(f'drop failed: {exc!r}')
            return False
        if not paths:
            return False
        drop = target.get_current_drop()
        drag = drop.get_drag() if drop is not None else None
        copy = True
        if drag is not None:
            copy = bool(drag.get_selected_action() & Gdk.DragAction.COPY)
        cell = self._drop_cell(x, y)
        self._set_hover(None)
        target = None if cell is None else ('up' if cell.kind == 'logo' else cell.entry)
        self.on_drop(paths, target, copy)
        return True

    # ------------------------------------------------------------------ activation
    def _open_folder_tile(self, cell):
        """A clicked folder swings fully open and stays open until the new listing replaces the tiles."""
        if cfg.FOLDER_PEEK > 0 and cell.kind == 'tile' and cell.entry is not None and cell.entry.is_dir and not cell.entry.special:
            cell.opened = True
            self._wake()
            GLib.timeout_add(1600, lambda c=cell: (setattr(c, 'opened', False), self.queue_draw(), GLib.SOURCE_REMOVE)[2])

    def _activate(self, cell):
        if cell.kind == 'logo':
            self.on_activate(None)
        elif cell.kind == 'tile':
            self._open_folder_tile(cell)
            self.on_activate(cell.entry)

    def _activate_selection(self):
        entries = self.selected_entries()
        if len(entries) == 1:
            for cell in self._order:
                if cell.kind == 'tile' and cell.entry is entries[0]:
                    self._open_folder_tile(cell)
            self.on_activate(entries[0])
        elif entries:
            self.on_activate_many(entries)

    # ------------------------------------------------------------------ keyboard
    def on_key(self, keyval, state):
        """Handle a key press from the window. Returns True when the key was used."""
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
        shift = bool(state & Gdk.ModifierType.SHIFT_MASK)
        alt = bool(state & Gdk.ModifierType.ALT_MASK)

        if keyval == Gdk.KEY_BackSpace:
            if self._query:
                self.set_query(self._query[:-1])
            else:
                self.on_up()
            return True
        if keyval == Gdk.KEY_Escape:
            if self._query:
                self.set_query('')
                return True
            if self._sel or self._focus is not None:
                self._set_selection([], None)
                self._focus = None
                self._set_hover(None)
                return True
            return False
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_ISO_Enter):
            if len(self._sel) > 1:
                self._activate_selection()
                return True
            cell = self._hovered or self._focus
            if cell is not None:
                if cell.kind == 'tile' and not cell.selected:
                    self._set_selection([cell], cell)
                self._activate(cell)
                return True
            if self._query and self._order:
                self._activate(self._order[0])
                return True
            return False
        if keyval == Gdk.KEY_Menu or (keyval == Gdk.KEY_F10 and shift):
            cell = self._hovered or self._focus
            if cell is not None and cell.kind == 'tile':
                if not cell.selected:
                    self._set_selection([cell], cell)
                self.on_context(cell.entry, cell.sx, cell.sy)
            else:
                self.on_context(None, self._width / 2, self._height / 2)
            return True

        pool = self._order
        if not pool:
            return False
        current = self._focus or self._hovered
        if current is not None and current not in pool:
            current = None

        arrows = {
            Gdk.KEY_Left: (-1, 0), Gdk.KEY_Right: (1, 0), Gdk.KEY_Up: (0, -1), Gdk.KEY_Down: (0, 1),
            Gdk.KEY_KP_Left: (-1, 0), Gdk.KEY_KP_Right: (1, 0), Gdk.KEY_KP_Up: (0, -1), Gdk.KEY_KP_Down: (0, 1),
        }
        if keyval in arrows and not alt:
            dx, dy = arrows[keyval]
            if current is None:
                self._focus_cell(pool[0])
                return True
            target = keynav.leap_from(pool, current, dx, dy, keynav.LEAP_STEPS if ctrl else 1)
            if target is not None:
                self._move_focus(target, extend=shift)
            return True
        if keyval in (Gdk.KEY_Page_Up, Gdk.KEY_Page_Down):
            direction = -1 if keyval == Gdk.KEY_Page_Up else 1
            if current is None:
                self._focus_cell(pool[0])
                return True
            target = keynav.leap_from(pool, current, 0, direction, keynav.PAGE_STEPS)
            if target is not None:
                self._move_focus(target, extend=shift)
            return True
        if keyval == Gdk.KEY_Home:
            self._move_focus(pool[0], extend=shift)
            return True
        if keyval == Gdk.KEY_End:
            self._move_focus(pool[-1], extend=shift)
            return True
        if keyval in (Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab):
            backwards = keyval == Gdk.KEY_ISO_Left_Tab or shift
            target = keynav.cycle(pool, current, -1 if backwards else 1)
            if target is not None:
                self._move_focus(target)
            return True

        # anything printable starts / extends the search
        if not ctrl and not alt:
            code = Gdk.keyval_to_unicode(keyval)
            if code >= 32 and code != 127:
                char = chr(code)
                if char.isprintable() and not (char == ' ' and not self._query):
                    self.set_query(self._query + char)
                    return True
        return False

    def _move_focus(self, target, extend=False):
        if extend and target.kind == 'tile':
            tiles = [c for c in self._order if c.kind == 'tile']
            anchor = self._anchor or self._focus
            self._set_selection(selection_logic.range_between(tiles, anchor, target), anchor)
            self._focus_cell(target, True, select=False)
        else:
            self._focus_cell(target)

    # ------------------------------------------------------------------ frame loop
    def _wake(self):
        self._idle = 0
        if not self._tick_id:
            self._last_time = 0
            self._tick_id = self.add_tick_callback(self._on_tick)
        self.queue_draw()

    def _on_tick(self, widget, clock):
        began = time.perf_counter()
        try:
            keep = self._tick(clock.get_frame_time())
        except Exception as exc:  # a broken frame must never kill the app
            log_error(f'frame error: {exc!r}')
            keep = False
        self._last_tick_ms = (time.perf_counter() - began) * 1000
        if not keep:
            self._tick_id = 0
            self._release_offscreen()                  # everything settled: tiles that are not on screen give their pixels back
        return keep

    def release_all_pixels(self):
        """Release memory now: EVERY tile (also the visible ones) drops its composed thumbnail, textures and caption; they are rebuilt
        from the thumbnail cache / disk cache on the next frame. Returns how many tiles let go."""
        count = 0
        for cell in self._cells:
            if cell.kind == 'tile' and (cell.thumb is not None or cell.thumb_tex is not None or cell.label is not None or cell.label_tex is not None):
                cell.thumb = cell.thumb_tex = None
                cell.label = cell.label_tex = None
                cell.thumb_state = 0
                count += 1
        return count

    def _release_offscreen(self):
        """Memory: every tile that was ever on screen kept a composed thumbnail, its texture copy and its caption texture (~200 KB)
        for as long as the folder stayed open (performance logs: +100-130 MB after browsing a 1,600-photo folder). When the view
        has settled, tiles that are NOT drawn lose those pixels, the ones farthest from the view first, down to the resource
        profile's `keep_tiles`. They are rebuilt in ~0.2 ms from the thumbnail cache when they come back into view."""
        keep = resources.plan(runtime.options)['keep_tiles']
        shown = {id(cell) for cell in self._visible}
        held = [c for c in self._cells if c.kind == 'tile' and id(c) not in shown
                and (c.thumb is not None or c.thumb_tex is not None or c.label is not None or c.label_tex is not None)]
        if len(held) <= keep:
            return 0
        px, py = self._pan
        held.sort(key=lambda c: (c.lx - px) ** 2 + (c.ly - py) ** 2, reverse=True)
        released = held[:len(held) - keep]
        for cell in released:
            cell.thumb = cell.thumb_tex = None
            cell.label = cell.label_tex = None
            cell.thumb_state = 0
        perf.count('tiles_released', len(released))
        from . import memory
        memory.schedule_trim(resources.plan(runtime.options)['trim_ms'])
        return len(released)

    def _tick(self, now_us):
        """Port of the animation + fisheye part of HiveOverlay._tick. Returns False once everything has settled."""
        if self._last_time == 0:
            self._last_time = now_us
        dt = min(0.05, max(0.0, (now_us - self._last_time) / 1e6))
        self._last_time = now_us
        width = self.get_width()
        height = self.get_height()
        if width != self._width or height != self._height:
            self._width, self._height = width, height
            self._idle = 0
        if width <= 0 or height <= 0:
            return True
        text_scale = self.query_text_scale()
        if text_scale != self._text_scale:
            self._text_scale = text_scale
            for cell in self._cells:
                cell.label = cell.label_tex = None          # captions are redrawn at the new real scale
        scale_factor = max(1, self.get_scale_factor())
        if scale_factor != self._device_scale or self._renderer is None:
            self._device_scale = scale_factor
            if self._renderer is None:
                self.set_renderer(self._renderer_name)
            else:
                self.reset_caches()

        speed = cfg.ANIM_SPEED
        moving = False
        follow = 1 - math.exp(-(38 if self._dragging else 11) * dt)
        for axis in (0, 1):
            delta = self._pan_t[axis] - self._pan[axis]
            if abs(delta) > 0.05:
                self._pan[axis] += delta * follow
                moving = True
            else:
                self._pan[axis] = self._pan_t[axis]
        if self._appear != self._appear_t:
            gap = self._appear_t - self._appear
            self._appear += gap * (1 - math.exp(-7 * dt * speed))
            if abs(self._appear_t - self._appear) < 0.003:
                self._appear = self._appear_t
            moving = True

        self._r0 = 330.0 * cfg.ZOOM * cfg.TILE_SIZE
        r0 = self._r0
        smin = cfg.SMIN
        hover_scale = cfg.HOVER_SCALE
        ease_hover = 1 - math.exp(-16 * dt * cfg.HOVER_SPEED)
        ease_layout = 1 - math.exp(-9 * dt)
        ccx = width / 2
        ccy = height / 2
        pan_x, pan_y = self._pan
        kd = self._kd
        appear = self._appear
        anim = cfg.OPEN_ANIM
        reach = (math.hypot(width, height) / 2 + cfg.BOX) / smin   # dm >= smin * d, so nothing further can reach the screen
        project = lens.project
        visible = []

        for cell in self._cells:
            vx = cell.lx - pan_x
            vy = cell.ly - pan_y
            if abs(vx) > reach or abs(vy) > reach:
                cell.lx, cell.ly, cell.vis, cell.hover = cell.tx, cell.ty, cell.tvis, cell.thover
                cell.stot = 0.0
                continue
            if cell.lx != cell.tx or cell.ly != cell.ty:
                if abs(cell.tx - cell.lx) > 0.05 or abs(cell.ty - cell.ly) > 0.05:
                    cell.lx += (cell.tx - cell.lx) * ease_layout
                    cell.ly += (cell.ty - cell.ly) * ease_layout
                    moving = True
                else:
                    cell.lx, cell.ly = cell.tx, cell.ty
                vx = cell.lx - pan_x
                vy = cell.ly - pan_y
            if cell.vis != cell.tvis:
                if abs(cell.tvis - cell.vis) > 0.004:
                    cell.vis += (cell.tvis - cell.vis) * (1 - math.exp(-12 * dt * speed))
                    moving = True
                else:
                    cell.vis = cell.tvis
            if cell.hover != cell.thover:
                if abs(cell.thover - cell.hover) > 0.004:
                    cell.hover += (cell.thover - cell.hover) * ease_hover
                    moving = True
                else:
                    cell.hover = cell.thover
            if cell.press != cell.tpress:
                if abs(cell.tpress - cell.press) > 0.003:
                    cell.press += (cell.tpress - cell.press) * ease_hover
                    moving = True
                else:
                    cell.press = cell.tpress
            if cell.shine < 1:
                cell.shine = min(1.0, cell.shine + dt * 1.6)
                moving = True

            # ---- the fisheye (the same formulas as the launcher's _tick)
            k, s, d = project(vx, vy, r0, smin)
            scale = min(1.0, s * 1.1) * (1 + (hover_scale - 1) * cell.hover) * (1 - cfg.PRESS_DEPTH * cell.press)
            stagger = clamp01(appear * (1 + kd * 0.24) - cell.ring * 0.24)
            if stagger >= 1.0:
                total = scale * cell.vis
                alpha = clamp01(cell.vis * 2)
                cell.rot = 0.0
                cell.dy = 0.0
            elif anim == 'fade':
                total = scale * cell.vis * (0.88 + 0.12 * stagger)
                alpha = clamp01(stagger * 1.4) * clamp01(cell.vis * 2)
            elif anim == 'zoom':
                total = scale * cell.vis * (0.15 + 0.85 * stagger)
                alpha = clamp01(stagger * 1.6) * clamp01(cell.vis * 2)
            elif anim == 'spin':
                total = scale * cell.vis * (0.35 + 0.65 * stagger)
                alpha = clamp01(stagger * 2) * clamp01(cell.vis * 2)
                cell.rot = (1 - stagger) * math.pi
            elif anim == 'rise':
                total = scale * cell.vis * (0.9 + 0.1 * stagger)
                alpha = clamp01(stagger * 1.8) * clamp01(cell.vis * 2)
                cell.dy = (1 - stagger) ** 2 * 50
            else:  # pop
                total = scale * cell.vis * max(0.0, S.ease_out_back(stagger))
                alpha = clamp01(cell.vis * 2)
            if cell.kind == 'empty':
                alpha *= 0.9
            sx = ccx + vx * k
            sy = ccy + vy * k
            radius = cfg.HEX_R * total
            if total < MIN_VISIBLE_SCALE or sx < -radius or sx > width + radius or sy < -radius or sy > height + radius:
                cell.stot = 0.0
                continue
            cell.sx = sx
            cell.sy = sy
            cell.stot = total
            cell.ltot = total / max(0.2, (1 + (hover_scale - 1) * cell.hover) * (1 - cfg.PRESS_DEPTH * cell.press))
            cell.alpha = alpha
            visible.append(cell)

        self._visible = visible
        self._request_thumbs()
        self.queue_draw()
        if not moving and self._was_moving:
            self._rehover()
        self._was_moving = moving
        if moving:
            self._idle = 0
            return True
        self._idle += 1
        return self._idle <= 3

    # ------------------------------------------------------------------ thumbnails
    def _request_thumbs(self):
        loader = self.thumbs
        if loader is None:
            return
        requested = 0
        composed = 0
        ss = self._renderer.sprite_scale(self._device_scale) if self._renderer else 1
        for cell in self._visible:
            entry = cell.entry
            if entry is None or cell.thumb is not None or cell.thumb_state or cell.stot < 0.45:
                continue
            if entry.is_dir or not thumbs_mod.wants_thumb(entry):
                cell.thumb_state = 1
                continue
            cached = loader.cached(entry.path, entry.mtime)
            if cached is not None:
                if composed < THUMBS_PER_FRAME:
                    cell.thumb = compose_thumb(cached, ss)
                    composed += 1
                continue
            if loader.failed(entry.path, entry.mtime):
                cell.thumb_state = 1
            elif requested < THUMB_REQUESTS_PER_FRAME:
                loader.request(entry.path, entry.mtime, entry.thumb_path)
                requested += 1

    def thumb_ready(self, path, mtime, surface):
        """Called by the ThumbLoader on the main loop."""
        if surface is None:
            return
        ss = self._renderer.sprite_scale(self._device_scale) if self._renderer else 1
        for cell in self._cells:
            if cell.entry is not None and cell.entry.path == path and cell.thumb is None:
                cell.thumb = compose_thumb(surface, ss)
                cell.thumb_tex = None
        self.queue_draw()

    # ------------------------------------------------------------------ drawing
    def do_snapshot(self, snapshot):
        width = self.get_width()
        height = self.get_height()
        if width <= 0 or height <= 0:
            return
        if self._renderer is None:
            self._device_scale = max(1, self.get_scale_factor())
            self.set_renderer(self._renderer_name)
        began = time.perf_counter()
        try:
            self._renderer.draw(snapshot, self, width, height)
        except Exception as exc:
            log_error(f'{self._renderer.name} renderer failed: {exc!r}')
            if self._renderer.name != 'cairo':
                self.fallback_reason = repr(exc)
                self._renderer_name = 'cairo'
                self.set_renderer('cairo')
        self._record(began)

    def _record(self, began):
        draw_ms = (time.perf_counter() - began) * 1000
        now = time.perf_counter()
        frame_ms = (now - self._meter['last']) * 1000 if self._meter['last'] else 0.0
        self._meter['last'] = now
        if frame_ms > 250:
            frame_ms = 0.0  # a gap between animations, not a slow frame
        if perf.enabled:
            perf.frame('hive_draw', draw_ms)
            perf.frame('hive_tick', self._last_tick_ms)
            if frame_ms:
                perf.frame('hive_frame_interval', frame_ms)
        if self.samples is not None and frame_ms:
            self.samples.append((self._last_tick_ms, draw_ms, frame_ms))
        if self.meter_on:
            meter = self._meter
            meter['tick'] += self._last_tick_ms
            meter['draw'] += draw_ms
            meter['frame'] += frame_ms
            meter['n'] += 1
            if meter['n'] >= 20:
                n = meter['n']
                self.on_meter(f'{self.renderer_name}: tick {meter["tick"] / n:.1f} ms · draw {meter["draw"] / n:.1f} ms · '
                              f'frame {meter["frame"] / n:.1f} ms · {len(self._visible)} tiles'
                              + (f' · fallback ({self.fallback_reason[:40]})' if self.fallback_reason else ''))
                meter.update(tick=0.0, draw=0.0, frame=0.0, n=0)
