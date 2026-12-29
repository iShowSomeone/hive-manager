# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The Columns view (Miller columns, as in the macOS Finder, ranger or Files' column mode): one column per folder on the way to the
# current location, then - to the right of the current column - what the selected item is: a folder's contents (one more column) or a
# file's preview. The strip scrolls sideways.
#
# How it fits the Pane: the CURRENT column is the ListBrowser's own list (so selection, rubber band, drag and drop, context menu,
# type-to-search, tags, thumbnails and keys are all inherited and the Pane keeps working on the folder it navigated to). The columns
# to the left (ancestors) and the one to the right (selected folder) are light read-only lists; clicking an item in one of them tells
# the Pane to open that column's folder with the item selected (on_navigate), which makes it the current column.
#   Up / Down  move in the current column     Left  parent folder (the strip moves left)
#   Right      enter the selected folder and select its first item     Enter / double-click  open

import time

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Gdk', '4.0')
gi.require_version('Pango', '1.0')
from gi.repository import Gdk, Gio, GLib, GObject, Gtk, Pango  # noqa: E402

from . import fallbackicons, fs, viewlogic  # noqa: E402
from .slide import SlideBox  # noqa: E402
from .listview import EntryItem, ListBrowser, tag_markup  # noqa: E402
from .log import log_warn  # noqa: E402
from .sorting import sort_entries  # noqa: E402


def make_grip(browser):
    """The thin handle on the right edge of a column: dragging it sets the width of ALL columns (option `miller_width`).
    The handle itself MOVES while the columns grow, so the pointer is tracked in the coordinates of the stationary view (never in the
    handle's own) and, because every column to its left grows too, the width change is the pointer movement divided by the number of
    columns before the handle (otherwise the handle runs away from the pointer, flickers and the drag feels random)."""
    grip = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    grip.add_css_class('hive-miller-grip')
    grip.set_size_request(viewlogic.MILLER_GRIP_W, -1)
    grip.set_vexpand(True)
    grip.set_cursor_from_name('col-resize')
    state = {'start': viewlogic.MILLER_DEFAULT_W, 'pointer': 0.0, 'count': 1, 'local': 0.0, 'last': None}

    def to_view(widget, x, y):
        try:
            from .render import Graphene
            ok, point = widget.compute_point(browser, Graphene.Point().init(x, y))
            if ok:
                return point.x
        except Exception:
            pass
        return None

    def begin(_gesture, x, _y):
        state['start'] = browser.column_width()
        state['local'] = x
        state['pointer'] = to_view(grip, x, 0)
        state['last'] = None
        left = None
        try:
            from .render import Graphene
            ok, point = grip.compute_point(browser.strip, Graphene.Point().init(0, 0))
            left = point.x if ok else None
        except Exception:
            pass
        state['count'] = viewlogic.miller_columns_before(left, state['start']) if left is not None else 1

    def update(_gesture, dx, _dy):
        now = to_view(grip, state['local'] + dx, 0)
        if now is None or state['pointer'] is None:
            now, moved = dx, dx                          # no coordinate mapping: the handle's own offset
        else:
            moved = now - state['pointer']
        width = viewlogic.miller_drag_width(state['start'], moved, state['count'])
        if width == state['last']:
            return
        state['last'] = width
        browser.options['miller_width'] = width
        browser.apply_col_widths()

    def end(_gesture, _dx, _dy):
        browser.on_columns()                              # the window saves the width and lets the other Columns views follow
    drag = Gtk.GestureDrag.new()
    drag.set_button(1)
    drag.connect('drag-begin', begin)
    drag.connect('drag-update', update)
    drag.connect('drag-end', end)
    grip.add_controller(drag)
    return grip


class _Side:
    """A read-only column: the contents of one folder. `highlight` is the item on the way to the current folder."""

    def __init__(self, browser, path, animate=False):
        self.animate = animate               # only a column that newly APPEARS (the one to the right of the current) fades in, once
        self.intro_until = 0.0
        self.browser = browser
        self.path = path
        self.entries = []
        self.highlight = None
        self.bound = {}                     # row -> EntryItem
        self.loaded_at = 0.0
        self.lister = fs.DirLister()
        self._quiet = 0
        self._token = 0
        self.store = Gio.ListStore.new(EntryItem)
        self.model = Gtk.SingleSelection.new(self.store)
        self.model.set_autoselect(False)
        self.model.set_can_unselect(True)
        factory = Gtk.SignalListItemFactory()
        factory.connect('setup', lambda _f, li: browser.setup_row(li))
        factory.connect('bind', self._bind)
        factory.connect('unbind', lambda _f, li: self.bound.pop(li.get_child(), None))
        factory.connect('teardown', self._teardown)
        self.view = Gtk.ListView.new(self.model, factory)
        self.view.add_css_class('hive-list')
        self.view.add_css_class('hive-miller-list')
        self.view.connect('activate', self._on_activate)
        self.message = Gtk.Label(label='')
        self.message.add_css_class('hive-empty')
        self.scroller = Gtk.ScrolledWindow()
        self.scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.scroller.add_css_class('hive-list-scroll')
        self.scroller.set_child(self.view)
        self.pages = Gtk.Stack()
        self.pages.add_css_class('hive-miller-col')
        self.pages.set_vexpand(True)
        self.pages.set_hexpand(False)
        self.pages.add_named(self.scroller, 'list')
        self.pages.add_named(self.message, 'msg')
        self.widget = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)       # the column and its resize handle
        self.widget.set_vexpand(True)
        self.widget.append(self.pages)
        self.widget.append(make_grip(browser))
        click = Gtk.GestureClick.new()
        click.set_button(0)
        click.connect('pressed', self._on_press)
        self.view.add_controller(click)
        source = Gtk.DragSource.new()
        source.set_actions(Gdk.DragAction.COPY | Gdk.DragAction.MOVE)
        source.connect('prepare', self._on_drag_prepare)
        self.view.add_controller(source)
        try:
            target = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY | Gdk.DragAction.MOVE)
        except TypeError:
            target = Gtk.DropTarget.new(Gdk.FileList.__gtype__, Gdk.DragAction.COPY | Gdk.DragAction.MOVE)
        target.connect('drop', self._on_drop)
        self.view.add_controller(target)
        self.apply_width()

    # ---- content
    def apply_width(self):
        self.pages.set_size_request(self.browser.column_width(), -1)

    def load(self, highlight=None):
        self.highlight = highlight
        self._token += 1
        token = self._token
        self.lister.list(self.path, lambda entries: self._loaded(token, entries),
                         lambda message: self._failed(token, message))

    def _loaded(self, token, entries):
        if token != self._token:
            return
        options = self.browser.options
        if not options.get('show_hidden'):
            entries = [e for e in entries if not e.hidden]
        key, desc = self.browser.sort_spec()
        self.entries = sort_entries(entries, key, desc, options.get('folders_first', True))
        if self.animate:
            self.animate = False                                  # a reload of the same column (selection, refresh) never fades again
            self.intro_until = time.monotonic() + 0.35
        self._quiet += 1
        try:
            self.store.splice(0, self.store.get_n_items(), [EntryItem(e) for e in self.entries])
        finally:
            self._quiet -= 1
        self.loaded_at = time.monotonic()
        self.pages.set_visible_child_name('list' if self.entries else 'msg')
        self.message.set_text('Empty folder')
        self.mark(self.highlight)

    def _failed(self, token, message):
        if token != self._token:
            return
        self.entries = []
        self.store.splice(0, self.store.get_n_items(), [])
        self.message.set_text('Can’t open' + (f': {message}' if message else ''))
        self.pages.set_visible_child_name('msg')

    def mark(self, path):
        """Show `path` as the selected row (without telling anybody)."""
        self.highlight = path
        position = next((n for n, e in enumerate(self.entries) if e.path == path), None) if path else None
        self._quiet += 1
        try:
            if position is None:
                self.model.unselect_all() if hasattr(self.model, 'unselect_all') else self.model.set_selected(Gtk.INVALID_LIST_POSITION)
            else:
                self.model.set_selected(position)
        finally:
            self._quiet -= 1
        if position is not None and hasattr(self.view, 'scroll_to') and hasattr(Gtk, 'ListScrollFlags'):
            try:
                self.view.scroll_to(position, Gtk.ListScrollFlags.NONE, None)
            except Exception as exc:
                log_warn(f'miller scroll: {exc!r}')

    def dispose(self):
        self.lister.cancel()
        self._token += 1

    def refill(self):
        for row, item in list(self.bound.items()):
            self.browser.fill_row(row, item)

    # ---- rows and pointer
    def _teardown(self, _factory, list_item):
        row = self.browser._item_rows.pop(list_item, None)
        if row is None:
            return
        self.bound.pop(row, None)
        self.browser._parts.pop(row, None)
        glyph = self.browser._glyphs.pop(row, None)
        release = getattr(glyph, 'release', None)
        if release is not None:
            release()

    def _bind(self, _factory, list_item):
        row = list_item.get_child()
        item = list_item.get_item()
        if row is not None and item is not None:
            self.bound[row] = item
            self.browser._item_rows[list_item] = row
            self.browser.fill_row(row, item)
            self.browser._row_intro(row, list_item.get_position(), self.intro_until)

    def _entry_at(self, x, y):
        try:
            widget = self.view.pick(x, y, Gtk.PickFlags.DEFAULT)
        except Exception:
            return None
        while widget is not None and widget is not self.view:
            item = self.bound.get(widget) or self.bound.get(widget.get_first_child())     # GTK's cell is bigger than our row
            if item is not None:
                return item.entry
            widget = widget.get_parent()
        return None

    def _on_press(self, gesture, n_press, x, y):
        """A click in a column other than the current one: open that column's folder with the clicked item selected."""
        entry = self._entry_at(x, y)
        if entry is None or n_press != 1 or not self.path:
            return
        button = gesture.get_current_button()
        if button == 1:
            self.browser.on_navigate(self.path, [entry.path])
        elif button == 3:
            px, py = self.browser.point_from(self.view, x, y)
            self.browser.menu_after(entry.path, px, py)          # the menu needs the item selected in the CURRENT column: go there first
            self.browser.on_navigate(self.path, [entry.path])
        elif button == 2:
            self.browser.on_middle_click(entry)

    def _on_activate(self, _view, position):
        if 0 <= position < len(self.entries):
            self.browser.on_activate(self.entries[position])

    def _on_drag_prepare(self, source, x, y):
        entry = self._entry_at(x, y)
        if entry is None or not entry.path or entry.special:
            return None
        files = Gdk.FileList.new_from_list([Gio.File.new_for_path(entry.path)])
        return Gdk.ContentProvider.new_for_value(GObject.Value(Gdk.FileList.__gtype__, files))

    def _on_drop(self, target, value, x, y):
        try:
            paths = [f.get_path() for f in value.get_files() if f.get_path()]
        except Exception as exc:
            log_warn(f'miller drop: {exc!r}')
            return False
        if not paths:
            return False
        entry = self._entry_at(x, y)
        if entry is None or not entry.is_dir:
            entry = fs.entry_from_path(self.path)                     # dropped on the column itself: into this folder
        drop = target.get_current_drop()
        drag = drop.get_drag() if drop is not None else None
        copy = bool(drag.get_selected_action() & Gdk.DragAction.COPY) if drag is not None else True
        self.browser.on_drop(paths, entry, copy)
        return True


class MillerBrowser(ListBrowser):
    __gtype_name__ = 'HiveMillerBrowser'

    fits_columns = False

    def __init__(self, options):
        super().__init__(options)
        self._sides = []
        self._tail_side = None
        self._pending_first = False
        self._kind_is_dir = True
        self._menu_after = None
        self.renderer_name = 'columns'
        self.remove(self.pages)                               # the current column's page stack moves into the strip
        self.left_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        self.left_box.set_vexpand(True)
        self.tail_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        self.tail_box.set_vexpand(True)
        self.strip = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        self.strip.add_css_class('hive-miller-strip')
        self.strip.append(self.left_box)
        self.pages.add_css_class('hive-miller-col')
        self.pages.set_hexpand(False)
        self.strip.append(self.pages)
        self.strip.append(make_grip(self))
        self.strip.append(self.tail_box)
        self.strip_scroll = Gtk.ScrolledWindow()
        self.strip_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
        self.strip_scroll.add_css_class('hive-list-scroll')
        self.strip_scroll.set_hexpand(True)
        self.strip_scroll.set_vexpand(True)
        self.strip_scroll.set_child(self.strip)
        self.append(self.strip_scroll)
        self.apply_col_widths()

    # ------------------------------------------------------------------ no header, compact rows
    def _build_header(self):
        self._grips = {}
        self._head_wrap = {}
        self._grip_drag = None
        self.header = None

    def refresh_headers(self):
        pass

    def column_width(self):
        return viewlogic.clamp_miller_width(self.options.get('miller_width', viewlogic.MILLER_DEFAULT_W))

    def sort_spec(self):
        if self.sort_provider:
            return self.sort_provider()
        return self.options.get('sort_key', 'name'), bool(self.options.get('sort_desc'))

    def apply_col_widths(self):
        """Column width is a shared option: every column of every Columns view follows it."""
        self.pages.set_size_request(self.column_width(), -1)
        for side in self._all_sides():
            side.apply_width()

    def point_from(self, widget, x, y):
        """(x, y) given in `widget` coordinates, expressed in this view's coordinates (where the context menu is anchored)."""
        try:
            from .render import Graphene
            ok, point = widget.compute_point(self, Graphene.Point().init(x, y))
            if ok:
                return point.x, point.y
        except Exception:
            pass
        return x, y

    def menu_after(self, path, x, y):
        """Right click in another column: show the item's context menu as soon as its folder has been opened and the item selected."""
        self._menu_after = (path, x, y)

    def _all_sides(self):
        return self._sides + ([self._tail_side] if self._tail_side is not None else [])

    def _count_ready(self, key, text):
        pass

    def _icon_px(self):
        return viewlogic.list_icon_px(self.options, 22)

    def setup_row(self, list_item):
        """Row of ANY column (current, ancestors, selected folder): icon, name, tags, a chevron for folders."""
        row = SlideBox(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row.add_css_class('hive-list-row')
        row.add_css_class('hive-miller-row')
        icon = Gtk.Image()
        icon.set_pixel_size(self._icon_px())
        glyph = fallbackicons.EntryGlyph(self._icon_px())
        glyph.set_visible(False)
        row.append(icon)
        row.append(glyph)
        self._glyphs[row] = glyph
        name = Gtk.Label(label='')
        name.set_xalign(0.0)
        name.set_hexpand(True)
        name.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        name.set_max_width_chars(1)
        sub = Gtk.Label(label='')
        sub.add_css_class('hive-cell-sub')
        sub.set_ellipsize(Pango.EllipsizeMode.START)
        sub.set_max_width_chars(14)
        dots = Gtk.Label(label='')
        dots.set_use_markup(True)
        chevron = Gtk.Label(label='›')
        chevron.add_css_class('hive-chevron')
        for widget in (name, sub, dots, chevron):
            row.append(widget)
        self._parts[row] = (icon, name, sub, dots, chevron, None, None, None, None)
        list_item.set_child(row)

    def fill_row(self, row, item):
        icon, name, sub, dots, chevron = self._parts[row][:5]
        entry = item.entry
        self._apply_icon(row, icon, entry, self._icon_px())
        name.set_text(entry.name)
        sub.set_text(entry.subtitle if entry.subtitle else '')
        sub.set_visible(bool(entry.subtitle))
        markup = tag_markup(item.tags)
        dots.set_markup(markup)
        dots.set_visible(bool(markup))
        chevron.set_visible(bool(entry.is_dir) and self.options.get('miller_chevrons', True))
        row.set_tooltip_text(entry.path or entry.name)
        if entry.hidden:
            row.add_css_class('hidden-file')
        else:
            row.remove_css_class('hidden-file')

    def _setup(self, factory, list_item):
        self.setup_row(list_item)

    def _fill(self, row, item):
        self.fill_row(row, item)
        entry = item.entry
        if self._cursor_shown and self._cursor is not None and 0 <= self._cursor < len(self._order) and self._order[self._cursor] is entry:
            row.add_css_class('hive-cursor')
        else:
            row.remove_css_class('hive-cursor')

    # ------------------------------------------------------------------ the strip: ancestors | current | selected folder or file
    def set_entries(self, entries, title, can_up, keep_view=False, select_paths=None, keep_query=False):
        location, kind = self.context
        self._relayout(location, kind, keep_view)
        first, self._pending_first = self._pending_first, False
        shown_before = self._tail_side is not None and self._tail_side.path == location       # opening the folder that was already the right-hand column
        super().set_entries(entries, title, can_up, keep_view, select_paths, keep_query)
        if shown_before:
            self._intro_until = 0.0                                # its rows were just faded in as that column: no second fade
        if first and self._order and not select_paths and not keep_view:
            self._sel_set([0])
            self._cursor = self._anchor = 0
            self._reveal(0)
        self._update_tail()
        self._scroll_strip()
        pending, self._menu_after = self._menu_after, None
        if pending is not None:
            wanted = next((e for e in self._order if e.path == pending[0]), None)
            if wanted is not None:
                GLib.idle_add(lambda: (self.on_context(wanted, pending[1], pending[2]), GLib.SOURCE_REMOVE)[1])

    def _relayout(self, location, kind, keep_view):
        chain = viewlogic.miller_chain(location) if kind == 'dir' else []
        wanted = chain[:-1]
        old = {side.path: side for side in self._sides}
        sides = []
        for index, path in enumerate(wanted):
            side = old.pop(path, None)
            fresh = side is None
            if fresh:
                side = _Side(self, path)
            child = chain[index + 1]
            if fresh or (not keep_view and time.monotonic() - side.loaded_at > 5.0):
                side.load(child)                               # new column, or one that may have changed since it was listed
            elif side.highlight != child:
                side.mark(child)
            sides.append(side)
        for side in old.values():
            side.dispose()
            if side.widget.get_parent() is self.left_box:
                self.left_box.remove(side.widget)
        # keep the box in the order of the chain without rebuilding the columns that stay
        current = [s for s in self._sides if s in sides]
        if current != sides or any(s.widget.get_parent() is not self.left_box for s in sides):
            for side in sides:
                if side.widget.get_parent() is self.left_box:
                    self.left_box.remove(side.widget)
            for side in sides:
                self.left_box.append(side.widget)
        self._sides = sides
        self._kind_is_dir = kind == 'dir'

    def _clear_tail(self):
        if self._tail_side is not None and self._tail_side.widget.get_parent() is self.tail_box:
            self.tail_box.remove(self._tail_side.widget)
        if self._tail_side is not None:
            self._tail_side.dispose()
            self._tail_side = None

    def _update_tail(self):
        """To the right of the current column: the selected folder's contents, or nothing. (A file's facts are shown by the window's
        inspector: the column view had a second panel of its own for them earlier.)"""
        chosen = self.selected_entries() if getattr(self, '_kind_is_dir', True) else []
        entry = chosen[0] if len(chosen) == 1 else None
        if (entry is None or not entry.path or entry.special or not entry.is_dir
                or not self.options.get('miller_folder_column', True)):
            self._clear_tail()
            return
        if self._tail_side is None or self._tail_side.path != entry.path:
            if self._tail_side is not None:
                self.tail_box.remove(self._tail_side.widget)
                self._tail_side.dispose()
            self._tail_side = _Side(self, entry.path, animate=True)
            self.tail_box.append(self._tail_side.widget)
        self._tail_side.load(None)
        self._scroll_strip()

    def _emit_selection(self, programmatic):
        super()._emit_selection(programmatic)
        self._update_tail()

    STICK_SECONDS = 0.9          # after a navigation the strip keeps following its own width this long (a new column grows into place)

    def _scroll_strip(self):
        """Keep the current column and the one after it in view (the strip is wider than the window when the path is deep).
        The strip's width is not final when this is called: the new column is added, laid out and animated afterwards. Setting the
        position once, from the width at that moment, left the view one column short of the right edge (or at the far left when the
        strip had been rebuilt). So for a short while every change of the strip's width moves the view to the right edge again."""
        adjustment = self.strip_scroll.get_hadjustment()
        if adjustment is None:
            return
        if not getattr(self, '_strip_hooked', False):
            self._strip_hooked = True
            adjustment.connect('notify::upper', self._follow_strip)
            adjustment.connect('notify::page-size', self._follow_strip)
        self._stick_until = time.monotonic() + self.STICK_SECONDS
        self._follow_strip(adjustment)

    def _follow_strip(self, adjustment, _param=None):
        if time.monotonic() > getattr(self, '_stick_until', 0.0):
            return
        edge = max(0.0, adjustment.get_upper() - adjustment.get_page_size())
        if abs(adjustment.get_value() - edge) > 0.5:
            adjustment.set_value(edge)
        if not getattr(self, '_strip_idle', 0):
            def settle():                      # one more look after the next layout pass
                self._strip_idle = 0
                self._follow_strip(adjustment)
                return GLib.SOURCE_REMOVE
            self._strip_idle = GLib.timeout_add(60, settle)

    # ------------------------------------------------------------------ plumbing that has to know about the other columns
    def set_single_click(self, value):
        super().set_single_click(value)
        for side in self._all_sides():
            side.view.set_single_click_activate(bool(value))

    def reset_caches(self):
        super().reset_caches()
        for side in self._all_sides():
            side.refill()
        self._update_tail()                                   # (the folder column switch may have changed)

    def thumb_ready(self, path, mtime, surface):
        super().thumb_ready(path, mtime, surface)
        if surface is None:
            return
        for side in self._all_sides():
            for row, item in list(side.bound.items()):
                if item.entry.path == path:
                    self.fill_row(row, item)

    def on_key(self, keyval, state):
        plain = not state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK | Gdk.ModifierType.SHIFT_MASK)
        if plain and keyval in (Gdk.KEY_Left, Gdk.KEY_KP_Left) and not self._order and not self._query:
            self.on_up()                                       # an empty column: Left still moves back one column
            return True
        if plain and keyval in (Gdk.KEY_Right, Gdk.KEY_KP_Right) and not self._query and self._order:
            chosen = self.selected_entries()
            if not chosen:
                self._move(0, False)
            elif len(chosen) == 1 and chosen[0].is_dir:
                self._pending_first = True                     # the next listing selects its first item: the focus moves one column right
                self.on_activate(chosen[0])
            return True
        return super().on_key(keyval, state)
