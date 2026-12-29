# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The inspector sidebar. It is not a copy of the usual "details pane": it is an active workspace for whatever is selected.
#   a folder  -> GitHub-style tree you can expand and COPY (ASCII / Markdown / JSON / paths), what it is made of (a stacked bar
#                by file type), largest and newest files, git branch / changes / last commit, a README preview, tags
#   a file    -> preview (image, first lines of text), image size / line count / media info, SHA-256 / MD5 on demand, copy as
#                path / URI / Markdown link / shell-quoted, open with ..., tags
#   several   -> totals, composition, copy the list or the tree of the selection, compress, batch rename, tags
#   places / trash -> free space, restore / empty / unmount
# Everything slow (folder scans, git, hashing, media probing) runs in a worker thread and is dropped if the selection changed.

import datetime
import grp
import os
import time
from collections import OrderedDict
import pwd
import shutil
import stat as statmod
import subprocess
import threading

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Gdk', '4.0')
gi.require_version('Pango', '1.0')
from gi.repository import Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

from . import responsive
from . import fs  # noqa: E402
from . import foldertools, gitinfo, openwith, workers  # noqa: E402
from .cloud import policy as cloud_policy  # noqa: E402
from . import externalthumbs  # noqa: E402
from . import shapes as S  # noqa: E402
from . import sprites  # noqa: E402
from .archive import detect as detect_archive  # noqa: E402
from .filetypes import KIND_LABELS, PLACE_SPECIALS, kind_color  # noqa: E402
from . import runtime, thumbs  # noqa: E402
from .perflog import perf  # noqa: E402
from .widgets import ClickBox, tick_button  # noqa: E402
from .menu import ActionMenuButton  # noqa: E402
from .tags import STANDARD  # noqa: E402
from .themes import TREE_FORMATS  # noqa: E402
from .treeview import TreePanel  # noqa: E402

UPDATE_DELAY_MS = 120


def _when(timestamp):
    try:
        return datetime.datetime.fromtimestamp(timestamp).strftime('%Y-%m-%d  %H:%M')
    except (OverflowError, OSError, ValueError):
        return '?'


def _rgb_hex(color):
    return '#%02x%02x%02x' % tuple(int(max(0, min(1, c)) * 255) for c in color)


def make_card(title=None):
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    box.add_css_class('hive-card')
    if title:
        label = Gtk.Label(label=title.upper())
        label.set_xalign(0.0)
        label.add_css_class('hive-card-title')
        box.append(label)
    return box


class WrapLayout(Gtk.LayoutManager):
    """Children side by side, wrapping onto new lines. (Gtk.FlowBox measured fewer lines than it drew here, so rows overlapped.)"""

    def __init__(self, spacing, row_spacing=3):
        super().__init__()
        self.spacing, self.row_spacing = spacing, row_spacing

    def _children(self, widget):
        children, sizes = [], []
        child = widget.get_first_child()
        while child is not None:
            if child.should_layout():
                width = child.measure(Gtk.Orientation.HORIZONTAL, -1)[1]
                children.append(child)
                sizes.append((width, child.measure(Gtk.Orientation.VERTICAL, width)[1]))
            child = child.get_next_sibling()
        return children, sizes

    def do_get_request_mode(self, widget):
        return Gtk.SizeRequestMode.HEIGHT_FOR_WIDTH

    def do_measure(self, widget, orientation, for_size):
        _children, sizes = self._children(widget)
        widest = max((w for w, _h in sizes), default=0)
        whole = sum(w for w, _h in sizes) + self.spacing * max(0, len(sizes) - 1)
        if orientation == Gtk.Orientation.HORIZONTAL:
            return widest, whole, -1, -1
        lines = responsive.wrap_lines(sizes, whole if for_size < 0 else for_size, self.spacing)
        height = sum(max(sizes[i][1] for i in line) for line in lines) + self.row_spacing * max(0, len(lines) - 1)
        return height, height, -1, -1

    def do_allocate(self, widget, width, height, baseline):
        children, sizes = self._children(widget)
        y = 0
        for line in responsive.wrap_lines(sizes, width, self.spacing):
            x, tall = 0, max(sizes[i][1] for i in line)
            for i in line:
                area = Gdk.Rectangle()
                area.x, area.y, area.width, area.height = x, y, min(sizes[i][0], width), tall
                children[i].size_allocate(area, -1)
                x += sizes[i][0] + self.spacing
            y += tall + self.row_spacing


class WrapRow(Gtk.Box):
    """A row of small widgets that wraps onto more lines when the inspector is narrow (instead of being cut off)."""

    def __init__(self, spacing=6):
        super().__init__()
        self.set_layout_manager(WrapLayout(spacing))
        self.add_css_class('hive-wrap')


def make_chip(text, style=''):
    chip = Gtk.Label(label=text)
    chip.add_css_class('hive-chip')
    if style:
        chip.add_css_class(style)
    return chip


def mini_button(label, callback, danger=False, tooltip=''):
    button = Gtk.Button(label=label)
    button.set_has_frame(False)
    button.add_css_class('hive-mini')
    if danger:
        button.add_css_class('danger')
    if tooltip:
        button.set_tooltip_text(tooltip)
    button.set_focusable(False)
    button.connect('clicked', lambda _b: callback())
    return button


def note(text):
    label = Gtk.Label(label=text)
    label.set_xalign(0.0)
    label.set_wrap(True)
    label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
    label.add_css_class('hive-note')
    return label


def kv_grid(rows):
    grid = Gtk.Grid(column_spacing=12, row_spacing=3)
    for index, (key, value) in enumerate(rows):
        k = Gtk.Label(label=key)
        k.set_xalign(0.0)
        k.set_yalign(0.0)
        k.add_css_class('hive-kv-key')
        v = Gtk.Label(label=value)
        v.set_xalign(0.0)
        v.set_wrap(True)
        v.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        v.set_hexpand(True)
        v.add_css_class('hive-kv-val')
        grid.attach(k, 0, index, 1, 1)
        grid.attach(v, 1, index, 1, 1)
    return grid


def stat_rows(path):
    """[(label, value)] from lstat: permissions, owner, times, link target."""
    rows = []
    try:
        info = os.lstat(path)
    except OSError as exc:
        return [('Error', exc.strerror or str(exc))]
    if statmod.S_ISLNK(info.st_mode):
        try:
            rows.append(('Link to', os.readlink(path)))
        except OSError:
            pass
    rows.append(('Modified', _when(info.st_mtime)))
    rows.append(('Changed', _when(info.st_ctime)))
    rows.append(('Accessed', _when(info.st_atime)))
    rows.append(('Permissions', f'{statmod.filemode(info.st_mode)}  ({info.st_mode & 0o7777:04o})'))
    try:
        owner = pwd.getpwuid(info.st_uid).pw_name
    except KeyError:
        owner = str(info.st_uid)
    try:
        group = grp.getgrgid(info.st_gid).gr_name
    except KeyError:
        group = str(info.st_gid)
    rows.append(('Owner', f'{owner} : {group}'))
    return rows


class KindBar(Gtk.DrawingArea):
    """A stacked bar: parts = [(rgb, value)]."""

    def __init__(self):
        super().__init__()
        self._parts = []
        self.set_content_height(10)
        self.set_hexpand(True)
        self.set_draw_func(self._draw)

    def dispose(self):
        self.set_draw_func(None)

    def set_parts(self, parts):
        self._parts = [(c, v) for c, v in parts if v > 0]
        self.queue_draw()

    def _draw(self, area, ctx, width, height):
        total = sum(v for _c, v in self._parts) or 1
        radius = height / 2
        ctx.new_sub_path()
        ctx.arc(width - radius, radius, radius, -1.5708, 1.5708)
        ctx.arc(radius, radius, radius, 1.5708, 4.7124)
        ctx.close_path()
        ctx.clip()
        ctx.set_source_rgba(1, 1, 1, 0.08)
        ctx.rectangle(0, 0, width, height)
        ctx.fill()
        x = 0.0
        for color, value in self._parts:
            w = width * value / total
            ctx.set_source_rgb(*color)
            ctx.rectangle(x, 0, max(1.0, w - 1), height)
            ctx.fill()
            x += w


_SCAN_CACHE = OrderedDict()        # folder -> (monotonic time, dir mtime, scan result): revisiting a folder is instant
_SCAN_TTL = 45.0
_PREVIEW_MAX = (640, 300)
_PREVIEW_MAX_BYTES = 120 * 1024 * 1024


def _low_priority():
    """Background scans must not fight the window for CPU (the log showed 50-80% CPU while browsing big folders)."""
    try:
        os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 10)
    except (OSError, AttributeError):
        pass


def scan_cached(path):
    hit = _SCAN_CACHE.get(path)
    if hit is None:
        return None
    try:
        mtime = os.stat(path).st_mtime_ns
    except OSError:
        return None
    if time.monotonic() - hit[0] > _SCAN_TTL or hit[1] != mtime:
        _SCAN_CACHE.pop(path, None)
        return None
    _SCAN_CACHE.move_to_end(path)
    return hit[2]


def scan_and_store(path, stop, limit=60000):
    began = time.perf_counter()
    result = foldertools.scan_tree(path, stop, max_items=limit)
    perf.record('folder_scan', (time.perf_counter() - began) * 1000.0, {'files': (result or {}).get('files', 0), 'path': path})
    if result is not None and not stop():                       # a scan that was cancelled halfway is not worth keeping
        try:
            _SCAN_CACHE[path] = (time.monotonic(), os.stat(path).st_mtime_ns, result)
            while len(_SCAN_CACHE) > 48:
                _SCAN_CACHE.popitem(last=False)
        except OSError:
            pass
    return result


class Inspector(Gtk.Box):
    def __init__(self, window):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.window = window
        self.add_css_class('hive-side')
        self._ambs = []                       # menus / bars of the current cards, disposed at every rebuild
        self._token = 0
        self._timer = 0
        self._pane = None
        self._tree = None
        self._icon_cache = {}
        self._hash_stop = None
        self._sig = None
        self._sig_time = 0.0
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_propagate_natural_width(False)
        scroller.set_min_content_width(0)
        scroller.set_vexpand(True)
        self._body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self._body.add_css_class('hive-side-body')
        scroller.set_child(self._body)
        self.append(scroller)
        self.set_size_request(0, -1)

    # ------------------------------------------------------------------ scheduling
    def _fade_content(self):
        from . import animations
        self._body.set_opacity(1.0)
        children = []
        child = self._body.get_first_child()
        while child is not None:
            children.append(child)
            child = child.get_next_sibling()
        # fade only: a sliding margin re-lays-out the whole inspector (tree included) on every frame of the animation
        animations.stagger_in(children, self.window.options, 'anim_inspector', limit=6, distance=0)

    def refresh_look(self):
        self._icon_cache = {}
        self.update(self._pane, now=True)

    def update(self, pane, now=False):
        """Show information for `pane`'s selection (debounced so fast navigation does not thrash)."""
        self._pane = pane
        if not now and pane is not None and self._signature(pane) == self._sig and time.monotonic() - self._sig_time < 5.0:
            perf.count('inspector_skipped')          # same folder, same selection (a folder refresh): nothing to redraw
            return
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0
        if now:
            self._rebuild()
        else:
            self._timer = GLib.timeout_add(UPDATE_DELAY_MS, self._rebuild)

    @staticmethod
    def _signature(pane):
        try:
            return (pane.kind, pane.location, tuple(e.path for e in pane.selection[:64]), len(pane.selection))
        except Exception:
            return None

    def _rebuild(self):
        self._sig = self._signature(self._pane) if self._pane is not None else None
        self._sig_time = time.monotonic()
        with perf.span('inspector_rebuild'):
            self._rebuild_inner()

    def _rebuild_inner(self):
        self._timer = 0
        self._token += 1
        if self._hash_stop is not None:
            self._hash_stop[0] = True
            self._hash_stop = None
        for owner in self._ambs:               # menus / drawn bars of the cards below: cut their callback loops (see menu.ActionMenuButton)
            try:
                owner.dispose()
            except Exception:
                pass
        self._ambs = []
        child = self._body.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self._body.remove(child)
            child = following
        pane = self._pane
        if pane is None or pane.location is None:
            return GLib.SOURCE_REMOVE
        try:
            self._build(pane)
        except Exception as exc:  # the sidebar must never take the app down
            from .log import log_error
            log_error(f'inspector: {exc!r}')
            self._body.append(note('Could not show details for this item.'))
        self._fade_content()
        return GLib.SOURCE_REMOVE

    def _build(self, pane):
        entries = [e for e in pane.selection]
        if pane.kind == 'places':
            if len(entries) == 1:
                self._place(pane, entries[0])
            else:
                self._body.append(self._header('Places', 'Folders, bookmarks, drives, network and the Trash', 'home'))
                self._body.append(note('Select a place to see details and actions. Double-click opens it.'))
            return
        if pane.kind == 'trash':
            self._trash(pane, entries)
            return
        if pane.kind == 'recent' and not entries:
            self._body.append(self._header('Recent', 'Files you opened lately, from any application', 'folder'))
            self._body.append(note('Select a file to see its details. “Show in Folder” in the right-click menu opens its folder.'))
            return
        if not entries:
            self._folder(pane, pane.location, None, current=True)
        elif len(entries) == 1:
            entry = entries[0]
            if entry.is_dir:
                self._folder(pane, entry.path, entry, current=False)
            else:
                self._file(pane, entry)
        else:
            self._multi(pane, entries)

    # ------------------------------------------------------------------ async helper
    def _bg(self, work, done):
        token = self._token

        def run():
            _low_priority()
            try:
                result = work(lambda: token != self._token)
            except Exception:
                result = None
            GLib.idle_add(lambda: (done(result) if token == self._token else None, GLib.SOURCE_REMOVE)[1])
        workers.submit(run)

    # ------------------------------------------------------------------ building blocks
    def _icon_texture(self, kind):
        from . import render
        texture = self._icon_cache.get(kind)
        if texture is None:
            texture = self._icon_cache[kind] = render.surface_to_texture(sprites.render_sprite(kind, 0, False, 0, 2))
        return texture

    def _load_preview(self, picture, path):
        """Show something at once (the cached thumbnail or the photo's embedded preview: a few KB of reading), then replace it with
        a properly scaled decode. All decoding happens on a worker thread; stale results (the selection moved on) are dropped."""
        token = self._token

        def show(pixbuf):
            if pixbuf is not None and token == self._token:
                picture.set_paintable(Gdk.Texture.new_for_pixbuf(pixbuf))
            return GLib.SOURCE_REMOVE

        def run():
            try:
                try:
                    size = os.path.getsize(path)
                except OSError:
                    size = 0
                if not cloud_policy.preview_allowed(path, size, externalthumbs.kind_of(path)):
                    from .cloud import fileopen
                    held = fileopen.cached_copy(path, int(os.path.getmtime(path)))      # Hive's own file cache: a local copy
                    if held is None:
                        return                                      # a cloud file: reading it for a preview would download it
                    path_for_preview = held
                else:
                    path_for_preview = path
                if externalthumbs.kind_of(path) == 'pdf':          # first page of a PDF through poppler's pdftoppm (when installed)
                    began = time.perf_counter()
                    png = externalthumbs.pdf_page(path_for_preview, max(_PREVIEW_MAX))
                    perf.record('preview_pdf', (time.perf_counter() - began) * 1000.0)
                    if png:
                        gi.require_version('GdkPixbuf', '2.0')
                        from gi.repository import GdkPixbuf
                        loader = GdkPixbuf.PixbufLoader()
                        loader.write(png)
                        loader.close()
                        GLib.idle_add(show, loader.get_pixbuf())
                    return
                if os.path.getsize(path_for_preview) > _PREVIEW_MAX_BYTES:
                    return
                gi.require_version('GdkPixbuf', '2.0')
                from gi.repository import GdkPixbuf
                early = None
                cached = thumbs.thumb_path_for(path)
                if cached and os.path.exists(cached):
                    early = GdkPixbuf.Pixbuf.new_from_file(cached)
                elif runtime.get('thumb_exif', True):
                    early = thumbs.exif_pixbuf(path_for_preview, GdkPixbuf)
                if early is not None:
                    GLib.idle_add(show, early)
                began = time.perf_counter()
                pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(path_for_preview, _PREVIEW_MAX[0], _PREVIEW_MAX[1], True)
                pixbuf = pixbuf.apply_embedded_orientation() or pixbuf
                perf.record('preview_decode', (time.perf_counter() - began) * 1000.0, {'early': early is not None})
                GLib.idle_add(show, pixbuf)
            except Exception:
                pass
        workers.submit(run)

    def _header(self, name, subtitle, kind, image_path=None):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        if image_path:
            picture = Gtk.Picture()                     # filled in by _load_preview: decoding a photo here froze the window for 100-450 ms
            picture.set_can_shrink(True)
            if hasattr(picture, 'set_content_fit'):
                picture.set_content_fit(Gtk.ContentFit.CONTAIN)
            picture.set_size_request(-1, 150)
            box.append(picture)
            self._load_preview(picture, image_path)
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        if not image_path:
            try:
                image = Gtk.Image.new_from_paintable(self._icon_texture(kind))
                image.set_pixel_size(58)
                row.append(image)
            except Exception:
                pass
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        text.set_hexpand(True)
        text.set_valign(Gtk.Align.CENTER)
        title = Gtk.Label(label=name)
        title.set_xalign(0.0)
        title.set_wrap(True)
        title.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        title.add_css_class('hive-side-name')
        text.append(title)
        sub = Gtk.Label(label=subtitle)
        sub.set_xalign(0.0)
        sub.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        sub.add_css_class('hive-side-sub')
        text.append(sub)
        row.append(text)
        box.append(row)
        return box

    def _copy_actions(self, paths, tree_for=None):
        """Menu builder: every way of copying these paths (+ tree formats for a folder)."""
        window = self.window

        def build():
            home = os.path.expanduser('~')
            actions = []
            if len(paths) == 1:
                for label, text in foldertools.path_formats(paths[0], home):
                    actions.append((label, lambda t=text, l=label: window.copy_text(t, l), ''))
            else:
                actions.append(('Full paths (one per line)', lambda: window.copy_text('\n'.join(paths), 'paths'), ''))
                actions.append(('Names only', lambda: window.copy_text('\n'.join(os.path.basename(p.rstrip('/')) for p in paths), 'names'), ''))
                actions.append(('Shell-quoted, on one line', lambda: window.copy_text(' '.join(foldertools.shlex.quote(p) for p in paths), 'paths'), ''))
                actions.append(('file:// URIs', lambda: window.copy_text('\n'.join(foldertools.path_formats(p, home)[4][1] for p in paths), 'URIs'), ''))
            if tree_for:
                actions.append(('', None, 'sep'))
                for fmt, label in (('ascii', 'Tree as text'), ('markdown', 'Tree as Markdown'), ('json', 'Tree as JSON'), ('paths', 'Tree as a path list')):
                    actions.append((label, lambda f=fmt: self._copy_tree(tree_for, f), ''))
            return actions
        return build

    def _copy_tree(self, root, fmt):
        opts = self.window.options
        window = self.window

        def work(stop):
            if isinstance(root, list):
                return foldertools.selection_tree(root, fmt, opts['tree_depth'], opts['tree_hidden'], opts['tree_skip_junk'])
            text, count, truncated = foldertools.tree_text(root, fmt, opts['tree_depth'], opts['tree_hidden'], opts['tree_skip_junk'])
            return text

        def done(text):
            if text:
                window.copy_text(text, 'tree' + f' ({len(text.splitlines())} ' + 'lines' + ')')
        self._bg_always(work, done)

    def _add_details(self, card, rows, path):
        """The facts grid; the lstat() part arrives later for a cloud path (it can take seconds there)."""
        if not fs.is_remote(path):
            card.append(kv_grid(rows + stat_rows(path)))
            return
        slot = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        slot.append(kv_grid(rows))
        card.append(slot)

        def done(extra):
            if extra:
                slot.append(kv_grid(extra))
        self._bg(lambda stop: stat_rows(path), done)

    def _bg_always(self, work, done):
        """Like _bg but the result is delivered even if the selection changed meanwhile (copy actions)."""
        def run():
            try:
                result = work(lambda: False)
            except Exception:
                result = None
            GLib.idle_add(lambda: (done(result), GLib.SOURCE_REMOVE)[1])
        workers.submit(run)

    def _actions_row(self, pane, entries, folder_path=None):
        row = WrapRow(6)
        row.set_halign(Gtk.Align.START)
        paths = [e.path for e in entries] if entries else [folder_path]
        single = entries[0] if len(entries) == 1 else None
        if single is not None:
            row.append(mini_button('Open', lambda: pane._on_activate(single)))
        elif not entries:
            row.append(mini_button('Terminal', pane.open_terminal, tooltip='Open a terminal here (F4)'))
        copy = ActionMenuButton('Copy ▾', self._copy_actions(paths, tree_for=(paths[0] if len(paths) == 1 and (single.is_dir if single is not None else True)
                                                                                  else (paths if len(paths) > 1 else None))), css='hive-mini', group=self._ambs)
        row.append(copy.button)
        if single is not None and not single.is_dir:
            def apps():
                default, others = openwith.apps_for(single.content_type, 6)
                acts = [('Open with %s' % a.get_name(), lambda a=a: pane.open_with([single], a), '') for a in ([default] if default else []) + others]
                return acts + [('Open With…', lambda: pane.choose_app([single]), '')]
            row.append(ActionMenuButton('Open with ▾', apps, css='hive-mini', group=self._ambs).button)
        if single is not None and detect_archive(single.path):
            row.append(mini_button('Extract', lambda: pane.extract(single)))
        if entries:
            row.append(mini_button('Delete' if fs.is_remote(entries[0].path) else 'Trash', lambda: pane.trash_selection(entries), danger=True))
        return row

    def _tag_card(self, entries):
        paths = [e.path for e in entries if e.path and e.special not in PLACE_SPECIALS and e.special != 'trashed']
        if not paths:
            return None
        window = self.window
        card = make_card('Tags')
        dots = WrapRow(2)
        current = set()
        for path in paths:
            current |= {t.lower() for t in window.tag_store.get(path)}

        def toggle(tag):
            window.tag_store.toggle(paths, tag)
            window.tags_changed(paths)
            self.update(self._pane, now=True)

        for key, label, color in STANDARD:
            on = key in current
            button = ClickBox()
            button.add_css_class('hive-tagdot')
            button.set_tooltip_text(label)
            marker = Gtk.Label()
            marker.set_markup(f'<span foreground="{_rgb_hex(color)}">{"●" if on else "○"}</span>')
            button.append(marker)
            button.on_click = lambda _b, k=key: toggle(k)
            dots.append(button)
        card.append(dots)
        custom = [t for p in paths for t in window.tag_store.get(p) if t.lower() not in {k for k, _l, _c in STANDARD}]
        if custom:
            chips = WrapRow(4)
            for tag in sorted(set(custom))[:6]:
                chips.append(make_chip(tag, 'accent'))
            card.append(chips)
        entry = Gtk.Entry()
        entry.set_width_chars(1)
        entry.set_hexpand(True)
        entry.set_placeholder_text('Add a tag and press Enter')
        entry.add_css_class('hive-rename-entry')
        add_tag = lambda e=entry: (toggle(e.get_text().strip()) if e.get_text().strip() else None)    # noqa: E731
        entry.connect('activate', lambda e: add_tag(e))
        line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        line.append(entry)
        line.append(tick_button(add_tag, 'Add tag (Enter)'))
        card.append(line)
        return card

    # ------------------------------------------------------------------ folder
    def _folder(self, pane, path, entry, current):
        name = os.path.basename(path.rstrip('/')) or '/'
        self._body.append(self._header(name, os.path.dirname(path) or '/' if not current else path, 'folder'))
        self._body.append(self._actions_row(pane, [entry] if entry else [], path))
        # --- numbers (async)
        stats = make_card('Contents')
        big = Gtk.Label(label='Scanning…')
        big.set_xalign(0.0)
        big.add_css_class('hive-big')
        stats.append(big)
        detail = note('')
        stats.append(detail)
        bar = KindBar()
        self._ambs.append(bar)
        stats.append(bar)
        legend = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        legend.set_halign(Gtk.Align.START)
        flow = Gtk.FlowBox()
        flow.set_selection_mode(Gtk.SelectionMode.NONE)
        flow.set_max_children_per_line(4)
        flow.set_homogeneous(False)
        stats.append(flow)
        self._body.append(stats)
        lists = make_card('Largest and newest')
        lists.set_visible(False)
        self._body.append(lists)

        def scan_done(result):
            if not result:
                big.set_text('Unreadable')
                return
            big.set_text(foldertools.format_size(result['size']))
            detail.set_text(f'{result["files"]:,} ' + 'files' + f' · {result["folders"]:,} ' + 'folders'
                            + (' · first 60,000 items only' if result['truncated'] else ''))
            accent = S.cfg.palette['accent']
            parts = []
            for kind, (count, size) in sorted(result['by_kind'].items(), key=lambda kv: -(kv[1][1] or kv[1][0])):
                color = kind_color(kind, accent)
                parts.append((color, size if kind != 'folder' else 0))
                chip = Gtk.Label()
                chip.set_markup(f'<span foreground="{_rgb_hex(color)}">●</span> {KIND_LABELS.get(kind, kind)} {count:,}')
                chip.add_css_class('hive-chip')
                flow.append(chip)
            bar.set_parts(parts)
            for title, items in (('Largest', result['largest']), ('Newest', result['newest'])):
                if not items:
                    continue
                heading = Gtk.Label(label=title)
                heading.set_xalign(0.0)
                heading.add_css_class('hive-kv-key')
                lists.append(heading)
                for value, full in items:
                    line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
                    button = Gtk.Button()
                    button.set_has_frame(False)
                    button.set_focusable(False)
                    button.add_css_class('hive-toprow')          # a list line, not a full-height button
                    label = Gtk.Label(label=os.path.relpath(full, path))
                    label.set_xalign(0.0)
                    label.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
                    label.add_css_class('hive-tree-name')
                    button.set_child(label)
                    button.set_hexpand(True)
                    button.set_tooltip_text(full)
                    button.connect('clicked', lambda _b, p=full: pane.reveal(p))
                    line.append(button)
                    amount = Gtk.Label(label=foldertools.format_size(value) if title == 'Largest' else _when(value).split()[0])
                    amount.add_css_class('hive-tree-size')
                    line.append(amount)
                    lists.append(line)
            lists.set_visible(True)

        mode = runtime.get('folder_stats', 'balanced')
        if cloud_policy.skip_folder_scan(path):
            mode = 'off'                                    # never walk a remote tree for statistics
        limit = 20000 if mode == 'balanced' else 60000
        cached = scan_cached(path)
        if cached is not None:
            perf.count('folder_scan_cached')
            scan_done(cached)
        elif mode == 'off':
            big.set_text('Statistics are off')
            detail.set_text('Turn them on in Preferences > Behaviour')
        else:
            # start a moment later: the folder listing and the first thumbnails get the disk and the CPU first
            token = self._token

            def start_scan():
                if token == self._token:
                    self._bg(lambda stop: scan_and_store(path, stop, limit), scan_done)
                return GLib.SOURCE_REMOVE
            GLib.timeout_add(350, start_scan)

        # --- git
        git_card = make_card('Git')
        git_card.set_visible(False)
        self._body.append(git_card)

        def git_done(info):
            if not info:
                return
            git_card.set_visible(True)
            row = WrapRow(4)
            row.set_halign(Gtk.Align.START)
            row.append(make_chip('⎇ ' + (info['branch'] or '?'), 'accent'))
            if info['ahead']:
                row.append(make_chip(f'↑{info["ahead"]}', 'good'))
            if info['behind']:
                row.append(make_chip(f'↓{info["behind"]}', 'warn'))
            row.append(make_chip('clean' if info['clean'] else 'changes', 'good' if info['clean'] else 'warn'))
            git_card.append(row)
            if not info['clean']:
                counts = WrapRow(4)
                counts.set_halign(Gtk.Align.START)
                for key, label, style in (('modified', 'modified', 'warn'), ('added', 'staged', 'good'), ('deleted', 'deleted', 'bad'),
                                          ('untracked', 'untracked', ''), ('conflicts', 'conflicts', 'bad')):
                    if info[key]:
                        counts.append(make_chip(f'{info[key]} {label}', style))
                git_card.append(counts)
            if info['last']:
                git_card.append(kv_grid([('Last commit', f'{info["last"][0]}  {info["last"][1]}' + (f'  ({info["last"][2]})' if len(info['last']) > 2 else ''))]))
            if info['remote']:
                git_card.append(kv_grid([('Remote', info['remote'])]))
            if info['root'] != path:
                git_card.append(note('Repository root: ' + info['root']))

        self._bg(lambda stop: None if cloud_policy.skip_git(path) else gitinfo.read(path), git_done)

        # --- README (read off the main thread)
        def find_readme_work(stop):
            found = foldertools.find_readme(path)
            return (found, foldertools.read_head(found, 30)) if found else None

        readme_slot = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._body.append(readme_slot)

        def readme_done(result):
            if not result or not result[1]:
                return
            readme, text = result
            card = make_card(os.path.basename(readme))
            label = Gtk.Label(label=text)
            label.set_xalign(0.0)
            label.set_wrap(True)
            label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
            label.add_css_class('hive-kv-val')
            card.append(label)
            card.append(mini_button('Open README', lambda: pane.open_path(readme)))
            readme_slot.append(card)
        self._bg(find_readme_work, readme_done)

        # --- tree
        tree_card = make_card('Tree')
        controls = WrapRow(6)
        controls.set_halign(Gtk.Align.START)
        tree = TreePanel(lambda p: pane.reveal(p), lambda p: pane.navigate(p))
        tree.set_root(path, self.window.options['show_hidden'], S.cfg.palette['accent'])
        self._tree = tree
        controls.append(mini_button('Expand', lambda: tree.expand_all(2), tooltip='Expand two levels'))
        controls.append(mini_button('Collapse', tree.collapse_all))
        controls.append(ActionMenuButton('Copy tree ▾', lambda: self._tree_menu(tree, path), css='hive-mini', group=self._ambs).button)
        tree_card.append(controls)
        tree_card.append(tree)
        self._body.append(tree_card)

        # --- details + tags
        target = [entry] if entry else []
        details = make_card('Details')
        rows = [('Location', path if current else os.path.dirname(path) or '/')]
        self._add_details(details, rows, path)
        free_slot = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        details.append(free_slot)

        def free_done(free):
            if free:
                free_slot.append(kv_grid([('Free space', f'{foldertools.format_size(free[0])} / {foldertools.format_size(free[1])}')]))
        self._bg(lambda stop: fs_free(path), free_done)               # statvfs can block for seconds on a sleeping USB drive
        details.append(mini_button('All properties…', lambda: pane.show_properties(target or [pane_entry(path)])))
        self._body.append(details)
        tags = self._tag_card(target or [pane_entry(path)])
        if tags is not None:
            self._body.append(tags)

    def _tree_menu(self, tree, path):
        opts = self.window.options
        window = self.window
        mark = lambda on: '☑ ' if on else '☐ '   # noqa: E731
        actions = [('Copy what is shown', lambda: window.copy_text(tree.visible_text(opts['tree_format']), 'tree'), ''), ('', None, 'sep')]
        for fmt in TREE_FORMATS:
            actions.append(((('● ' if opts['tree_format'] == fmt else '○ ') + {'ascii': 'Text tree', 'markdown': 'Markdown list', 'json': 'JSON', 'paths': 'Path list'}[fmt]),
                            lambda f=fmt: self._set_tree_option('tree_format', f), ''))
        actions += [('', None, 'sep'),
                    ('Depth: %d  (click for +1)' % opts['tree_depth'], lambda: self._set_tree_option('tree_depth', opts['tree_depth'] % 8 + 1), ''),
                    (mark(opts['tree_skip_junk']) + 'Skip .git, node_modules, caches', lambda: self._set_tree_option('tree_skip_junk', not opts['tree_skip_junk']), ''),
                    (mark(opts['tree_hidden']) + 'Include hidden files', lambda: self._set_tree_option('tree_hidden', not opts['tree_hidden']), ''),
                    ('', None, 'sep'),
                    ('Copy the whole tree (by depth)', lambda: self._copy_tree(path, opts['tree_format']), '')]
        return actions

    def _set_tree_option(self, key, value):
        self.window.options[key] = value
        self.window.save_config()

    # ------------------------------------------------------------------ one file
    def _file(self, pane, entry):
        path = entry.path
        is_image = (entry.kind == 'image' or externalthumbs.kind_of(path or '') == 'pdf' and externalthumbs.tool('pdftoppm') is not None) and fs.quick_exists(path)
        self._body.append(self._header(entry.name, KIND_LABELS.get(entry.kind, 'File') + ' · ' + foldertools.format_size(entry.size)
                                       + (f' · {entry.subtitle}' if entry.subtitle else ''), entry.kind, path if is_image else None))
        self._body.append(self._actions_row(pane, [entry]))
        card = make_card('About')
        ctype = entry.content_type
        description = Gio.content_type_get_description(ctype) if ctype else ''
        rows = [('Type', (description + (f'  ({ctype})' if ctype else '')) or KIND_LABELS.get(entry.kind, 'File')),
                ('Size', f'{foldertools.format_size(entry.size)}  ({entry.size:,} bytes)'),
                ('Location', os.path.dirname(path) or '/')]
        self._add_details(card, rows, path)
        self._body.append(card)

        extra = make_card('Content')
        extra.set_visible(False)
        self._body.append(extra)

        def probe(stop):
            data = {}
            if entry.kind == 'image':
                try:
                    gi.require_version('GdkPixbuf', '2.0')
                    from gi.repository import GdkPixbuf
                    info = GdkPixbuf.Pixbuf.get_file_info(path)
                    if info and info[0]:
                        data['image'] = f'{info[1]} × {info[2]} px  ({info[0].get_name().upper()})'
                except Exception:
                    pass
            elif entry.kind in ('text', 'file'):
                stats = foldertools.text_stats(path)
                if stats:
                    data['text'] = f'{stats[0]:,} ' + 'lines' + f' · {stats[1]:,} ' + 'words' + f' · {stats[2]}'
                    data['head'] = foldertools.read_head(path, 22)
            if entry.kind in ('audio', 'video') and shutil.which('ffprobe'):
                try:
                    out = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration:stream=codec_name,width,height',
                                          '-of', 'default=nw=1', path], capture_output=True, text=True, timeout=4).stdout
                    fields = dict(line.split('=', 1) for line in out.splitlines() if '=' in line)
                    parts = []
                    if fields.get('width'):
                        parts.append(f'{fields["width"]} × {fields.get("height", "?")}')
                    if fields.get('codec_name'):
                        parts.append(fields['codec_name'])
                    if fields.get('duration'):
                        seconds = int(float(fields['duration']))
                        parts.append(f'{seconds // 3600}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}'.lstrip('0:') or '0:00')
                    data['media'] = ' · '.join(parts)
                except Exception:
                    pass
            return data

        def probe_done(data):
            if not data:
                return
            rows = [(label, data[key]) for key, label in (('image', 'Dimensions'), ('text', 'Text'), ('media', 'Media')) if data.get(key)]
            if rows:
                extra.append(kv_grid(rows))
                extra.set_visible(True)
            if data.get('head'):
                view = Gtk.Label(label=data['head'])
                view.set_xalign(0.0)
                view.set_yalign(0.0)
                view.set_wrap(False)
                view.set_ellipsize(Pango.EllipsizeMode.END)
                view.add_css_class('hive-kv-val')
                scroller = Gtk.ScrolledWindow()
                scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
                scroller.set_child(view)
                scroller.add_css_class('framed')
                extra.append(scroller)
                extra.set_visible(True)

        self._bg(probe, probe_done)

        # --- checksum on demand
        sums = make_card('Checksum')
        result = Gtk.Label(label='')
        result.set_xalign(0.0)
        result.set_wrap(True)
        result.set_wrap_mode(Pango.WrapMode.CHAR)
        result.add_css_class('hive-kv-val')
        buttons = WrapRow(6)
        window = self.window

        def compute(algorithm):
            result.set_text('Computing…')
            if self._hash_stop is not None:
                self._hash_stop[0] = True
            stop = [False]
            self._hash_stop = stop

            def work():
                digest = foldertools.file_hash(path, algorithm, lambda: stop[0])
                GLib.idle_add(lambda: (show(digest), GLib.SOURCE_REMOVE)[1])

            def show(digest):
                if stop[0]:
                    return
                result.set_text(digest or 'Could not read the file')
                if digest:
                    window.copy_text(digest, algorithm.upper())
            workers.submit(work)

        buttons.append(mini_button('SHA-256', lambda: compute('sha256')))
        buttons.append(mini_button('SHA-1', lambda: compute('sha1')))
        buttons.append(mini_button('MD5', lambda: compute('md5')))
        sums.append(buttons)
        sums.append(result)
        self._body.append(sums)
        tags = self._tag_card([entry])
        if tags is not None:
            self._body.append(tags)

    # ------------------------------------------------------------------ several items
    def _multi(self, pane, entries):
        paths = [e.path for e in entries if e.path]
        self._body.append(self._header(f'{len(entries)} ' + 'items selected', pane.location if pane.kind == 'dir' else '', 'folder'))
        row = WrapRow(6)
        row.set_halign(Gtk.Align.START)
        row.append(ActionMenuButton('Copy ▾', self._copy_actions(paths, tree_for=paths), css='hive-mini', group=self._ambs).button)
        row.append(mini_button('Compress…', lambda: pane.compress(entries)))
        row.append(mini_button('Rename…', lambda: pane.batch_rename(entries)))
        row.append(mini_button('Delete' if fs.is_remote(entries[0].path) else 'Trash', lambda: pane.trash_selection(entries), danger=True))
        self._body.append(row)
        card = make_card('Selection')
        big = Gtk.Label(label='Measuring…')
        big.set_xalign(0.0)
        big.add_css_class('hive-big')
        card.append(big)
        bar = KindBar()
        self._ambs.append(bar)
        card.append(bar)
        flow = Gtk.FlowBox()
        flow.set_selection_mode(Gtk.SelectionMode.NONE)
        flow.set_max_children_per_line(4)
        card.append(flow)
        self._body.append(card)
        accent = S.cfg.palette['accent']
        by_kind = {}
        for e in entries:
            slot = by_kind.setdefault(e.kind, [0, 0])
            slot[0] += 1
            slot[1] += e.size
        for kind, (count, _size) in sorted(by_kind.items(), key=lambda kv: -kv[1][0]):
            chip = Gtk.Label()
            chip.set_markup(f'<span foreground="{_rgb_hex(kind_color(kind, accent))}">●</span> {KIND_LABELS.get(kind, kind)} {count}')
            chip.add_css_class('hive-chip')
            flow.append(chip)
        bar.set_parts([(kind_color(k, accent), c) for k, (c, _s) in by_kind.items()])

        def total_work(stop):
            from .ops import walk_size
            total = items = 0
            for path in paths:
                if stop():
                    return None
                size, count = walk_size(path)
                total += size
                items += count
            return total, items

        self._bg(total_work, lambda r: big.set_text(f'{foldertools.format_size(r[0])}  ·  {r[1]:,} ' + 'items in total') if r else None)
        tags = self._tag_card(entries)
        if tags is not None:
            self._body.append(tags)

    # ------------------------------------------------------------------ places / trash
    def _place(self, pane, entry):
        self._body.append(self._header(entry.name, entry.subtitle or entry.path, entry.kind))
        row = WrapRow(6)
        row.set_halign(Gtk.Align.START)
        row.append(mini_button('Open', lambda: pane._on_activate(entry)))
        if entry.special == 'drive' and entry.path and entry.ref is not None:
            row.append(mini_button('Unmount', lambda: pane._unmount(entry, False)))
            row.append(mini_button('Eject', lambda: pane._unmount(entry, True)))
        if entry.special == 'netbookmark':
            row.append(mini_button('Forget', lambda: pane.forget_network(entry), danger=True))
        self._body.append(row)
        if entry.path and fs.quick_isdir(entry.path):
            card = make_card('Space')
            free = fs.free_space(entry.path)
            if free and free[1]:
                used = free[1] - free[0]
                bar = KindBar()
                self._ambs.append(bar)
                bar.set_parts([(S.cfg.palette['accent'], used), ((0.5, 0.5, 0.5), free[0])])
                card.append(bar)
                card.append(note(f'{foldertools.format_size(used)} ' + 'used of' + f' {foldertools.format_size(free[1])}  ·  {foldertools.format_size(free[0])} ' + 'free'))
            self._body.append(card)

    def _trash(self, pane, entries):
        self._body.append(self._header('Trash', 'Items you moved to the Trash', 'trash'))
        row = WrapRow(6)
        row.set_halign(Gtk.Align.START)
        if entries:
            row.append(mini_button('Restore', lambda: pane.restore_selection(entries)))
            row.append(mini_button('Delete forever', lambda: pane.delete_selection(entries), danger=True))
        row.append(mini_button('Empty Trash', pane.empty_trash, danger=True))
        self._body.append(row)
        card = make_card('Selected' if entries else 'Contents')
        for entry in (entries or pane.raw_entries())[:8]:
            line = Gtk.Label(label=entry.name + (f'   ← {entry.subtitle[5:]}' if entry.subtitle.startswith('from ') else ''))
            line.set_xalign(0.0)
            line.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
            line.add_css_class('hive-tree-name')
            card.append(line)
        card.append(note(f'{len(pane.raw_entries())} ' + 'items in the Trash'))
        self._body.append(card)


def fs_free(path):
    try:
        stats = os.statvfs(path)
        return stats.f_bavail * stats.f_frsize, stats.f_blocks * stats.f_frsize
    except OSError:
        return None


def pane_entry(path):
    """The entry for the folder on show. A cloud folder is not stat()ed: that waits for the network."""
    if fs.is_remote(path):
        return fs.FileEntry(os.path.basename(path.rstrip('/')) or '/', path, True)
    return fs.entry_from_path(path)
