# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The places sidebar every file manager has: Home and the standard folders, bookmarks, the Trash, drives and network
# locations. Clicking opens the place in the active pane; dropping files on a place copies / moves them there.

import os


import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Gdk', '4.0')
gi.require_version('Pango', '1.0')
from gi.repository import Gdk, GLib, GObject, Gtk, Pango  # noqa: E402

from . import fs, places, workers  # noqa: E402
from .cloud import mountinfo  # noqa: E402
from .foldertools import format_size  # noqa: E402
from .log import log_warn  # noqa: E402
from .perflog import perf  # noqa: E402
from .menu import ContextMenu  # noqa: E402
from .places import TRASH_LOCATION  # noqa: E402
from .widgets import ClickBox  # noqa: E402
from . import accessibility, fallbackicons  # noqa: E402

WIDTH = 210
ICONS = {
    'Home': 'user-home-symbolic', 'Desktop': 'user-desktop-symbolic', 'Documents': 'folder-documents-symbolic',
    'Downloads': 'folder-download-symbolic', 'Music': 'folder-music-symbolic', 'Pictures': 'folder-pictures-symbolic',
    'Videos': 'folder-videos-symbolic', 'Trash': 'user-trash-symbolic', 'File System': 'drive-harddisk-symbolic',
    'Recent': 'document-open-recent-symbolic',
}
KIND_ICONS = {'bookmark': 'folder-symbolic', 'drive': 'drive-harddisk-symbolic', 'network': 'network-server-symbolic',
              'home': 'user-home-symbolic', 'place': 'folder-symbolic', 'trash': 'user-trash-symbolic'}


def icon_for(entry):
    if entry.special == 'connect':
        return 'network-workgroup-symbolic'
    if entry.special == 'admin':
        return 'security-high-symbolic'
    if entry.special == 'cloud':
        return 'weather-overcast-symbolic'
    return ICONS.get(entry.name) if entry.special == 'place' and entry.name in ICONS else KIND_ICONS.get(entry.kind, 'folder-symbolic')


def group_places(entries):
    """Split Places entries into the sidebar sections: [(title, [entry])]. Empty sections are left out."""
    mine, devices, network, cloud = [], [], [], []
    trash = []
    for entry in entries:
        if entry.path == TRASH_LOCATION:
            trash.append(entry)
        elif entry.special in ('place', 'bookmark') and entry.path != '/':
            mine.append(entry)
        elif entry.special in ('drive', 'admin') or entry.path == '/':
            devices.append(entry)
        elif entry.special in ('netbookmark', 'connect'):
            network.append(entry)
        elif entry.special == 'cloud':
            cloud.append(entry)
        else:
            mine.append(entry)
    sections = [('Places', mine + trash), ('Devices', devices), ('Network', network), ('Cloud', cloud)]
    return [(title, items) for title, items in sections if items]


class PlacesBar(Gtk.ScrolledWindow):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.set_size_request(WIDTH, -1)
        self.set_hexpand(False)
        self.set_vexpand(True)
        self.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.add_css_class('hive-places')
        self._box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._box.add_css_class('hive-places-body')
        self.set_child(self._box)
        self._rows = []           # (button, entry)
        self._usage_jobs = []     # (button, outer box, entry) waiting for their free-space bar (computed off the main thread)
        self._location = None
        self._menu = ContextMenu(self)
        # Empty space of the sidebar: a dropped FOLDER becomes a bookmark. The target sits on the scrolled window itself: it must not
        # sit on the row box, which is only as tall as the rows, so the empty area below them never received a drop.
        try:
            blank = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY | Gdk.DragAction.MOVE | Gdk.DragAction.LINK)
        except TypeError:
            blank = Gtk.DropTarget.new(Gdk.FileList.__gtype__, Gdk.DragAction.COPY | Gdk.DragAction.MOVE | Gdk.DragAction.LINK)
        blank.connect('enter', lambda t, x, y: self._blank_motion(t, True))
        blank.connect('motion', lambda t, x, y: self._blank_motion(t, True))
        blank.connect('leave', lambda t: self.remove_css_class('drop-bookmark'))
        blank.connect('drop', self._on_bookmark_drop)
        self.add_controller(blank)
        self.refresh(quick=True)          # first paint without the drives: the volume monitor's first call costs 50-150 ms
        GLib.idle_add(self._refresh_full, priority=GLib.PRIORITY_LOW)

    def _refresh_full(self):
        from . import diskmount
        # the first partition scan happens off the main thread; the sidebar is drawn when it is in
        if diskmount._CACHE['parts'] is None and diskmount.rescan_async(self.refresh):
            return GLib.SOURCE_REMOVE
        self.refresh()
        return GLib.SOURCE_REMOVE

    # ------------------------------------------------------------------ building
    def refresh(self, quick=False):
        with perf.span('places_refresh', quick=quick):
            self._refresh(quick)
        if not quick:
            from . import diskmount
            if diskmount._CACHE['parts'] is not None:
                diskmount.rescan_async(self._redraw)         # a drive came or went since the last scan? then draw once more

    def _redraw(self):
        with perf.span('places_refresh', quick=False):
            self._refresh(False)

    def _refresh(self, quick):
        child = self._box.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            if not isinstance(child, Gtk.Popover):
                self._box.remove(child)
            child = following
        self._rows = []
        self._usage_jobs = []
        try:
            entries = places.list_places(include_drives=not quick)
        except Exception as exc:
            log_warn(f'places sidebar: {exc!r}')
            entries = []
        for title, items in group_places(entries):
            head = Gtk.Label(label=title.upper())
            head.set_xalign(0.0)
            head.add_css_class('hive-places-head')
            self._box.append(head)
            for entry in items:
                self._box.append(self._make_row(entry))
        self.set_location(self._location)
        self._start_usage_jobs()

    def _start_usage_jobs(self):
        """statvfs on a sleeping USB drive can block for seconds: ask for the free space on a worker thread."""
        jobs = list(self._usage_jobs)
        if not jobs:
            return

        def work():
            results = []
            for button, outer, entry in jobs:
                try:
                    results.append((button, outer, entry, fs.free_space(entry.path)))
                except Exception:
                    results.append((button, outer, entry, None))
            GLib.idle_add(apply_all, results)

        def apply_all(results):
            for button, outer, entry, usage in results:
                if usage and usage[1] and button.get_parent() is not None:
                    used = usage[1] - usage[0]
                    bar = Gtk.LevelBar()
                    bar.set_min_value(0.0)
                    bar.set_max_value(1.0)
                    bar.set_value(max(0.0, min(1.0, used / usage[1])))
                    bar.add_css_class('hive-usage')
                    if used / usage[1] > 0.9:
                        bar.add_css_class('nearly-full')
                    outer.append(bar)
                    button.set_tooltip_text(f'{entry.name}: {format_size(usage[0])} ' + 'free of' + f' {format_size(usage[1])}')
            return GLib.SOURCE_REMOVE
        workers.submit(work)

    def _make_row(self, entry):
        button = ClickBox(Gtk.Orientation.VERTICAL)
        button.add_css_class('hive-place')
        if entry.special == 'cloud' and not entry.subtitle.startswith('Connected'):
            button.add_css_class('offline')
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        outer.set_hexpand(True)
        line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        line.append(fallbackicons.icon(icon_for(entry), 16))
        label = Gtk.Label(label=entry.name)
        label.set_xalign(0.0)
        label.set_hexpand(True)
        label.set_ellipsize(Pango.EllipsizeMode.END)
        line.append(label)
        outer.append(line)
        tooltip = entry.subtitle
        if (entry.special == 'drive' or entry.path == '/') and entry.path:
            self._usage_jobs.append((button, outer, entry))
        button.append(outer)
        accessibility.describe(button, entry.name, tooltip or None)
        if tooltip:
            button.set_tooltip_text(tooltip)
        if entry.special == 'drive' and entry.path and entry.ref is not None:
            line.append(self._eject_button(entry))
        button.on_click = lambda _b, e=entry: self.window.active.activate_entry(e)
        middle = Gtk.GestureClick.new()
        middle.set_button(2)
        middle.connect('released', lambda *_a, e=entry: self.window.active.open_in_new_tab(e))
        button.add_controller(middle)
        right = Gtk.GestureClick.new()
        right.set_button(3)
        right.connect('pressed', lambda g, n, x, y, b=button, e=entry: self._on_right(b, e, x, y))
        button.add_controller(right)
        if entry.path == TRASH_LOCATION:
            try:
                bin_target = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.MOVE | Gdk.DragAction.COPY)
            except TypeError:
                bin_target = Gtk.DropTarget.new(Gdk.FileList.__gtype__, Gdk.DragAction.MOVE | Gdk.DragAction.COPY)
            bin_target.connect('enter', lambda t, x, y, b=button: (b.add_css_class('drop'), Gdk.DragAction.MOVE)[1])
            bin_target.connect('leave', lambda t, b=button: b.remove_css_class('drop'))
            bin_target.connect('drop', lambda t, value, x, y, b=button: self._on_trash_drop(value, b))
            button.add_controller(bin_target)
        if entry.path and entry.path != TRASH_LOCATION:
            try:
                target = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY | Gdk.DragAction.MOVE)
            except TypeError:
                target = Gtk.DropTarget.new(Gdk.FileList.__gtype__, Gdk.DragAction.COPY | Gdk.DragAction.MOVE)
            target.connect('enter', lambda t, x, y, b=button: (b.add_css_class('drop'), Gdk.DragAction.MOVE)[1])
            target.connect('leave', lambda t, b=button: b.remove_css_class('drop'))
            target.connect('drop', lambda t, value, x, y, b=button, e=entry: self._on_drop(t, value, b, e))
            button.add_controller(target)
        if entry.special == 'bookmark' and entry.path:
            self._make_reorderable(button, entry)
        self._rows.append((button, entry))
        return button

    BOOKMARK_DRAG = 'hive-bookmark:'

    def _make_reorderable(self, button, entry):
        """Drag a bookmark onto another one to reorder them (the file is the GTK bookmarks file shared with Nautilus)."""
        source = Gtk.DragSource.new()
        source.set_actions(Gdk.DragAction.MOVE)
        source.connect('prepare', lambda s, x, y, p=entry.path: Gdk.ContentProvider.new_for_value(self.BOOKMARK_DRAG + p))
        button.add_controller(source)
        target = Gtk.DropTarget.new(GObject.TYPE_STRING, Gdk.DragAction.MOVE)
        target.connect('enter', lambda t, x, y, b=button: (b.add_css_class('drop'), Gdk.DragAction.MOVE)[1])
        target.connect('leave', lambda t, b=button: b.remove_css_class('drop'))
        target.connect('drop', lambda t, value, x, y, b=button, e=entry: self._on_reorder_drop(value, b, e))
        button.add_controller(target)

    def _on_reorder_drop(self, value, button, entry):
        button.remove_css_class('drop')
        if not (isinstance(value, str) and value.startswith(self.BOOKMARK_DRAG)):
            return False
        moved = places.reorder_bookmark(value[len(self.BOOKMARK_DRAG):], entry.path)
        if moved:
            self.window.refresh_places()
            self.refresh()
        return moved

    def _eject_button(self, entry):
        eject = ClickBox()
        eject.append(fallbackicons.icon('media-eject-symbolic', 16))
        eject.add_css_class('hive-place-eject')
        eject.set_tooltip_text('Unmount / eject')
        eject.set_focusable(False)
        eject.on_click = lambda _b, e=entry: self.window.active._unmount(e, True)
        return eject

    # ------------------------------------------------------------------ behaviour
    def set_location(self, location):
        """Highlight the place that is open in the active pane."""
        self._location = location
        current = os.path.normpath(location) if location and '://' not in location else location
        best = None
        for button, entry in self._rows:
            button.remove_css_class('active')
            path = entry.path
            if not path or not current:
                continue
            same = path == current or (('://' not in path) and os.path.normpath(path) == current)
            if same:
                best = button
        if best is not None:
            best.add_css_class('active')

    def _on_drop(self, target, value, button, entry):
        button.remove_css_class('drop')
        try:
            paths = [f.get_path() for f in value.get_files() if f.get_path()]
        except Exception as exc:
            log_warn(f'places drop: {exc!r}')
            return False
        if not paths:
            return False
        drop = target.get_current_drop()
        drag = drop.get_drag() if drop is not None else None
        copy = bool(drag.get_selected_action() & Gdk.DragAction.COPY) if drag is not None else True
        self.window.active.drop_paths(paths, entry.path, copy)
        return True

    def _blank_motion(self, target, entering):
        """Empty space is the bookmark target: accept it (COPY = a link-like add) so the pointer shows a drop is possible."""
        self.add_css_class('drop-bookmark')
        return Gdk.DragAction.COPY

    def _on_trash_drop(self, value, button):
        button.remove_css_class('drop')
        try:
            paths = [f.get_path() for f in value.get_files() if f.get_path()]
        except Exception as exc:
            log_warn(f'trash drop: {exc!r}')
            return False
        if not paths:
            return False
        if any(fs.is_remote(p) for p in paths):               # asks first and says where it goes
            self.window.active.trash_paths(paths)
            return True
        self.window.ops.trash(paths)
        self.window.flash('Moved to the Trash' + f': {os.path.basename(paths[0].rstrip("/"))}' + (f' (+{len(paths) - 1})' if len(paths) > 1 else ''))
        return True

    def _on_bookmark_drop(self, target, value, x, y):
        """Folders dropped on empty space of the sidebar become bookmarks (like Nautilus)."""
        self.remove_css_class('drop-bookmark')
        try:
            paths = [f.get_path() for f in value.get_files() if f.get_path()]
        except Exception as exc:
            log_warn(f'bookmark drop: {exc!r}')
            return False
        added = [p for p in paths if os.path.isdir(p) and places.add_bookmark(p)]
        if paths and not added and not any(os.path.isdir(p) for p in paths):
            self.window.flash('Only folders can be bookmarked. Drop files on a folder in the list to move them there.')
        elif paths and not added:
            self.window.flash('Already bookmarked')
        if added:
            self.window.refresh_places()
            self.refresh()
            self.window.flash('Bookmarked' + f' {os.path.basename(added[0].rstrip("/"))}' + (f' (+{len(added) - 1})' if len(added) > 1 else ''))
        return bool(added)

    def _on_right(self, button, entry, x, y):
        actions = []
        if entry.is_dir and entry.path:
            actions.append(('Open in New Tab', lambda: self.window.active.open_in_new_tab(entry), ''))
        if entry.special == 'drive' and entry.path and entry.ref is not None:
            actions.append(('Unmount', lambda: self.window.active._unmount(entry, False), ''))
            actions.append(('Eject', lambda: self.window.active._unmount(entry, True), ''))
        if entry.special == 'cloud':
            from .cloud import ui as cloud_ui
            actions = [a for a in actions if a[0] != 'Open in New Tab'] if entry.path and not any(mp == entry.path for mp, _type, _source in mountinfo.read()) else actions
            actions += cloud_ui.place_actions(self.window, entry)
        if entry.special == 'bookmark':
            actions.append(('Remove Bookmark', lambda: self._remove_bookmark(entry), 'danger'))
        if entry.special == 'netbookmark':
            actions.append(('Remove Network Bookmark', lambda: (self.window.active.forget_network(entry), self.refresh()), 'danger'))
        actions.append(('Edit Bookmarks…', self.window.edit_bookmarks, ''))
        bx, by = 0.0, 0.0
        try:
            from .listview import _origin
            bx, by = _origin(button, self, x, y)
        except Exception:
            pass
        self._menu.show(entry.name, '', bx, by, actions)

    def _remove_bookmark(self, entry):
        places.remove_bookmark(entry.path)
        self.window.refresh_places()
        self.refresh()
