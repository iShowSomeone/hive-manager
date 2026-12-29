# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The List view: the classic file-manager "details" layout (icon, name, size, modified, type) with sortable column headers.
# It offers the same public interface as HiveCanvas (set_entries, select_paths, on_key, the on_* callbacks ...) so the Pane can
# drive either one without caring which is on screen. Icons come from the system icon theme (GIO content types), the way
# Nautilus / Thunar / Dolphin do it.

import os
import pwd
import stat
import sys
import time
from collections import OrderedDict

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Gdk', '4.0')
gi.require_version('Pango', '1.0')
from gi.repository import Gdk, Gio, GLib, GObject, Gtk, Pango  # noqa: E402

from .cloud import mountinfo  # noqa: E402
from . import animations as A, fallbackicons, fs, lens, resources, responsive, runtime, viewlogic, workers  # noqa: E402
from .slide import SLIDE_WINDOW, SlideBox  # noqa: E402
from . import thumbs as thumbs_mod  # noqa: E402
from .foldertools import format_size  # noqa: E402
from . import tags as tag_colors  # noqa: E402
from .filetypes import KIND_LABELS, PLACE_SPECIALS  # noqa: E402
from .log import log_error, log_warn  # noqa: E402
from .themes import DENSITY  # noqa: E402

COL_SIZE, COL_MODIFIED, COL_TYPE, COL_PERM, COL_OWNER = 92, 150, 160, 100, 110
COL_KEYS = ('size', 'date', 'type', 'perm', 'owner')
COL_DEFAULTS = dict(zip(COL_KEYS, (COL_SIZE, COL_MODIFIED, COL_TYPE, COL_PERM, COL_OWNER)))
COL_MIN, COL_MAX = 48, 600
GRIP_W = 5


def clamp_col_width(width):
    return int(max(COL_MIN, min(COL_MAX, round(width))))     # widths of the cells (header buttons add 16 px of padding)


PAGE_ROWS = 12
SPECIAL_ICONS = {'Desktop': 'user-desktop', 'Documents': 'folder-documents', 'Downloads': 'folder-download',
                 'Music': 'folder-music', 'Pictures': 'folder-pictures', 'Videos': 'folder-videos'}
KIND_ICONS = {
    'folder': ('folder',), 'home': ('user-home', 'folder'), 'place': ('folder',), 'bookmark': ('folder-bookmark', 'folder'),
    'drive': ('drive-harddisk', 'folder'), 'trash': ('user-trash', 'folder'), 'network': ('network-server', 'folder'),
    'image': ('image-x-generic',), 'text': ('text-x-generic',), 'audio': ('audio-x-generic',), 'video': ('video-x-generic',),
    'archive': ('package-x-generic',), 'file': ('text-x-generic', 'application-x-generic'),
}


# ============================================================================ pure helpers (unit-tested)
FOLDER_THEME = {'documents': 'folder-documents', 'music': 'folder-music', 'pictures': 'folder-pictures', 'videos': 'folder-videos',
                'downloads': 'folder-download', 'desktop': 'user-desktop', 'templates': 'folder-templates', 'public': 'folder-publicshare'}


def icon_names(entry):
    """Themed icon names for an entry, most specific first (the theme falls back along the list)."""
    if entry.special in ('place', 'bookmark') and entry.name in SPECIAL_ICONS:
        return (SPECIAL_ICONS[entry.name], 'folder')
    if entry.special == 'place' and entry.name == 'Recent':
        return ('document-open-recent', 'folder')
    if entry.special == 'admin':
        return ('drive-harddisk-system', 'drive-harddisk')
    if entry.is_dir and not entry.special and entry.name.lower() in FOLDER_THEME:
        return (FOLDER_THEME[entry.name.lower()], 'folder')
    return KIND_ICONS.get(entry.kind, KIND_ICONS['file'])


def gicon_for(entry):
    """A Gio.Icon for the entry: the content type's own icon (python, pdf, mp3 ...) for files, themed names otherwise."""
    icon = None
    if entry.content_type and not entry.is_dir and not entry.special:
        try:
            icon = Gio.content_type_get_icon(entry.content_type)
        except Exception:
            icon = None
    if icon is None:
        icon = Gio.ThemedIcon.new_from_names(list(icon_names(entry)))
    if entry.symlink and not entry.special:
        try:
            return Gio.EmblemedIcon.new(icon, Gio.Emblem.new(Gio.ThemedIcon.new('emblem-symbolic-link')))
        except Exception:
            pass
    return icon


_TYPE_CACHE = {}


def type_label(entry):
    if entry.special or entry.is_dir or not entry.content_type:
        return KIND_LABELS.get(entry.kind, 'File')
    label = _TYPE_CACHE.get(entry.content_type)
    if label is None:
        try:
            label = Gio.content_type_get_description(entry.content_type) or ''
        except Exception:
            label = ''
        label = label or KIND_LABELS.get(entry.kind, 'File')
        _TYPE_CACHE[entry.content_type] = label
    return label


_USERS = {}


def owner_text(uid):
    if uid not in _USERS:
        try:
            _USERS[uid] = pwd.getpwuid(uid).pw_name
        except KeyError:
            _USERS[uid] = str(uid)
    return _USERS[uid]


def perm_owner_text(path):
    """('drwxr-xr-x', 'user') for a path, or ('', '') when it cannot be read."""
    if mountinfo.is_cloud_path(path):                       # one network round trip per row: not worth it for made-up permissions
        return '', ''
    try:
        info = os.lstat(path)
    except OSError:
        return '', ''
    return stat.filemode(info.st_mode), owner_text(info.st_uid)


def surface_to_texture(surface):
    """A cairo ARGB32 image surface (a thumbnail) as a Gdk.Texture, or None when it cannot be converted."""
    try:
        surface.flush()
        fmt = Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED if sys.byteorder == 'little' else Gdk.MemoryFormat.A8R8G8B8_PREMULTIPLIED
        return Gdk.MemoryTexture.new(surface.get_width(), surface.get_height(), fmt, GLib.Bytes.new(bytes(surface.get_data())),
                                     surface.get_stride())
    except Exception as exc:
        log_warn(f'thumbnail texture: {exc!r}')
        return None


def size_text(entry):
    if entry.is_dir or entry.special:
        return '\u2014'
    return format_size(entry.size)


def items_text(count, capped=False):
    """'1 item' / '12 items' / '5000+ items' / '' (unreadable)."""
    if count < 0:
        return ''
    if count == 1:
        return '1 item'
    return ('%d+ items' if capped else '%d items') % count


_DATE_CACHE = {}


def modified_text(mtime, now=None, style=None):
    """'Today, 14:05' / 'Yesterday, 09:30' / '12 Mar, 18:20' (this year) / '12 Mar 2023'; 'iso' -> '2026-11-29 14:05';
    'long' -> '29 Nov 2026, 14:05' (Preferences > date style)."""
    if not mtime:
        return ''
    style = style or runtime.get('date_style', 'friendly')
    if now is None:                                            # the common case: cache per (stamp, style, minute)
        minute = int(time.time() // 60)
        key = (mtime, style, minute)
        hit = _DATE_CACHE.get(key)
        if hit is None:
            if len(_DATE_CACHE) > 20000:
                _DATE_CACHE.clear()
            hit = _DATE_CACHE[key] = modified_text(mtime, minute * 60.0, style)
        return hit
    if style == 'iso':
        return time.strftime('%Y-%m-%d %H:%M', time.localtime(mtime))
    if style == 'long':
        return time.strftime('%d %b %Y, %H:%M', time.localtime(mtime))
    now = time.time() if now is None else now
    when = time.localtime(mtime)
    today = time.localtime(now)
    if (when.tm_year, when.tm_yday) == (today.tm_year, today.tm_yday):
        return 'Today' + time.strftime(', %H:%M', when)
    yesterday = time.localtime(now - 86400)
    if (when.tm_year, when.tm_yday) == (yesterday.tm_year, yesterday.tm_yday):
        return 'Yesterday' + time.strftime(', %H:%M', when)
    if when.tm_year == today.tm_year:
        return time.strftime('%d %b, %H:%M', when)
    return time.strftime('%d %b %Y', when)


def runs(positions):
    """[1, 2, 3, 7, 8] -> [(1, 3), (7, 2)]: (start, length) runs for Gtk.SelectionModel.select_range()."""
    out = []
    for pos in sorted(set(positions)):
        if out and out[-1][0] + out[-1][1] == pos:
            out[-1][1] += 1
        else:
            out.append([pos, 1])
    return [(start, length) for start, length in out]


def tag_markup(tags):
    """Pango markup for up to three coloured dots."""
    dots = []
    for rgb in list(tags)[:3]:
        dots.append('<span foreground="#%02x%02x%02x">\u25cf</span>' % tuple(int(max(0, min(1, c)) * 255) for c in rgb))
    return ' '.join(dots)


# ============================================================================ the widget
from .boxselect import BoxSelect  # noqa: E402


class EntryItem(GObject.Object):
    __gtype_name__ = 'HiveEntryItem'

    def __init__(self, entry):
        super().__init__()
        self.entry = entry
        self.tags = ()


def _origin(widget, ancestor, x=0.0, y=0.0):
    """(x, y) of a point of `widget` in the coordinates of `ancestor`; falls back to the point itself."""
    try:
        gi.require_version('Graphene', '1.0')
        from gi.repository import Graphene
        ok, point = widget.compute_point(ancestor, Graphene.Point().init(x, y))
        if ok:
            return point.x, point.y
    except Exception:
        pass
    try:
        result = widget.translate_coordinates(ancestor, x, y)
        if result:
            return (result[1], result[2]) if len(result) == 3 else (result[0], result[1])
    except Exception:
        pass
    return x, y


class ListBrowser(BoxSelect, Gtk.Box):
    __gtype_name__ = 'HiveListBrowser'
    fits_columns = True                  # hide columns when the pane is too narrow (grid and columns views have none)

    def __init__(self, options):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.options = options
        self.set_hexpand(True)
        self.set_vexpand(True)

        # ---- the interface HiveCanvas has (wired by the Pane)
        self.on_activate = lambda entry: None
        self.on_activate_many = lambda entries: None
        self.on_context = lambda entry, x, y: None
        self.on_hover = lambda entry: None
        self.on_selection = lambda entries: None
        self.on_query = lambda text: None
        self.on_up = lambda: None
        self.on_drop = lambda paths, target_entry, copy: None
        self.on_meter = lambda text: None
        self.on_middle_click = lambda entry: None
        self.on_sort = lambda key: None
        self.on_navigate = lambda path, select_paths: None     # the Columns view asks the pane to open a folder shown in another column
        self.context = (None, 'dir')                           # (folder, kind) of what set_entries() delivers; set by the Pane before it
        self.thumbs = None
        self.local_filter = True
        self.extra_message = ''
        self.meter_on = False
        self.samples = None
        self.renderer_name = 'list'
        self.fallback_reason = ''

        self._entries = []
        self._items = []          # EntryItem per entry (same order as _entries)
        self._order = []          # entries currently shown (after the type-to-search filter)
        self._order_items = []
        self._index = {}          # id(entry) -> position in _order
        self._query = ''
        self._cursor = None
        self._counts = {}
        self._counting = set()
        self.sort_provider = None
        self.on_columns = lambda: None
        self._cursor_shown = False
        self._intro_until = 0.0
        self._slide = None                                       # (old positions, old scroll, until) while a search is re-arranging the rows
        self._anchor = None
        self._quiet = 0
        self._hover = None
        self._tags = {}
        self._single_click = bool(options.get('single_click', False))
        # Keyed by the row widget. These dictionaries are ALSO what keeps each row's Python wrapper alive (PyGObject may otherwise hand out
        # a fresh, empty wrapper for the same widget: with weak keys every lookup failed on Python 3.14). So they are strong, and
        # a row's entries are removed when GTK destroys it ('teardown'): the ListItem, which stays the same object, tells us which row.
        self._bound = {}          # row widget -> EntryItem
        self._parts = {}          # row widget -> (icon, name, sub, tags, size, modified, kind)
        self._glyphs = {}         # row widget -> drawn fallback picture (EntryGlyph)
        self._item_rows = {}      # Gtk.ListItem -> its row widget (to clean up at teardown)
        self._drag_paths = []
        self._drop_row = None
        self._heads = {}
        self._textures = OrderedDict()

        self._build_header()
        self.store = Gio.ListStore.new(EntryItem)
        self._sel_model = Gtk.MultiSelection.new(self.store)
        self._sel_model.connect('selection-changed', self._on_model_changed)
        factory = Gtk.SignalListItemFactory()
        factory.connect('setup', self._setup)
        factory.connect('bind', self._bind)
        factory.connect('unbind', self._unbind)
        factory.connect('teardown', self._teardown)
        self.view = self._make_view(factory)
        self.view.set_single_click_activate(self._single_click)
        self.view.connect('activate', self._on_row_activate)
        self.scroller = Gtk.ScrolledWindow()
        self.scroller.add_css_class('hive-list-scroll')
        self.scroller.set_hexpand(True)
        self.scroller.set_vexpand(True)
        self.scroller.set_child(self.view)
        self._fit = None                                         # None = every chosen column fits
        self._fit_source = 0
        adjustment = self.scroller.get_hadjustment() if self.fits_columns else None
        if adjustment is not None:
            adjustment.connect('changed', self._queue_fit)

        self.message = Gtk.Label(label='')
        self.message.add_css_class('hive-empty')
        self.pages = Gtk.Stack()
        self.pages.set_vexpand(True)
        self.pages.add_named(self._build_box(), 'list')
        self.pages.add_named(self.message, 'msg')
        self.append(self.pages)
        self._build_controllers()
        self.refresh_headers()

    def _make_view(self, factory):
        """The widget that lays the items out (the Grid view returns a Gtk.GridView, the Columns view a list in a strip)."""
        view = Gtk.ListView.new(self._sel_model, factory)
        view.add_css_class('hive-list')
        return view

    # ------------------------------------------------------------------ header (column buttons)
    def _col_width(self, key):
        return clamp_col_width(self.options.get('col_w_' + key, COL_DEFAULTS[key]))

    # ---- narrow panes: drop columns instead of squeezing the names
    def _queue_fit(self, *_args):
        if not self._fit_source:
            self._fit_source = GLib.idle_add(self._refit)

    def _refit(self):
        self._fit_source = 0
        adjustment = self.scroller.get_hadjustment()
        width = adjustment.get_page_size() if adjustment is not None else 0
        if not isinstance(width, (int, float)) or width <= 0:
            return GLib.SOURCE_REMOVE
        wanted = [(key, self._col_width(key)) for key, option in self.COLUMN_OPTIONS if self._column_chosen(option)]
        sort = self.sort_provider()[0] if self.sort_provider else self.options.get('sort_key', 'name')
        fit = responsive.fit_columns(width, wanted, sort)
        if len(fit) == len(wanted):
            fit = None
        if fit != self._fit:
            self._fit = fit
            self.refresh_headers()
            for row, item in list(self._bound.items()):
                self._fill(row, item)
        return GLib.SOURCE_REMOVE

    COLUMN_OPTIONS = (('size', 'col_size'), ('date', 'col_modified'), ('type', 'col_type'), ('perm', 'col_permissions'), ('owner', 'col_owner'))

    def _column_chosen(self, option):
        return bool(self.options.get(option, option not in ('col_permissions', 'col_owner')))

    def _column_on(self, key):
        return self._column_chosen(dict(self.COLUMN_OPTIONS)[key]) and (self._fit is None or key in self._fit)

    def _build_header(self):
        head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        head.add_css_class('hive-listhead')
        self._grips = {}
        self._head_wrap = {}
        specs = (('name', 'Name'), ('size', 'Size'), ('date', 'Modified'), ('type', 'Type'),
                 ('perm', 'Permissions'), ('owner', 'Owner'))
        for key, text in specs:
            button = Gtk.Button(label=text)
            button.set_has_frame(False)
            button.set_focusable(False)
            button.add_css_class('hive-colhead')
            label = button.get_child()
            if isinstance(label, Gtk.Label):
                label.set_xalign(1.0 if key == 'size' else 0.0)
            if key in ('name', 'size', 'date', 'type'):
                button.connect('clicked', lambda _b, k=key: self.on_sort(k))
            if key == 'name':
                button.set_hexpand(True)
                button.set_margin_start(self._icon_px() + 4)
                head.append(button)
                self._head_wrap[key] = button
            else:
                wrap = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
                grip = Gtk.Box()
                grip.set_size_request(GRIP_W, -1)
                grip.add_css_class('hive-colgrip')
                grip.set_tooltip_text('Drag to resize, double-click to reset')
                try:
                    grip.set_cursor_from_name('col-resize')
                except Exception:
                    pass
                reset = Gtk.GestureClick.new()
                reset.connect('pressed', lambda g, n, x, y, k=key: self._reset_col(k) if n == 2 else None)
                grip.add_controller(reset)
                button.set_hexpand(True)
                wrap.append(grip)
                wrap.append(button)
                wrap.set_size_request(self._col_width(key) + 16, -1)
                head.append(wrap)
                self._grips[key] = grip
                self._head_wrap[key] = wrap
            self._heads[key] = (button, text)
        # One drag gesture on the (stationary) header: the grips move while a column grows, so offsets measured on a grip
        # itself would feed back. A press that starts on a grip picks its column.
        drag = Gtk.GestureDrag.new()
        drag.connect('drag-begin', self._grip_begin)
        drag.connect('drag-update', self._grip_update)
        drag.connect('drag-end', self._grip_end)
        head.add_controller(drag)
        self._grip_drag = None
        clip = Gtk.ScrolledWindow()                              # the header must never make the pane wider than its space
        clip.set_policy(Gtk.PolicyType.EXTERNAL, Gtk.PolicyType.NEVER)
        clip.set_propagate_natural_height(True)
        clip.set_child(head)
        self.append(clip)
        self.header = head

    def _grip_at(self, x):
        for key, grip in self._grips.items():
            if not self._head_wrap[key].get_visible():
                continue
            try:
                ok, rect = grip.compute_bounds(self.header)
            except Exception:
                continue
            if ok and rect.get_x() - 2 <= x <= rect.get_x() + rect.get_width() + 2:
                return key
        return None

    def _grip_begin(self, gesture, x, y):
        key = self._grip_at(x)
        self._grip_drag = (key, self._col_width(key)) if key else None
        if key is None:
            gesture.set_state(Gtk.EventSequenceState.DENIED)
        else:
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)

    def _grip_update(self, gesture, dx, dy):
        if self._grip_drag:
            key, start = self._grip_drag
            self.options['col_w_' + key] = clamp_col_width(start - dx)        # dragging left widens (Name gives way)
            self.apply_col_widths()

    def _grip_end(self, gesture, dx, dy):
        if self._grip_drag:
            self._grip_update(gesture, dx, dy)
            self._grip_drag = None
            self.on_columns()

    def _reset_col(self, key):
        self.options['col_w_' + key] = COL_DEFAULTS[key]
        self.apply_col_widths()
        self.on_columns()

    def apply_col_widths(self):
        for key in COL_KEYS:
            self._head_wrap[key].set_size_request(self._col_width(key) + 16, -1)
        for parts in self._parts.values():
            for key, label in zip(COL_KEYS, parts[4:9]):
                label.set_size_request(self._col_width(key), -1)

    def refresh_headers(self):
        key, descending = self.sort_provider() if self.sort_provider else (self.options.get('sort_key', 'name'), self.options.get('sort_desc'))
        arrow = ' \u25bc' if descending else ' \u25b2'
        for name, (button, text) in self._heads.items():
            button.set_label(text + (arrow if name == key else ''))
            if name == key:
                button.add_css_class('sorted')
            else:
                button.remove_css_class('sorted')
            label = button.get_child()
            if isinstance(label, Gtk.Label):
                label.set_xalign(1.0 if name == 'size' else 0.0)
        self._heads['name'][0].set_margin_start(self._icon_px() + 4)
        for name, _option in self.COLUMN_OPTIONS:
            self._head_wrap[name].set_visible(self._column_on(name))
        if self.fits_columns and hasattr(self, 'scroller'):
            self._queue_fit()                                    # the chosen columns or the sort order may have changed

    def _icon_px(self):
        from .viewlogic import list_icon_px
        return list_icon_px(self.options, DENSITY.get(self.options.get('ui_density', 'comfortable'), DENSITY['comfortable'])[1])

    def _row_px(self):
        from .viewlogic import list_row_px
        return list_row_px(self.options, DENSITY.get(self.options.get('ui_density', 'comfortable'), DENSITY['comfortable'])[0] + 2, self._icon_px())

    # ------------------------------------------------------------------ rows
    def _setup(self, factory, list_item):
        row = SlideBox(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        row.add_css_class('hive-list-row')
        icon = Gtk.Image()
        icon.set_pixel_size(self._icon_px())
        row.append(icon)
        glyph = fallbackicons.EntryGlyph(self._icon_px())     # shown instead of `icon` when the icon theme has no picture for the entry
        glyph.set_visible(False)
        row.append(glyph)
        self._glyphs[row] = glyph
        name_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        name_box.set_hexpand(True)
        name = Gtk.Label(label='')
        name.set_xalign(0.0)
        name.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        sub = Gtk.Label(label='')
        sub.set_xalign(0.0)
        sub.set_ellipsize(Pango.EllipsizeMode.START)
        sub.add_css_class('hive-cell-sub')
        dots = Gtk.Label(label='')
        dots.set_use_markup(True)
        name_box.append(name)
        name_box.append(dots)
        name_box.append(sub)
        row.append(name_box)
        cells = []
        for key, align in (('size', 1.0), ('date', 0.0), ('type', 0.0), ('perm', 0.0), ('owner', 0.0)):
            width = self._col_width(key)
            label = Gtk.Label(label='')
            label.set_xalign(align)
            label.set_size_request(width, -1)
            label.set_margin_start(8)
            label.set_margin_end(8)
            label.set_ellipsize(Pango.EllipsizeMode.END)
            label.add_css_class('hive-cell-dim')
            row.append(label)
            cells.append(label)
        self._parts[row] = (icon, name, sub, dots, cells[0], cells[1], cells[2], cells[3], cells[4])
        list_item.set_child(row)

    def _bind(self, factory, list_item):
        row = list_item.get_child()
        item = list_item.get_item()
        if row is None or item is None:
            return
        self._bound[row] = item
        self._item_rows[list_item] = row
        self._fill(row, item)
        if not self._slide_row(row, item, list_item.get_position()):
            self._row_intro(row, list_item.get_position())

    def _slide_geometry(self):
        """(tiles per row, tile width, tile height): a list is one column of rows of the configured height."""
        return 1, 0, self._row_px()

    def _slide_row(self, row, item, position):
        """A row bound right after the search text changed: if its entry was in the previous result it glides from its old place (True);
        a new entry gets the normal fade-in (False); everything else is untouched."""
        if hasattr(row, 'settle'):
            row.settle()
        slide = self._slide
        if slide is None or time.monotonic() > slide[2] or position < 0:
            return False
        old_positions, old_scroll, _until = slide
        old = old_positions.get(item.entry.path)
        if old is None:
            self._intro_until = max(self._intro_until, slide[2])
            return False
        columns, width, height = self._slide_geometry()
        adjustment = self.scroller.get_vadjustment() if self.scroller is not None else None
        scroll = adjustment.get_value() if adjustment is not None else 0.0
        dx, dy = viewlogic.slide_offset(old, position, columns, width, height, old_scroll, scroll)
        if (dx or dy) and hasattr(row, 'glide_from'):
            for index in range(A.ROW_MAX):
                row.remove_css_class(f'hive-row-d{index}')
            row.remove_css_class('hive-row-in')
            row.glide_from(dx, dy)
        return True

    def _unbind(self, factory, list_item):
        self._bound.pop(list_item.get_child(), None)

    def _teardown(self, factory, list_item):
        """GTK destroys this row for good: forget it and cut the drawn picture's callback loop (widget -> C draw callback -> bound method ->
        widget), otherwise every row ever shown stayed alive: +8-17 MB per folder opened (measured)."""
        row = self._item_rows.pop(list_item, None)
        if row is None:
            return
        self._bound.pop(row, None)
        self._parts.pop(row, None)
        glyph = self._glyphs.pop(row, None)
        release = getattr(glyph, 'release', None)
        if release is not None:
            release()

    def _apply_icon(self, row, icon, entry, px):
        """Give a row / tile its picture: a thumbnail, else the file's icon. With the option `file_icons = hive` (default) the icon is drawn by
        Hive Manager in the colours of the current theme (and a folder opens under the pointer); with `gtk` it is the icon theme's own."""
        icon.set_pixel_size(px)
        gicon = gicon_for(entry)
        picture = self._thumb_texture(entry)
        glyph = self._glyphs.get(row)
        drawn = picture is None and glyph is not None and fallbackicons.use_drawing_for_entry(gicon)
        if drawn:
            glyph.set_pixel_size(px)
            glyph_kind, glyph_color, glyph_ink = fallbackicons.entry_look(entry)
            glyph.set_look(glyph_kind, glyph_color, glyph_ink)
            glyph.set_openness(0.0)
        else:
            icon.set_from_gicon(gicon)
            if picture is not None:
                icon.set_from_paintable(picture)
        if glyph is not None:
            glyph.set_visible(drawn)
        icon.set_visible(not drawn)
        return drawn

    def _hover_glyph(self, entry, on):
        """The drawn folder of `entry` opens / closes (animated) when the pointer enters / leaves it."""
        if entry is None or not entry.is_dir:
            return
        row = self._row_of(entry)
        glyph = self._glyphs.get(row) if row is not None else None
        if glyph is not None and glyph.get_visible():
            glyph.animate_open(on)

    def _fill(self, row, item):
        icon, name, sub, dots, size, modified, kind, perm, owner = self._parts[row]
        entry = item.entry
        self._apply_icon(row, icon, entry, self._icon_px())
        name.set_text(entry.name)
        sub.set_text(entry.subtitle if entry.subtitle else '')
        sub.set_visible(bool(entry.subtitle))
        markup = tag_markup(item.tags)
        dots.set_markup(markup)
        dots.set_visible(bool(markup))
        size.set_visible(self._column_on('size'))
        modified.set_visible(self._column_on('date'))
        kind.set_visible(self._column_on('type'))
        size.set_text(self._size_cell(entry))
        modified.set_text(modified_text(entry.mtime) if not entry.special else '')
        kind.set_text(type_label(entry))
        show_perm, show_owner = bool(self.options.get('col_permissions')), bool(self.options.get('col_owner'))
        perm.set_visible(self._column_on('perm'))
        owner.set_visible(self._column_on('owner'))
        if (show_perm or show_owner) and entry.path and not entry.special:
            mode, who = perm_owner_text(entry.path)
            perm.set_text(mode)
            owner.set_text(who)
        else:
            perm.set_text('')
            owner.set_text('')
        row.set_tooltip_text(entry.path or entry.name)
        if self._cursor_shown and self._cursor is not None and 0 <= self._cursor < len(self._order) and self._order[self._cursor] is entry:
            row.add_css_class('hive-cursor')
        else:
            row.remove_css_class('hive-cursor')
        if entry.hidden:
            row.add_css_class('hidden-file')
        else:
            row.remove_css_class('hidden-file')

    def _row_intro(self, row, position, until=None):
        """Entrance animation of a freshly bound row. EVERY row bound in the moments after a navigation animates (not just the first
        12); the stagger delay is capped at ROW_MAX steps so a tall window does not wait for row 40."""
        from . import animations as A
        for index in range(A.ROW_MAX):
            row.remove_css_class(f'hive-row-d{index}')
        row.remove_css_class('hive-row-in')
        if time.monotonic() > (self._intro_until if until is None else until) or position < 0 or A.mode(self.options, 'anim_rows') == 'off':
            return
        step = A.intro_step(position, self._intro_columns())
        row.add_css_class(f'hive-row-d{step}')
        row.add_css_class('hive-row-in')
        total = A.duration(self.options, 220) + step * A.ROW_STEP_MS + 80
        GLib.timeout_add(total, lambda r=row: (r.remove_css_class('hive-row-in'), GLib.SOURCE_REMOVE)[1])

    def _intro_columns(self):
        """Tiles per visual row (1 in list-like views); the grid overrides it so a whole grid row appears together."""
        return 1

    # ---- folder item counts (computed off the main thread, cached by (path, mtime, hidden))
    def _size_cell(self, entry):
        if not entry.is_dir or entry.special or not entry.path:
            return size_text(entry)
        key = (entry.path, entry.mtime, bool(self.options.get('show_hidden')))
        hit = self._counts.get(key)
        if hit is not None:
            return hit
        self._request_count(key)
        return '\u2026'

    def _request_count(self, key):
        if key in self._counting or len(self._counting) > 64:
            return
        self._counting.add(key)

        def work():
            count, capped = fs.count_items(key[0], key[2])
            GLib.idle_add(lambda: (self._count_ready(key, items_text(count, capped) or '\u2014'), GLib.SOURCE_REMOVE)[1])
        workers.submit(work)

    def _count_ready(self, key, text):
        self._counting.discard(key)
        if len(self._counts) > 3000:
            self._counts.clear()
        self._counts[key] = text
        for row, item in list(self._bound.items()):
            if item.entry.path == key[0] and key[1] == item.entry.mtime:
                self._parts[row][4].set_text(text)

    def _row_of(self, entry):
        for row, item in self._bound.items():
            if item.entry is entry:
                return row
        return None

    def _entry_at(self, x, y):
        """The entry under a point of the list view (or None for empty space)."""
        try:
            widget = self.view.pick(x, y, Gtk.PickFlags.DEFAULT)
        except Exception:
            return None
        while widget is not None:
            item = self._bound.get(widget)
            if item is None and widget is not self.view:
                # The cell GTK lays out is bigger than the tile / row we put in it (a grid tile has a margin all around it). A press
                # there selects the item - GTK's own gesture does that - so it must also drag, hover, open the menu and not count
                # as a press on empty space (which cleared the selection a moment after GTK had made it).
                item = self._bound.get(widget.get_first_child())
            if item is not None:
                return item.entry
            if widget is self.view:
                return None
            widget = widget.get_parent()
        return None

    # ------------------------------------------------------------------ controllers
    def _build_controllers(self):
        right = Gtk.GestureClick.new()
        right.set_button(3)
        right.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        right.connect('pressed', self._on_right_click)
        self.view.add_controller(right)

        middle = Gtk.GestureClick.new()
        middle.set_button(2)
        middle.connect('released', self._on_middle)
        self.view.add_controller(middle)

        left = Gtk.GestureClick.new()
        left.set_button(1)
        left.connect('pressed', self._on_left_press)
        self.view.add_controller(left)

        source = Gtk.DragSource.new()
        source.set_actions(Gdk.DragAction.COPY | Gdk.DragAction.MOVE)
        source.connect('prepare', self._on_drag_prepare)
        source.connect('drag-end', self._on_dnd_end)
        source.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)   # before the item widgets' own click handling
        self.view.add_controller(source)

        motion = Gtk.EventControllerMotion.new()
        motion.connect('motion', self._on_motion)
        motion.connect('leave', self._on_leave)
        self.view.add_controller(motion)

        try:
            target = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY | Gdk.DragAction.MOVE)
        except TypeError:
            target = Gtk.DropTarget.new(Gdk.FileList.__gtype__, Gdk.DragAction.COPY | Gdk.DragAction.MOVE)
        target.connect('motion', self._on_drop_motion)
        target.connect('leave', self._on_drop_leave)
        target.connect('drop', self._on_drop)
        self.view.add_controller(target)

    def _to_self(self, x, y):
        return _origin(self.view, self, x, y)

    def _on_right_click(self, gesture, n_press, x, y):
        entry = self._entry_at(x, y)
        if entry is not None and entry not in self.selected_entries():
            self._select_entries([entry])
        elif entry is None:
            self._sel_set([])
        px, py = self._to_self(x, y)
        self.on_context(entry, px, py)

    def _on_middle(self, gesture, n_press, x, y):
        entry = self._entry_at(x, y)
        if entry is not None:
            self.on_middle_click(entry)

    def _on_left_press(self, gesture, n_press, x, y):
        if self._entry_at(x, y) is None:
            state = gesture.get_current_event_state() if hasattr(gesture, 'get_current_event_state') else 0
            if not state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK):
                self._sel_set([])

    def _on_motion(self, controller, x, y):
        entry = self._entry_at(x, y)
        if entry is not self._hover:
            self._hover_glyph(self._hover, False)
            self._hover = entry
            self._hover_glyph(entry, True)
            self.on_hover(entry)

    def _on_leave(self, controller):
        if self._hover is not None:
            self._hover_glyph(self._hover, False)
            self._hover = None
            self.on_hover(None)

    def _on_row_activate(self, view, position):
        if 0 <= position < len(self._order):
            entry = self._order[position]
            if entry not in self.selected_entries():
                self._select_entries([entry])
            self.on_activate(entry)

    # ---- drag and drop (same behaviour as the honeycomb)
    def _drag_entry_at(self, x, y):
        """The entry a press at (x, y) drags. As in Windows: a press on a file's tile or row (the area that lights up) drags the file;
        a press on the gaps between them or on empty space draws a selection box."""
        return self._entry_at(x, y)

    def _on_drag_prepare(self, source, x, y):
        entry = self._drag_entry_at(x, y)
        if entry is None or entry.special in PLACE_SPECIALS or not entry.path:
            return None
        if entry not in self.selected_entries():
            self._select_entries([entry])
        paths = [e.path for e in self.selected_entries() if e.special != 'trashed' and e.path]
        if not paths:
            return None
        self._drag_paths = paths
        self._set_drag_icon(source, entry, len(paths))
        files = Gdk.FileList.new_from_list([Gio.File.new_for_path(p) for p in paths])
        return Gdk.ContentProvider.new_for_value(GObject.Value(Gdk.FileList.__gtype__, files))

    def _set_drag_icon(self, source, entry, count):
        """The picture that follows the pointer while dragging: the file's own icon from the theme, or the drawn glyph when the theme
        has none. (Before, the list view dragged an empty box.)"""
        try:
            gicon = gicon_for(entry)
            paintable = None
            if not fallbackicons.use_drawing_for_entry(gicon):
                theme = Gtk.IconTheme.get_for_display(self.get_display())
                paintable = theme.lookup_gicon(gicon, 40, max(1, self.get_scale_factor()), Gtk.TextDirection.NONE, 0)
            if paintable is None:
                import cairo
                from .icons import draw_icon
                kind, color, ink = fallbackicons.entry_look(entry)
                surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 48, 48)
                draw_icon(cairo.Context(surface), kind, 24, 24, 44, color, ink, 0.0)
                paintable = surface_to_texture(surface)
            if paintable is not None:
                source.set_icon(paintable, 20, 20)
        except Exception as exc:
            log_warn(f'drag icon: {exc!r}')

    def _on_dnd_end(self, source, drag, delete_data):
        self._drag_paths = []
        self._set_drop_row(None)

    def _drop_entry(self, x, y):
        entry = self._entry_at(x, y)
        if entry is not None and entry.is_dir and (entry.special is None or (entry.special in PLACE_SPECIALS and entry.path)) \
                and entry not in self.selected_entries():
            return entry
        return None

    def _set_drop_row(self, entry):
        row = self._row_of(entry) if entry is not None else None
        if row is self._drop_row:
            return
        if self._drop_row is not None:
            self._drop_row.remove_css_class('hive-drop')
        self._drop_row = row
        if row is not None:
            row.add_css_class('hive-drop')

    def _on_drop_motion(self, target, x, y):
        self._set_drop_row(self._drop_entry(x, y))
        return Gdk.DragAction.MOVE if self._drag_paths else Gdk.DragAction.COPY

    def _on_drop_leave(self, target):
        self._set_drop_row(None)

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
        entry = self._drop_entry(x, y)
        self._set_drop_row(None)
        self.on_drop(paths, entry, copy)
        return True

    # ------------------------------------------------------------------ selection plumbing
    def _sel_get(self):
        bits = self._sel_model.get_selection()
        if bits is None:
            return []
        return [bits.get_nth(i) for i in range(bits.get_size())]

    def _sel_set(self, positions, emit=True):
        self._quiet += 1
        try:
            self._sel_model.unselect_all()
            for start, length in runs(positions):
                self._sel_model.select_range(start, length, False)
        finally:
            self._quiet -= 1
        if emit:
            self._emit_selection(programmatic=True)

    def _on_model_changed(self, model, position, n_items):
        if not self._quiet:
            self._emit_selection(programmatic=False)

    def _emit_selection(self, programmatic):
        chosen = self._sel_get()
        if not programmatic:
            if len(chosen) == 1:
                self._cursor = self._anchor = chosen[0]
            elif chosen and self._cursor not in chosen:
                self._cursor = chosen[-1]
                self._anchor = chosen[0]
        self.on_selection(self.selected_entries())

    def _select_entries(self, entries):
        ids = {id(e) for e in entries}
        self._sel_set([i for i, e in enumerate(self._order) if id(e) in ids])

    # ------------------------------------------------------------------ public API (mirrors HiveCanvas)
    @property
    def query(self):
        return self._query

    def selected_entries(self):
        return [self._order[p] for p in self._sel_get() if p < len(self._order)]

    def focused_entry(self):
        if self._hover is not None:
            return self._hover
        if self._cursor is not None and 0 <= self._cursor < len(self._order):
            return self._order[self._cursor]
        return None

    def shown_entries(self):
        return list(self._order)

    def count(self):
        return len(self._entries)

    def set_single_click(self, value):
        self._single_click = bool(value)
        self.view.set_single_click_activate(self._single_click)

    def set_renderer(self, name):
        pass

    def sync_options(self):
        self.set_single_click(self.options.get('single_click', False))
        self.apply_col_widths()
        self.refresh_headers()

    def release_textures(self):
        """Release memory now: the picture cache of this view (thumbnail textures). Rows that are on screen keep their own reference."""
        count = len(self._textures)
        self._textures.clear()
        return count

    def reset_caches(self):
        self.refresh_headers()
        for row, item in list(self._bound.items()):
            self._fill(row, item)

    def _thumb_texture(self, entry):
        """Image / video thumbnail as an icon (requested in the background the first time)."""
        loader = self.thumbs
        if loader is None or entry.is_dir or entry.special or not entry.path or not thumbs_mod.wants_thumb(entry):
            return None
        key = (entry.path, entry.mtime)
        texture = self._textures.get(key)
        if texture is not None:
            self._textures.move_to_end(key)
            return texture
        surface = loader.cached(entry.path, entry.mtime)
        if surface is None:
            if not loader.failed(entry.path, entry.mtime):
                loader.request(entry.path, entry.mtime, entry.thumb_path)
            return None
        texture = surface_to_texture(surface)
        if texture is not None:
            self._textures[key] = texture
            while len(self._textures) > resources.plan(runtime.options)['list_textures']:
                self._textures.popitem(last=False)
        return texture

    def thumb_ready(self, path, mtime, surface):
        if surface is None:
            return
        for row, item in list(self._bound.items()):
            if item.entry.path == path:
                self._fill(row, item)

    def set_tags(self, mapping):
        self._tags = mapping
        changed = set()
        for item in self._items:
            names = mapping.get(item.entry.path, ())
            tags = tuple(tag_colors.color_of(n) for n in list(names)[:3])
            if tags != item.tags:
                item.tags = tags
                changed.add(id(item))
        for row, item in list(self._bound.items()):         # only the visible tiles whose dots really changed are redrawn
            if id(item) in changed:
                self._fill(row, item)

    def set_entries(self, entries, title, can_up, keep_view=False, select_paths=None, keep_query=False):
        keep = [e.path for e in self.selected_entries()] if keep_view else []
        if not keep_view:
            self._intro_until = time.monotonic() + 0.35         # rows bound in the next moments play the entrance animation
        old_tags = {it.entry.path: it.tags for it in self._items}
        self._entries = list(entries)
        self._items = []
        for entry in self._entries:
            item = EntryItem(entry)
            item.tags = old_tags.get(entry.path, ()) if keep_view else ()
            self._items.append(item)
        if not keep_view and not keep_query and self._query:
            self._query = ''
            self.on_query('')
        self._cursor = self._anchor = None
        adjustment = self.scroller.get_vadjustment()
        at = adjustment.get_value() if keep_view and adjustment is not None else 0
        self._rebuild()
        self.refresh_headers()
        wanted = list(select_paths or keep)
        if wanted:
            self.select_paths(wanted)
        elif at <= 0:
            self._scroll_to_top()

    def _scroll_to_top(self):
        """GTK keeps a list anchored to the item it was showing, so replacing the contents could open a folder in its middle.
        Setting the scroll bar alone does not move that anchor; scroll_to (GTK 4.12+) does."""
        if self.store.get_n_items() and hasattr(self.view, 'scroll_to'):
            self.view.scroll_to(0, Gtk.ListScrollFlags.NONE, None)
        self._to_top()
        GLib.idle_add(self._to_top)          # once more after the new contents are laid out

    def _to_top(self):
        adjustment = self.scroller.get_vadjustment()
        if adjustment is not None:
            adjustment.set_value(0)
        return GLib.SOURCE_REMOVE

    def _rebuild(self):
        filtering = bool(self._query) and self.local_filter
        if filtering:
            query = self._query.casefold()
            ranked = []
            for index, entry in enumerate(self._entries):
                rank = lens.rank_match(entry.name_cf, query)
                if rank is not None:
                    ranked.append((rank, index))
            ranked.sort()
            picks = [index for _rank, index in ranked]
        else:
            picks = range(len(self._entries))
        self._order = [self._entries[i] for i in picks]
        self._order_items = [self._items[i] for i in picks]
        self._index = {id(e): n for n, e in enumerate(self._order)}
        self._quiet += 1
        try:
            self.store.splice(0, self.store.get_n_items(), self._order_items)
        finally:
            self._quiet -= 1
        if not self._order:
            self.message.set_text('No matches' if filtering else (self.extra_message or 'Nothing here'))
            self.pages.set_visible_child_name('msg')
        else:
            self.pages.set_visible_child_name('list')
        self._cursor = self._anchor = None
        if filtering and self._order:
            self._sel_set([0])
            self._cursor = self._anchor = 0
        else:
            self.on_selection([])

    def select_paths(self, paths, pan=True):
        wanted = set(paths)
        found = [n for n, e in enumerate(self._order) if e.path in wanted]
        if not found:
            return False
        self._sel_set(found)
        self._cursor = found[-1]
        self._anchor = found[0]
        self._reveal(found[-1])
        return True

    def select_all(self):
        self._sel_set(list(range(len(self._order))))
        self._cursor = len(self._order) - 1 if self._order else None
        self._anchor = 0 if self._order else None

    def invert_selection(self):
        chosen = set(self._sel_get())
        self._sel_set([n for n in range(len(self._order)) if n not in chosen])

    def clear_selection(self):
        self._sel_set([])

    def set_query(self, text):
        if text == self._query:
            return
        self._query = text
        self.on_query(text)
        self._remember_places()
        self._rebuild()

    def _remember_places(self):
        """Before a search re-filters the view: where every entry is now, so the rows can glide to their new places (animation setting 'rows')."""
        from . import animations
        if animations.mode(self.options, 'anim_rows') == 'off' or not self._bound:
            self._slide = None
            return
        adjustment = self.scroller.get_vadjustment() if self.scroller is not None else None
        scroll = adjustment.get_value() if adjustment is not None else 0.0
        self._slide = ({e.path: n for n, e in enumerate(self._order)}, scroll, time.monotonic() + SLIDE_WINDOW)

    # ------------------------------------------------------------------ geometry for popovers
    def anchor_for(self, path):
        for n, entry in enumerate(self._order):
            if entry.path == path:
                return self._anchor_at(n, entry)
        return None

    def focus_anchor(self):
        entry = self.focused_entry()
        if entry is None:
            return None
        n = self._index.get(id(entry))
        return self._anchor_at(n, entry) if n is not None else None

    def _anchor_at(self, position, entry):
        row = self._row_of(entry)
        if row is None:
            self._reveal(position)
            row = self._row_of(entry)
        if row is not None:
            x, y = _origin(row, self, 0.0, 0.0)
            width, height = max(row.get_width(), 120), max(row.get_height(), 24)
            return x + min(width, 360) / 2, y + height / 2, height / 2
        return self.get_width() / 2, 90.0, 14.0

    def _reveal(self, position):
        view = self.view
        if hasattr(view, 'scroll_to') and hasattr(Gtk, 'ListScrollFlags'):
            try:
                view.scroll_to(position, Gtk.ListScrollFlags.NONE, None)
                return
            except Exception as exc:
                log_warn(f'scroll_to failed: {exc!r}')
        adjustment = self.scroller.get_vadjustment()
        if adjustment is None:
            return
        step = self._row_px()
        top, bottom = position * step, (position + 1) * step
        if top < adjustment.get_value():
            adjustment.set_value(top)
        elif bottom > adjustment.get_value() + adjustment.get_page_size():
            adjustment.set_value(bottom - adjustment.get_page_size())

    # ------------------------------------------------------------------ keyboard (called by the window first)
    def on_key(self, keyval, state):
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
            if self._sel_get():
                self._sel_set([])
                return True
            return False
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_ISO_Enter):
            chosen = self.selected_entries()
            if len(chosen) > 1:
                self.on_activate_many(chosen)
                return True
            if len(chosen) == 1:
                self.on_activate(chosen[0])
                return True
            if self._query and self._order:
                self.on_activate(self._order[0])
                return True
            return False
        if keyval == Gdk.KEY_Menu or (keyval == Gdk.KEY_F10 and shift):
            entry = self.focused_entry()
            anchor = self.focus_anchor() if entry is not None else None
            if anchor is not None:
                self.on_context(entry, anchor[0], anchor[1])
            else:
                self.on_context(None, self.get_width() / 2, self.get_height() / 2)
            return True
        if not self._order:
            return False
        last = len(self._order) - 1
        current = self._cursor if self._cursor is not None else (self._sel_get() or [None])[-1]
        if ctrl and not alt and not shift:
            steps = {Gdk.KEY_Up: -1, Gdk.KEY_KP_Up: -1, Gdk.KEY_Down: 1, Gdk.KEY_KP_Down: 1, Gdk.KEY_Page_Up: -PAGE_ROWS, Gdk.KEY_Page_Down: PAGE_ROWS}
            if keyval in steps or keyval in (Gdk.KEY_Home, Gdk.KEY_End):
                base = 0 if current is None else current
                target = 0 if keyval == Gdk.KEY_Home else last if keyval == Gdk.KEY_End else (base if current is None else base + steps[keyval])
                self._cursor = max(0, min(last, target))
                self._cursor_shown = True
                self._reveal(self._cursor)
                self._mark_cursor()
                return True
            if keyval == Gdk.KEY_space and self._cursor is not None:
                chosen = set(self._sel_get())
                chosen.symmetric_difference_update({self._cursor})
                self._sel_set(sorted(chosen))
                self._anchor = self._cursor
                self._cursor_shown = True
                self._mark_cursor()
                return True
        moves = {Gdk.KEY_Up: -1, Gdk.KEY_KP_Up: -1, Gdk.KEY_Down: 1, Gdk.KEY_KP_Down: 1,
                 Gdk.KEY_Page_Up: -PAGE_ROWS, Gdk.KEY_Page_Down: PAGE_ROWS}
        if keyval in moves and not alt:
            if current is None:
                self._move(0 if moves[keyval] > 0 else last, False)
            else:
                self._move(max(0, min(last, current + moves[keyval])), shift)
            return True
        if keyval == Gdk.KEY_Home:
            self._move(0, shift)
            return True
        if keyval == Gdk.KEY_End:
            self._move(last, shift)
            return True
        if keyval in (Gdk.KEY_Left, Gdk.KEY_Right) and not (ctrl or alt or shift or self._query):
            # Left = parent folder, Right = enter the selected folder (Nautilus / Dolphin / Thunar column-style keys)
            if keyval == Gdk.KEY_Left:
                self.on_up()
                return True
            chosen = self.selected_entries()
            if len(chosen) == 1 and chosen[0].is_dir:
                self.on_activate(chosen[0])
                return True
            return False
        if keyval in (Gdk.KEY_Left, Gdk.KEY_Right, Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab):
            return False
        if not ctrl and not alt:
            code = Gdk.keyval_to_unicode(keyval)
            if code >= 32 and code != 127:
                char = chr(code)
                if char.isprintable() and not (char == ' ' and not self._query):
                    self.set_query(self._query + char)
                    return True
        return False

    def _mark_cursor(self):
        """Outline the keyboard cursor row (only after Ctrl+arrows, where it differs from the selection)."""
        wanted = self._order[self._cursor] if (self._cursor_shown and self._cursor is not None and 0 <= self._cursor < len(self._order)) else None
        for row, item in self._bound.items():
            if wanted is not None and item.entry is wanted:
                row.add_css_class('hive-cursor')
            else:
                row.remove_css_class('hive-cursor')

    def _move(self, target, extend):
        if extend:
            anchor = self._anchor if self._anchor is not None else (self._cursor if self._cursor is not None else target)
            low, high = sorted((anchor, target))
            self._sel_set(list(range(low, high + 1)))
            self._anchor = anchor
        else:
            self._sel_set([target])
            self._anchor = target
        self._cursor = target
        self._cursor_shown = False
        self._mark_cursor()
        self._reveal(target)
