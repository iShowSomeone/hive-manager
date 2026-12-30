# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Right-click menus, the toolbar menus, the inline rename popover and the Properties window (single item or a selection:
# totals, recursive folder size, permissions editor). Styled by style.css; plain GTK4 popovers, so they work on Wayland and
# X11 alike.

import contextlib
import os
from collections import Counter

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Gdk', '4.0')
gi.require_version('Pango', '1.0')
from gi.repository import Gdk, GLib, Gtk, Pango  # noqa: E402

from .foldertools import format_size  # noqa: E402
from .widgets import ClickBox, compact_titlebar, tick_button  # noqa: E402
from . import accessibility, fallbackicons, workers  # noqa: E402
from . import fs  # noqa: E402
from .filetypes import KIND_LABELS  # noqa: E402
from .ops import walk_size  # noqa: E402


def _rect(x, y, w=1, h=1):
    rect = Gdk.Rectangle()
    rect.x = int(x)
    rect.y = int(y)
    rect.width = max(1, int(w))
    rect.height = max(1, int(h))
    return rect


def _clear(box):
    child = box.get_first_child()
    while child is not None:
        following = child.get_next_sibling()
        box.remove(child)
        child = following


ACTION_ICONS = {
    'Open': 'document-open-symbolic', 'Open in New Tab': 'tab-new-symbolic', 'Open in New Window': 'window-new-symbolic',
    'Open With…': 'application-x-executable-symbolic', 'Cut': 'edit-cut-symbolic', 'Copy': 'edit-copy-symbolic',
    'Paste': 'edit-paste-symbolic', 'Paste Into Folder': 'edit-paste-symbolic', 'Rename…': 'document-edit-symbolic',
    'Batch Rename…': 'document-edit-symbolic', 'Move to Trash': 'user-trash-symbolic', 'Delete Permanently': 'edit-delete-symbolic',
    'Properties': 'document-properties-symbolic', 'New Folder': 'folder-new-symbolic', 'New File': 'document-new-symbolic',
    'Select All': 'edit-select-all-symbolic', 'Select by Pattern…': 'edit-find-symbolic', 'Compress…': 'package-x-generic-symbolic',
    'Extract Here': 'package-x-generic-symbolic', 'Copy Path': 'edit-copy-symbolic', 'Add Bookmark': 'non-starred-symbolic',
    'Remove Bookmark': 'starred-symbolic', 'Open Terminal Here': 'utilities-terminal-symbolic', 'Copy to…': 'edit-copy-symbolic',
    'Move to…': 'go-next-symbolic', 'Duplicate': 'edit-copy-symbolic', 'Restore': 'edit-undo-symbolic',
    'Empty Trash': 'user-trash-symbolic', 'Unmount': 'media-eject-symbolic', 'Eject': 'media-eject-symbolic',
    'Create Link': 'insert-link-symbolic', 'Show in Folder': 'folder-open-symbolic', 'Connect to Server…': 'network-server-symbolic',
    'Copy to Other Pane': 'edit-copy-symbolic', 'Move to Other Pane': 'go-next-symbolic', 'Preferences…': 'preferences-system-symbolic', 'Plugins…': 'application-x-addon-symbolic',
    'New Tab': 'tab-new-symbolic', 'New Window': 'window-new-symbolic', 'Undo': 'edit-undo-symbolic', 'Redo': 'edit-redo-symbolic',
    'Search Subfolders': 'system-search-symbolic', 'Recent': 'document-open-recent-symbolic', 'Trash': 'user-trash-symbolic',
    'Places': 'user-home-symbolic', 'Keyboard Shortcuts': 'input-keyboard-symbolic', 'Forget This Server': 'edit-delete-symbolic',
    'Open as Administrator': 'security-high-symbolic', 'Open This Folder as Administrator': 'security-high-symbolic',
    'Copy Name': 'edit-copy-symbolic', 'Make Executable': 'system-run-symbolic', 'Remove Execute Permission': 'action-unavailable-symbolic',
    'Bookmark This Folder': 'starred-symbolic', 'Custom Actions…': 'applications-engineering-symbolic', 'Delete forever': 'edit-delete-symbolic',
    'Extract': 'package-x-generic-symbolic', 'Frame-Time Meter': 'utilities-system-monitor-symbolic', 'Hide Hidden Files': 'view-conceal-symbolic',
    'Show Hidden Files': 'view-reveal-symbolic', 'Hide Places Sidebar': 'sidebar-show-symbolic', 'Show Places Sidebar': 'sidebar-show-symbolic',
    'Remove Network Bookmark': 'edit-delete-symbolic', 'Open README': 'text-x-generic-symbolic', 'All properties…': 'document-properties-symbolic',
    'List view': 'view-list-symbolic', 'Grid view': 'view-grid-symbolic', 'Columns view': 'view-columns-symbolic', 'Honeycomb view': 'view-honeycomb-symbolic', 'Collapse': 'pan-up-symbolic', 'Expand': 'pan-down-symbolic',
    'Refresh': 'view-refresh-symbolic', 'Back': 'go-previous-symbolic', 'Forward': 'go-next-symbolic', 'Up': 'go-up-symbolic',
    'Close Tab': 'window-close-symbolic', 'Split View': 'view-dual-symbolic', 'Close Split View': 'view-dual-symbolic',
    'About Hive Manager': 'help-about-symbolic', 'Invert Selection': 'edit-select-all-symbolic', 'Clear Selection': 'edit-clear-symbolic',
    'Sort Descending': 'view-sort-descending-symbolic', 'Preview': 'document-print-preview-symbolic', 'Quick Look': 'document-print-preview-symbolic',
    'Edit Bookmarks…': 'bookmark-new-symbolic',
    'Show Inspector': 'dialog-information-symbolic', 'Hide Inspector': 'dialog-information-symbolic',
}
ACTION_ACCELS = {
    'Cut': 'Ctrl+X', 'Copy': 'Ctrl+C', 'Paste': 'Ctrl+V', 'Open Path from Clipboard': 'Ctrl+Shift+V', 'Paste Into Folder': 'Ctrl+V', 'Rename…': 'F2', 'Move to Trash': 'Delete',
    'Delete Permanently': 'Shift+Delete', 'Select All': 'Ctrl+A', 'Select by Pattern…': 'Ctrl+S', 'New Folder': 'Ctrl+Shift+N',
    'Open Terminal Here': 'F4', 'Copy Path': 'Ctrl+Shift+C', 'Open With…': 'Ctrl+O', 'New Window': 'Ctrl+N', 'New Tab': 'Ctrl+T',
    'Add Bookmark': 'Ctrl+D', 'Preferences…': 'Ctrl+,', 'Keyboard Shortcuts': 'F1', 'Copy to Other Pane': 'F7', 'Move to Other Pane': 'F8',
}


def accel_for_action(label):
    return ACTION_ACCELS.get(label)


def _menu_scroller(box):
    """Menus scroll instead of running off the screen."""
    scroller = Gtk.ScrolledWindow()
    scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    scroller.set_propagate_natural_height(True)
    scroller.set_propagate_natural_width(True)
    scroller.set_child(box)
    return scroller


def _fit_height(scroller, widget):
    try:
        root = widget.get_root()
        height = int(root.get_height()) if root is not None else 0
    except Exception:
        height = 0
    scroller.set_max_content_height(max(200, (height or 700) - 60))


def icon_for_action(label):
    """Symbolic icon for a menu label (looked up in the English table), or None."""
    base = label.split(':', 1)[0] if label.startswith('Undo:') else label
    return ACTION_ICONS.get(base)


def fill_actions(box, popover, actions, title=None, subtitle=None, extra=None):
    """
    Fill `box` with a menu card. actions: [(label, callback, style)] where style is '' / 'danger' / 'sep' (divider) /
    'disabled'. Clicking an item closes `popover` first, then runs the callback on the next main-loop iteration.
    Returns the first enabled button.
    """
    _clear(box)
    from . import runtime
    if not runtime.get('menu_title', True):
        title = subtitle = None
    if title:
        head = Gtk.Label(label=title)
        head.set_xalign(0.0)
        head.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        head.set_max_width_chars(28)
        head.set_width_chars(22)
        head.add_css_class('hive-menu-title')
        box.append(head)
    if subtitle:
        sub = Gtk.Label(label=subtitle)
        sub.set_xalign(0.0)
        sub.set_ellipsize(Pango.EllipsizeMode.END)
        sub.set_max_width_chars(30)
        sub.add_css_class('hive-menu-sub')
        box.append(sub)
    first = None
    icons_wanted = runtime.get('menu_icons', True) and any(style not in ('widget', 'sep') and callback is not None and icon_for_action(label) for label, callback, style in actions
                       if isinstance(label, str))
    for label, callback, style in actions:
        if style == 'widget':        # label is a builder: builder(popover) -> Gtk.Widget (e.g. the tag colour row)
            box.append(label(popover))
            continue
        if style == 'sep':
            divider = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
            divider.add_css_class('hive-menu-sep')
            box.append(divider)
            continue
        button = ClickBox()
        button.add_css_class('hive-menu-item')
        text = Gtk.Label(label=label)
        text.set_xalign(0.0)
        text.set_hexpand(True)
        icon_name = icon_for_action(label) if icons_wanted else None
        accel = accel_for_action(label) if callback is not None and runtime.get('menu_accels', True) else None
        if icons_wanted:
            icon = fallbackicons.icon(icon_name, 16) if icon_name else Gtk.Image()       # a drawing when the theme has no such icon
            icon.set_pixel_size(16)
            icon.add_css_class('hive-menu-icon')
            button.append(icon)
        button.append(text)
        accessibility.describe(button, label, accel)
        if accel:
            hint = Gtk.Label(label=accel)
            hint.add_css_class('hive-menu-accel')
            button.append(hint)
        if style == 'danger':
            button.add_css_class('danger')
        if style == 'disabled' or callback is None:
            button.set_sensitive(False)
        else:
            button.on_click = _handler(popover, callback)
            if first is None:
                first = button
        box.append(button)
    if extra:                                       # compact style: the rest of the entries sit behind a 'More…' row
        from . import menuconfig
        divider = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
        divider.add_css_class('hive-menu-sep')
        box.append(divider)
        more = ClickBox()
        more.add_css_class('hive-menu-item')
        label = Gtk.Label(label='More…')
        label.set_xalign(0.0)
        label.set_hexpand(True)
        more.append(label)
        more.append(fallbackicons.icon('go-next-symbolic', 16))
        everything = menuconfig.merged(actions, extra)
        more.on_click = lambda _b: fill_actions(box, popover, everything, title, subtitle)      # stays open, grows
        box.append(more)
    return first


def _handler(popover, callback):
    def run(_button):
        popover.popdown()
        GLib.idle_add(lambda: (callback(), GLib.SOURCE_REMOVE)[1])
    return run


class ContextMenu:
    def __init__(self, parent):
        self.pop = Gtk.Popover()
        self.pop.set_parent(parent)
        self.pop.set_has_arrow(False)
        self.pop.set_halign(Gtk.Align.START)
        self.pop.add_css_class('hive-menu')
        self.pop.connect('closed', lambda p: p.remove_css_class('hive-pop-in'))
        self._box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self._scroll = _menu_scroller(self._box)
        self.pop.set_child(self._scroll)

    def is_open(self):
        return self.pop.get_visible()

    def close(self):
        self.pop.popdown()

    def destroy(self):
        self.pop.unparent()

    def show(self, title, subtitle, x, y, actions, focus_first=False, extra=None):
        first = fill_actions(self._box, self.pop, actions, title, subtitle, extra)
        _fit_height(self._scroll, self.pop.get_parent())
        self.pop.set_pointing_to(_rect(x, y))
        self.pop.add_css_class('hive-pop-in')           # CSS keyframes (style.css); removed again when the menu closes
        self.pop.popup()
        if focus_first and first is not None:
            first.grab_focus()


_collectors = []      # see collecting()


@contextlib.contextmanager
def collecting(group):
    """Every ActionMenuButton created inside this block is added to `group`, so that its owner can dispose() it later."""
    _collectors.append(group)
    try:
        yield group
    finally:
        _collectors.pop()


class ActionMenuButton:
    """A toolbar Gtk.MenuButton whose card is rebuilt from `build()` (a list of actions) every time it opens."""

    def __init__(self, label, build, tooltip='', css='hive-tool', icon=None, group=None):
        self.button = Gtk.MenuButton()
        self.button.set_has_frame(False)
        if icon:
            fallbackicons.set_button_icon(self.button, icon)
        else:
            self.button.set_label(label)
        self.button.set_focusable(False)
        self.button.set_always_show_arrow(False)
        self.button.add_css_class(css)
        if tooltip:
            self.button.set_tooltip_text(tooltip)
        self.pop = Gtk.Popover()
        self.pop.add_css_class('hive-menu')
        self._box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self._scroll = _menu_scroller(self._box)
        self.pop.set_child(self._scroll)
        self.button.set_popover(self.pop)
        self._build = build
        self._closed_id = self.pop.connect('closed', lambda p: p.remove_css_class('hive-pop-in'))
        self._show_id = self.pop.connect('show', lambda _p: (self.pop.add_css_class('hive-pop-in'), fill_actions(self._box, self.pop, self._build()),
                                                             _fit_height(self._scroll, self.button)))
        # This object, its popover and its button reference each other through C callbacks, and `build` is often a closure over a whole
        # inspector card: Python's collector cannot free such a loop. Whoever rebuilds the widgets calls dispose() (a weak
        # reference instead made menus silently stop working, because nothing else holds this plain Python object).
        if group is None and _collectors:
            group = _collectors[-1]
        if group is not None:
            group.append(self)

    def dispose(self):
        """Break the callback loop (see __init__): disconnect the popover handlers and drop the builder. The menu is dead afterwards."""
        for name in ('_show_id', '_closed_id'):
            handler = getattr(self, name, 0)
            if handler:
                try:
                    self.pop.disconnect(handler)
                except Exception:
                    pass
                setattr(self, name, 0)
        self._build = lambda: []


class RenamePopover:

    def __init__(self, parent):
        self.pop = Gtk.Popover()
        self.pop.set_parent(parent)
        self.pop.add_css_class('hive-menu')
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        title = Gtk.Label(label='Rename')
        title.set_xalign(0.0)
        title.add_css_class('hive-menu-title')
        box.append(title)
        self._entry = Gtk.Entry()
        self._entry.set_width_chars(30)
        self._entry.add_css_class('hive-rename-entry')
        self._entry.connect('activate', self._on_activate)
        self._entry.connect('changed', lambda _e: self._error.set_text(''))
        self._entry.set_hexpand(True)
        line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        line.append(self._entry)
        line.append(tick_button(lambda: self._on_activate(self._entry), 'Rename (Enter)'))
        box.append(line)
        self._error = Gtk.Label(label='')
        self._error.set_xalign(0.0)
        self._error.set_wrap(True)
        self._error.add_css_class('hive-menu-error')
        box.append(self._error)
        self.pop.set_child(box)
        self._commit = None

    def is_open(self):
        return self.pop.get_visible()

    def destroy(self):
        self.pop.unparent()

    def show(self, entry, x, y, radius, commit):
        """commit(new_name, set_error) is called on Enter; call self.close() on success."""
        self._commit = commit
        self._error.set_text('')
        self._entry.set_text(entry.name)
        self.pop.set_pointing_to(_rect(x - radius, y - radius, radius * 2, radius * 2))
        self.pop.set_position(Gtk.PositionType.BOTTOM)
        self.pop.popup()
        self._entry.grab_focus()
        from . import runtime
        stem = os.path.splitext(entry.name)[0] if not entry.is_dir and runtime.get('rename_select', 'name') == 'name' else entry.name
        self._entry.select_region(0, len(stem))

    def close(self):
        self.pop.popdown()

    def _on_activate(self, entry):
        if self._commit:
            self._commit(entry.get_text(), self._error.set_text)


class PropertiesWindow(Gtk.Window):
    """Properties of one item (details, recursive size, permissions editor) or of a selection (totals)."""

    def __init__(self, parent, entries):
        title = entries[0].name if len(entries) == 1 else f'{len(entries)} items'
        super().__init__(title=f'{title} \u2014 Properties')
        self.set_transient_for(parent)
        self.set_modal(True)
        self.set_default_size(500, 640)
        self.add_css_class('hive-props')
        compact_titlebar(self)
        self._entries = entries
        self._row = 0
        self._size_label = None
        self._count_label = None
        self._perm_checks = {}
        self._perm_error = None

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        outer.add_css_class('hive-props-body')
        header = Gtk.Label(label=title)
        header.set_xalign(0.0)
        header.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        header.add_css_class('hive-props-title')
        outer.append(header)
        self._grid = Gtk.Grid(column_spacing=18, row_spacing=7)
        outer.append(self._grid)
        self._extra = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        outer.append(self._extra)
        close = Gtk.Button(label='Close')
        close.set_halign(Gtk.Align.END)
        close.add_css_class('hive-props-close')
        close.connect('clicked', lambda _b: self.close())
        outer.append(close)
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_propagate_natural_height(True)
        scroller.set_min_content_height(320)
        scroller.set_max_content_height(760)
        scroller.set_child(outer)
        self.set_child(scroller)
        keys = Gtk.EventControllerKey.new()
        keys.connect('key-pressed', self._on_key)
        self.add_controller(keys)

        if len(entries) == 1:
            fs.describe(entries[0].path, self._on_info, self._on_count)
        else:
            self._summarise(entries)

    def _on_key(self, controller, keyval, keycode, state):
        if keyval == Gdk.KEY_Escape:
            self.close()
            return True
        return False

    def _add_row(self, label, value):
        name = Gtk.Label(label=label)
        name.set_xalign(1.0)
        name.set_yalign(0.0)
        name.add_css_class('hive-props-key')
        text = Gtk.Label(label=value)
        text.set_xalign(0.0)
        text.set_wrap(True)
        text.set_max_width_chars(48)
        text.add_css_class('hive-props-value')
        self._grid.attach(name, 0, self._row, 1, 1)
        self._grid.attach(text, 1, self._row, 1, 1)
        self._row += 1
        return text

    # ---- single item
    def _on_info(self, details, error):
        if details is None:
            self._add_row('Error', error or 'Could not read this item')
            return
        entry = self._entries[0]
        for label, value in details.items():
            widget = self._add_row(label, value)
            if label == 'Contains':
                self._count_label = widget
                self._size_label = self._add_row('Total size', 'Calculating…')
                self._measure(entry.path)
        if entry.special not in ('trashed', 'place', 'bookmark', 'drive') and entry.path and not fs.is_remote(entry.path) and os.path.exists(entry.path):
            self._build_permissions(entry.path)

    def _on_count(self, count):
        if self._count_label is not None:
            self._count_label.set_text('Unknown' if count is None else ('1 item' if count == 1 else f'{count:,} items'))

    def _measure(self, path, label=None):
        target = label or self._size_label

        def work():
            size, count = walk_size(path)
            GLib.idle_add(lambda: (target.set_text(f'{format_size(size)}  ({size:,} bytes, {count:,} items inside)'), GLib.SOURCE_REMOVE)[1])
        workers.submit(work)

    def _build_permissions(self, path):
        try:
            info = os.stat(path)
        except OSError:
            return
        title = Gtk.Label(label='Permissions')
        title.set_xalign(0.0)
        title.add_css_class('hive-props-key')
        self._extra.append(title)
        grid = Gtk.Grid(column_spacing=14, row_spacing=4)
        editable = os.geteuid() == info.st_uid
        for col, name in enumerate(('Read', 'Write', 'Execute'), start=1):
            head = Gtk.Label(label=name)
            head.add_css_class('hive-props-key')
            grid.attach(head, col, 0, 1, 1)
        shifts = (('Owner', 6), ('Group', 3), ('Others', 0))
        for row, (who, shift) in enumerate(shifts, start=1):
            label = Gtk.Label(label=who)
            label.set_xalign(0.0)
            label.add_css_class('hive-props-value')
            grid.attach(label, 0, row, 1, 1)
            for col, bit in enumerate((4, 2, 1), start=1):
                check = Gtk.CheckButton()
                check.set_active(bool(info.st_mode & (bit << shift)))
                check.set_sensitive(editable)
                self._perm_checks[(shift, bit)] = check
                grid.attach(check, col, row, 1, 1)
        self._extra.append(grid)
        if editable:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            apply = Gtk.Button(label='Apply permissions')
            apply.add_css_class('hive-dialog-button')
            apply.connect('clicked', lambda _b: self._apply_permissions(path))
            row.append(apply)
            self._perm_error = Gtk.Label(label='')
            self._perm_error.add_css_class('hive-menu-error')
            row.append(self._perm_error)
            self._extra.append(row)

    def _apply_permissions(self, path):
        mode = 0
        for (shift, bit), check in self._perm_checks.items():
            if check.get_active():
                mode |= bit << shift
        try:
            current = os.stat(path).st_mode
            os.chmod(path, (current & ~0o777) | mode)
            self._perm_error.set_text('Saved')
        except OSError as exc:
            self._perm_error.set_text(exc.strerror or str(exc))

    # ---- several items
    def _summarise(self, entries):
        kinds = Counter(e.kind for e in entries)
        self._add_row('Items', f'{len(entries)}  ({", ".join(f"{n} {KIND_LABELS.get(k, k).lower()}" for k, n in kinds.most_common())})')
        size_label = self._add_row('Total size', 'Calculating…')
        paths = [e.path for e in entries if e.path and fs.quick_exists(e.path)]

        def work():
            total = items = 0
            for path in paths:
                size, count = walk_size(path)
                total += size
                items += count
            GLib.idle_add(lambda: (size_label.set_text(f'{format_size(total)}  ({total:,} bytes, {items:,} items including contents)'),
                                   GLib.SOURCE_REMOVE)[1])
        workers.submit(work)
        folders = {os.path.dirname(p) for p in paths}
        if len(folders) == 1:
            self._add_row('Location', folders.pop())
