# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The Grid view: the icon grid Nautilus calls "Grid" (a big picture with the name under it, as many columns as fit). It is the List view
# with a Gtk.GridView instead of a Gtk.ListView, so everything else is shared: selection (click, Ctrl / Shift, rubber band), drag and drop,
# context menus, type-to-search, thumbnails, tags, the drawn or themed icons and the row animations. What is new here is the tile, the
# zoom levels (Ctrl + mouse wheel, Ctrl + / Ctrl -, Preferences) and the arrow keys moving over a two-dimensional grid.

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Gdk', '4.0')
gi.require_version('Pango', '1.0')
from gi.repository import Gdk, GLib, Gtk, Pango  # noqa: E402

from . import fallbackicons, viewlogic  # noqa: E402
from .slide import SlideBox  # noqa: E402
from .listview import ListBrowser, _origin, modified_text, size_text, tag_markup, type_label  # noqa: E402

KEYS = {Gdk.KEY_Left: 'left', Gdk.KEY_KP_Left: 'left', Gdk.KEY_Right: 'right', Gdk.KEY_KP_Right: 'right',
        Gdk.KEY_Up: 'up', Gdk.KEY_KP_Up: 'up', Gdk.KEY_Down: 'down', Gdk.KEY_KP_Down: 'down',
        Gdk.KEY_Page_Up: 'pageup', Gdk.KEY_Page_Down: 'pagedown', Gdk.KEY_Home: 'home', Gdk.KEY_End: 'end'}


class GridBrowser(ListBrowser):
    __gtype_name__ = 'HiveGridBrowser'

    fits_columns = False

    def __init__(self, options):
        super().__init__(options)
        self.renderer_name = 'grid'
        zoom = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.VERTICAL)
        zoom.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        zoom.connect('scroll', self._on_scroll)
        self.view.add_controller(zoom)
        adjustment = self.scroller.get_hadjustment() if self.scroller is not None else None
        if adjustment is not None:
            adjustment.connect('notify::page-size', self._fit_columns)       # the width changed: re-fit the column cap

    # ------------------------------------------------------------------ what differs from the list: no header, a grid, tiles
    def _build_header(self):
        self._grips = {}
        self._head_wrap = {}
        self._grip_drag = None
        self.header = None

    def refresh_headers(self):
        pass

    def apply_col_widths(self):
        """(Called when shared view options change, e.g. another pane zoomed.) The grid has no columns; it re-sizes its tiles instead."""
        zoom = tuple(self.options.get(k) for k in ('grid_zoom', 'grid_caption', 'grid_spacing', 'grid_name_lines', 'grid_thumbnails'))
        if zoom != getattr(self, '_applied_zoom', None):
            self._applied_zoom = zoom
            self._fit_columns()
            for tile, item in list(self._bound.items()):
                self._fill(tile, item)

    def _make_view(self, factory):
        view = Gtk.GridView.new(self._sel_model, factory)
        view.add_css_class('hive-grid')
        view.set_min_columns(1)
        self._cap = viewlogic.GRID_COLUMN_START
        self._cap_idle = 0
        view.set_max_columns(self._cap)
        return view

    def _viewport_width(self):
        adjustment = self.scroller.get_hadjustment() if self.scroller is not None else None
        width = adjustment.get_page_size() if adjustment is not None else 0
        return width or self.get_width()

    def _fit_columns(self, *_args):
        """Keep the grid's column cap at 'what fits' (see viewlogic.column_cap). Applied in an idle: changing it while GTK is in the
        middle of an allocation would queue another layout pass from inside one."""
        if self._cap_idle or viewlogic.column_cap(self._viewport_width(), self.metrics()[1]) == self._cap:
            return

        def apply():
            self._cap_idle = 0
            cap = viewlogic.column_cap(self._viewport_width(), self.metrics()[1])
            if cap != self._cap:
                self._cap = cap
                self.view.set_max_columns(cap)
            return GLib.SOURCE_REMOVE
        self._cap_idle = GLib.idle_add(apply)

    def metrics(self):
        return viewlogic.grid_metrics(self.options.get('grid_zoom', 'medium'), self.options.get('grid_spacing', 'normal'),
                                      self.options.get('grid_name_lines', 'auto'))

    def _thumb_texture(self, entry):
        if not self.options.get('grid_thumbnails', True):
            return None                                    # icons only: no thumbnails are requested or shown
        return super()._thumb_texture(entry)

    def _icon_px(self):
        return self.metrics()[0]

    def _row_px(self):
        return self.metrics()[2]

    def _count_ready(self, key, text):
        pass                                           # tiles show no item counts

    def _setup(self, factory, list_item):
        icon_px, width, height, lines = self.metrics()
        tile = SlideBox(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        tile.add_css_class('hive-list-row')
        tile.add_css_class('hive-tile')
        tile.set_size_request(width, height)
        tile.set_halign(Gtk.Align.CENTER)
        tile.set_valign(Gtk.Align.START)
        holder = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        holder.set_halign(Gtk.Align.CENTER)
        holder.set_margin_top(6)
        holder.set_size_request(icon_px, icon_px)
        icon = Gtk.Image()
        icon.set_pixel_size(icon_px)
        glyph = fallbackicons.EntryGlyph(icon_px)
        glyph.set_visible(False)
        holder.append(icon)
        holder.append(glyph)
        tile.append(holder)
        self._glyphs[tile] = glyph
        name = Gtk.Label(label='')
        name.set_justify(Gtk.Justification.CENTER)
        name.set_wrap(True)
        name.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        name.set_lines(lines)
        name.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        name.set_max_width_chars(1)
        name.set_size_request(width - 12, -1)
        name.set_halign(Gtk.Align.CENTER)
        sub = Gtk.Label(label='')
        sub.set_ellipsize(Pango.EllipsizeMode.START)
        sub.set_size_request(width - 12, -1)
        sub.add_css_class('hive-cell-sub')
        dots = Gtk.Label(label='')
        dots.set_use_markup(True)
        tile.append(name)
        tile.append(dots)
        tile.append(sub)
        self._parts[tile] = (icon, name, sub, dots, None, None, None, None, None)
        list_item.set_child(tile)

    def _fill(self, tile, item):
        icon, name, sub, dots = self._parts[tile][:4]
        entry = item.entry
        icon_px, width, height, lines = self.metrics()
        tile.set_size_request(width, height)
        tile.get_first_child().set_size_request(icon_px, icon_px)
        name.set_size_request(width - 12, -1)
        sub.set_size_request(width - 12, -1)
        name.set_lines(lines)
        self._apply_icon(tile, icon, entry, icon_px)
        name.set_text(entry.name)
        caption = entry.subtitle or self.caption_for(entry)
        sub.set_text(caption)
        sub.set_visible(bool(caption))
        markup = tag_markup(item.tags)
        dots.set_markup(markup)
        dots.set_visible(bool(markup))
        tile.set_tooltip_text(entry.path or entry.name)
        if self._cursor_shown and self._cursor is not None and 0 <= self._cursor < len(self._order) and self._order[self._cursor] is entry:
            tile.add_css_class('hive-cursor')
        else:
            tile.remove_css_class('hive-cursor')
        if entry.hidden:
            tile.add_css_class('hidden-file')
        else:
            tile.remove_css_class('hidden-file')

    def caption_for(self, entry):
        """The optional second line under the name (option `grid_caption`: none / size / modified / type)."""
        mode = self.options.get('grid_caption', 'none')
        if mode == 'size':
            return '' if entry.is_dir else size_text(entry)
        if mode == 'modified':
            return modified_text(entry.mtime) if entry.mtime else ''
        if mode == 'type':
            return type_label(entry)
        return ''

    # ------------------------------------------------------------------ zoom
    def set_zoom(self, zoom):
        zoom = zoom if zoom in viewlogic.GRID_ZOOMS else 'medium'
        if zoom == self.options.get('grid_zoom', 'medium'):
            return
        self.options['grid_zoom'] = zoom
        self.reset_caches()
        self.on_columns()                              # the window saves the option and updates the other grid views

    def zoom_by(self, direction):
        self.set_zoom(viewlogic.cycle_zoom(self.options.get('grid_zoom', 'medium'), direction))

    def _on_scroll(self, controller, dx, dy):
        state = controller.get_current_event_state()
        if not state & Gdk.ModifierType.CONTROL_MASK:
            return False
        self.zoom_by(-1 if dy > 0 else 1)
        return True

    # ------------------------------------------------------------------ keyboard: arrows move over rows AND columns
    def columns(self):
        """Tiles per row right now, measured from the tiles on screen."""
        placed = []
        for tile in list(self._bound):
            if tile.get_mapped():                      # GTK also keeps tiles that were never placed (y = 0): they are no row
                placed.append((_origin(tile, self.view)[1],))
        return viewlogic.columns_from_rows(placed)

    def _intro_columns(self):
        """Tiles per row, estimated from the width (tiles are not laid out yet when the first ones are bound)."""
        try:
            width = self.scroller.get_width() if self.scroller is not None else 0
            return max(1, int(width // max(1, self.metrics()[1]))) if width > 0 else 6
        except Exception:
            return 6

    def _slide_geometry(self):
        return self._intro_columns(), self.metrics()[1], self.metrics()[2]

    def _page_rows(self):
        height = self.scroller.get_height() if self.scroller is not None else 0
        return max(1, int(height // max(1, self.metrics()[2])) - 1)

    def on_key(self, keyval, state):
        key = KEYS.get(keyval)
        if key == 'left' and not self._order and not self._query and not state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK):
            self.on_up()                                       # an empty folder: Left goes to the parent like in the other views
            return True
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
        shift = bool(state & Gdk.ModifierType.SHIFT_MASK)
        alt = bool(state & Gdk.ModifierType.ALT_MASK)
        if key is not None and not alt and self._order:
            current = self._cursor if self._cursor is not None else (self._sel_get() or [None])[-1]
            target = viewlogic.grid_move(current, key, self.columns(), len(self._order), self._page_rows())
            if target is None:
                return True
            if ctrl and not shift and key not in ('home', 'end'):         # Ctrl + arrows: move the outline only, Ctrl + Space then toggles
                self._cursor = target
                self._cursor_shown = True
                self._reveal(target)
                self._mark_cursor()
                return True
            self._move(target, shift)
            return True
        return super().on_key(keyval, state)
