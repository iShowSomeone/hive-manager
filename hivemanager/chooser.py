# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The honeycomb as a file chooser: the logic (ChooserSession) and the bar with the buttons (ChooserBar) that a HiveWindow shows when
# it was opened for another application's "Open" / "Save" request (see portal.py). The window itself is the normal Hive Manager
# window: navigate, search, switch views, use the inspector; double-click a file or press the accept button to answer.

import os

import gi
gi.require_version('Gtk', '4.0')
from gi.repository import GLib, Gtk  # noqa: E402

try:                                    # present on X11 builds of GTK; not needed on Wayland-only systems
    gi.require_version('GdkX11', '4.0')
    from gi.repository import GdkX11  # noqa: E402
except (ValueError, ImportError):
    GdkX11 = None

from . import fallbackicons, portal  # noqa: E402


def _x11_transient_for(window, xid):
    """Mark our (X11) window as a transient of the foreign window `xid` (WM_TRANSIENT_FOR). GTK 4 has no call for a window it did not
    create, so this talks to Xlib directly through a short-lived second connection to the same server. False when not on X11."""
    import ctypes
    import ctypes.util
    surface = window.get_surface()
    if GdkX11 is None or not isinstance(surface, GdkX11.X11Surface):
        return False
    name = ctypes.util.find_library('X11')
    if not name:
        return False
    xlib = ctypes.CDLL(name)
    xlib.XOpenDisplay.restype = ctypes.c_void_p
    xlib.XOpenDisplay.argtypes = [ctypes.c_char_p]
    xlib.XSetTransientForHint.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong]
    xlib.XFlush.argtypes = [ctypes.c_void_p]
    xlib.XCloseDisplay.argtypes = [ctypes.c_void_p]
    display = xlib.XOpenDisplay(None)
    if not display:
        return False
    try:
        xlib.XSetTransientForHint(display, int(surface.get_xid()), int(xid))
        xlib.XFlush(display)
    finally:
        xlib.XCloseDisplay(display)
    return True


def attach_to_parent(window, handle, modal=True):
    """Best effort: make the dialog a child of the window that asked (the portal's `parent_window`: 'wayland:<exported handle>' or
    'x11:<xid>') and, like an Open dialog of any other toolkit, MODAL to it: it opens in front with focus, stays in front when the
    asking window is clicked, and that window takes no input until the dialog is answered or closed. Without a parent there is
    nothing to be modal to. Never raises."""
    if not handle or ':' not in handle:
        return False
    scheme, _sep, value = handle.partition(':')

    def apply(*_args):
        try:
            if scheme == 'wayland':
                gi.require_version('GdkWayland', '4.0')
                from gi.repository import GdkWayland
                attached = bool(GdkWayland.WaylandToplevel.set_transient_for_exported(window.get_surface(), value))
            elif scheme == 'x11':
                attached = _x11_transient_for(window, int(value, 0))
            else:
                attached = False
        except Exception:
            attached = False
        if attached and modal:
            window.set_modal(True)
        return attached
    if window.get_realized():
        return apply()
    window.connect('realize', apply)
    return True


class ChooserSession:
    """One pending request. `finish(response, results)` is called exactly once (portal.RESPONSE_*)."""

    def __init__(self, request, finish):
        self.request = request
        self._finish = finish
        self.answered = False
        self.window = None
        self.filter_index = request.initial_filter_index() if request.filters else None
        self.name_entry = None

    # ------------------------------------------------------------------ wiring
    def bind(self, window):
        self.window = window
        window.set_title(self.request.title)
        attach_to_parent(window, self.request.parent_window, self.request.modal)
        if self.request.filters:
            window.set_entry_filter(self.entry_filter)

    def entry_filter(self, entry):
        """Which files the panes show: only files matching the chosen filter (folders always stay). In folder mode no files at all."""
        if self.request.directory:
            return False
        if self.filter_index is None:
            return True
        return self.request.filters[self.filter_index].matches(entry.name, getattr(entry, 'content_type', '') or '')

    def set_filter_index(self, index):
        if self.request.filters and 0 <= index < len(self.request.filters):
            self.filter_index = index
            if self.window is not None:
                self.window.set_entry_filter(self.entry_filter)

    # ------------------------------------------------------------------ answering
    def _answer(self, response, paths=()):
        if self.answered:
            return
        self.answered = True
        results = portal.results_for(self.request, paths, self.filter_index) if response == portal.RESPONSE_OK else {}
        try:
            self._finish(response, results)
        finally:
            window, self.window = self.window, None
            if window is not None:
                GLib.idle_add(lambda: (window.close(), GLib.SOURCE_REMOVE)[1])

    def cancel(self):
        self._answer(portal.RESPONSE_CANCELLED)

    def window_closed(self):
        """The user closed the window (or the portal asked us to): that is a 'cancel' unless an answer was already given."""
        if not self.answered:
            self.answered = True
            try:
                self._finish(portal.RESPONSE_CANCELLED, {})
            except Exception:
                pass

    def pick(self, entries):
        """Double-click / Enter on files."""
        files = [e for e in entries if e.path and not e.is_dir and not e.special]
        if not files or self.request.directory:
            return
        if self.request.kind != 'open':
            if len(files) == 1 and self.name_entry is not None:          # in a save dialog a click on a file takes over its name
                self.name_entry.set_text(files[0].name)
            return
        if not self.request.multiple:
            files = files[:1]
        self._answer(portal.RESPONSE_OK, [e.path for e in files])

    def selection_summary(self):
        """Text for the bar: what the accept button will answer with."""
        pane = self.window.active if self.window else None
        if pane is None:
            return ''
        entries = [e for e in pane.selection if e.path and not e.special]
        if self.request.kind == 'save_files':
            return '%d files will be saved in this folder' % len(self.request.files)
        if self.request.kind == 'save':
            return ''
        if self.request.directory:
            folders = [e for e in entries if e.is_dir]
            if folders:
                return folders[0].name if len(folders) == 1 else '%d folders selected' % len(folders)
            return 'This folder: %s' % (os.path.basename(pane.current_dir() or '') or '/')
        files = [e for e in entries if not e.is_dir]
        if not files:
            return 'Select a file'
        if len(files) == 1 or not self.request.multiple:
            return files[0].name
        return '%d files selected' % len(files)

    def accept(self):
        window = self.window
        if window is None or self.answered:
            return
        pane = window.active
        folder = pane.current_dir()
        request = self.request
        if request.kind == 'open':
            entries = [e for e in pane.selection if e.path and not e.special]
            if request.directory:
                paths = [e.path for e in entries if e.is_dir] or ([folder] if folder else [])
            else:
                paths = [e.path for e in entries if not e.is_dir]
            if not paths:
                window.flash('Select %s first' % ('a folder' if request.directory else 'a file'), True)
                return
            if not request.multiple:
                paths = paths[:1]
            self._answer(portal.RESPONSE_OK, paths)
        elif request.kind == 'save':
            name = (self.name_entry.get_text() if self.name_entry is not None else request.suggested_name()).strip()
            if not name or '/' in name or name in ('.', '..'):
                window.flash('Type a file name without “/”', True)
                return
            if not folder:
                window.flash('Open a folder to save into', True)
                return
            target = os.path.join(folder, name)
            if os.path.exists(target):
                from .dialogs import confirm
                confirm(window, 'Replace the file?', '“%s” already exists in this folder. Replacing it overwrites its contents.' % name,
                        'Replace', lambda: self._answer(portal.RESPONSE_OK, [target]))
            else:
                self._answer(portal.RESPONSE_OK, [target])
        else:  # save_files: the names come from the application, the folder from here
            if not folder:
                window.flash('Open a folder to save into', True)
                return
            self._answer(portal.RESPONSE_OK, [os.path.join(folder, name) for name in request.files])


class ChooserBar(Gtk.Box):
    """Cancel | name or selection | file-type filter | accept (✓)."""

    def __init__(self, session):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.session = session
        request = session.request
        self.add_css_class('hive-chooser-bar')
        cancel = Gtk.Button(label='Cancel')
        cancel.add_css_class('hive-dialog-button')
        cancel.connect('clicked', lambda _b: session.cancel())
        self.append(cancel)
        if request.kind == 'save':
            self.name = Gtk.Entry()
            self.name.set_text(request.suggested_name())
            self.name.set_placeholder_text('File name')
            self.name.set_hexpand(True)
            self.name.add_css_class('hive-rename-entry')
            self.name.connect('activate', lambda _e: session.accept())
            session.name_entry = self.name
            self.append(self.name)
            self.summary = None
        else:
            self.name = None
            self.summary = Gtk.Label(label='')
            self.summary.set_xalign(0.0)
            self.summary.set_hexpand(True)
            self.summary.set_ellipsize(3)                      # Pango.EllipsizeMode.MIDDLE
            self.summary.add_css_class('hive-chooser-summary')
            self.append(self.summary)
        if request.filters:
            names = [f.name for f in request.filters]
            self.filter_box = Gtk.DropDown.new_from_strings(names)
            self.filter_box.set_selected(session.filter_index or 0)
            self.filter_box.connect('notify::selected', lambda dd, _p: session.set_filter_index(dd.get_selected()))
            self.append(self.filter_box)
        self.accept = Gtk.Button()
        self.accept.add_css_class('hive-dialog-button')
        self.accept.add_css_class('suggested')
        inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        inner.append(fallbackicons.icon('object-select-symbolic', 16))
        inner.append(Gtk.Label(label=request.accept_text()))
        self.accept.set_child(inner)
        self.accept.connect('clicked', lambda _b: session.accept())
        self.append(self.accept)
        self.refresh()

    def refresh(self):
        if self.summary is not None:
            self.summary.set_text(self.session.selection_summary())
