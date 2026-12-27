# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The breadcrumb bar: clickable path segments, which Ctrl+L swaps for an entry where a path can be typed.

import os

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Gdk', '4.0')
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from . import fs  # noqa: E402
from .places import PLACES_LOCATION, TRASH_LOCATION  # noqa: E402


class PathBar(Gtk.Stack):
    def __init__(self, on_navigate, on_error):
        """on_navigate(path, select_path=None); on_error(message)."""
        super().__init__()
        self._on_navigate = on_navigate
        self._on_error = on_error
        self.on_drop = lambda paths, destination, copy: None   # files dropped on a crumb
        self._path = '/'
        self.set_hexpand(True)
        self.set_transition_type(Gtk.StackTransitionType.NONE)

        self._scroll = Gtk.ScrolledWindow()
        self._scroll.set_policy(Gtk.PolicyType.EXTERNAL, Gtk.PolicyType.NEVER)
        self._scroll.set_hexpand(True)
        self._scroll.set_focusable(False)
        self._scroll.add_css_class('hive-crumbs-scroll')
        self._box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self._box.add_css_class('hive-crumbs')
        self._scroll.set_child(self._box)
        self.add_named(self._scroll, 'crumbs')

        self._entry = Gtk.Entry()
        self._entry.add_css_class('hive-pathentry')
        self._entry.set_hexpand(True)
        self._entry.set_placeholder_text('Type a path and press Enter')
        self._entry.connect('activate', self._on_submit)
        keys = Gtk.EventControllerKey.new()
        keys.connect('key-pressed', self._on_entry_key)
        self._entry.add_controller(keys)
        focus = Gtk.EventControllerFocus.new()
        focus.connect('leave', lambda *_: self.show_crumbs())
        self._entry.add_controller(focus)
        self.add_named(self._entry, 'entry')

        self.set_visible_child_name('crumbs')

    def set_path(self, path):
        self._path = path
        child = self._box.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self._box.remove(child)
            child = following
        if path == PLACES_LOCATION:
            crumbs = [('Places', PLACES_LOCATION)]
        elif path == TRASH_LOCATION:
            crumbs = [('Places', PLACES_LOCATION), ('Trash', TRASH_LOCATION)]
        else:
            crumbs = fs.breadcrumbs(path)
        for index, (label, target) in enumerate(crumbs):
            if index > 0:
                separator = Gtk.Label(label='\u203a')
                separator.add_css_class('hive-crumb-sep')
                self._box.append(separator)
            # a plain label, not a Gtk.Button: theme button rules (padding, min-height) cannot inflate the bar
            button = Gtk.Label(label=label)
            button.add_css_class('hive-crumb')
            if index == len(crumbs) - 1:
                button.add_css_class('current')
            button.set_cursor_from_name('pointer')
            click = Gtk.GestureClick.new()
            click.set_button(1)
            click.connect('released', lambda _g, _n, _x, _y, p=target: self._on_navigate(p, None))
            button.add_controller(click)
            motion = Gtk.EventControllerMotion.new()
            motion.connect('enter', lambda *_a, b=button: b.add_css_class('hover'))
            motion.connect('leave', lambda *_a, b=button: b.remove_css_class('hover'))
            button.add_controller(motion)
            if target not in (PLACES_LOCATION, TRASH_LOCATION):
                self._make_drop_target(button, target)
            self._box.append(button)
        GLib.idle_add(self._scroll_to_end)

    def _make_drop_target(self, button, destination):
        try:
            target = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY | Gdk.DragAction.MOVE)
        except TypeError:
            target = Gtk.DropTarget.new(Gdk.FileList.__gtype__, Gdk.DragAction.COPY | Gdk.DragAction.MOVE)

        def dropped(_target, value, _x, _y):
            paths = [f.get_path() for f in value.get_files() if f.get_path()]
            drop = _target.get_current_drop()
            drag = drop.get_drag() if drop is not None else None
            copy = True if drag is None else bool(drag.get_selected_action() & Gdk.DragAction.COPY)
            self.on_drop(paths, destination, copy)
            return True

        target.connect('drop', dropped)
        target.connect('enter', lambda *_: (button.add_css_class('drop'), Gdk.DragAction.MOVE)[1])
        target.connect('leave', lambda *_: button.remove_css_class('drop'))
        button.add_controller(target)

    def _scroll_to_end(self):
        adjustment = self._scroll.get_hadjustment()
        if adjustment is None:
            return GLib.SOURCE_REMOVE
        adjustment.set_value(adjustment.get_upper() - adjustment.get_page_size())
        return GLib.SOURCE_REMOVE

    def is_editing(self):
        return self.get_visible_child_name() == 'entry'

    def focus_entry(self):
        self._entry.set_text('' if self._path in (PLACES_LOCATION, TRASH_LOCATION) else self._path)
        self.set_visible_child_name('entry')
        self._entry.grab_focus()
        self._entry.select_region(0, -1)

    def show_crumbs(self):
        if self.is_editing():
            self.set_visible_child_name('crumbs')

    def _on_entry_key(self, controller, keyval, keycode, state):
        if keyval == Gdk.KEY_Escape:
            self.show_crumbs()
            root = self.get_root()
            if root is not None:
                root.set_focus(None)
            return True
        return False

    def _on_submit(self, entry):
        typed = entry.get_text().strip().lower()
        if typed in ('trash:', 'trash://', 'trash:///', 'trash'):
            self.show_crumbs()
            self._on_navigate(TRASH_LOCATION, None)
            return
        if typed in ('places', 'places:', 'places://'):
            self.show_crumbs()
            self._on_navigate(PLACES_LOCATION, None)
            return
        base = self._path if os.path.isabs(self._path) else fs.home_dir()
        kind, value = fs.resolve_input(entry.get_text(), base)
        if kind is None:
            self._on_error(value)
            return
        self.show_crumbs()
        root = self.get_root()
        if root is not None:
            root.set_focus(None)
        if kind == 'dir':
            self._on_navigate(value, None)
        else:  # a file: show its folder with the file selected
            self._on_navigate(os.path.dirname(value) or '/', value)
