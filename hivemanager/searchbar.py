# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The search bar of a pane (Ctrl+F): a real text field, the scope ("This folder" / "All subfolders" = deep search), filters (type,
# modified, size, search inside files, match case) and a live status line. The Pane owns all state (query words in the view, the
# filters in pane.search_opts, the scope in pane.deep); this widget only shows it and reports changes (pane.set_scope,
# pane.set_search_option, view.set_query, pane.close_search).

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Gdk', '4.0')
gi.require_version('Pango', '1.0')
from gi.repository import Gdk, Gtk, Pango  # noqa: E402

from . import fallbackicons  # noqa: E402
from .search import KINDS, MODIFIED, SIZES  # noqa: E402
from .widgets import Toggle  # noqa: E402


def kind_names():
    return {'any': 'Any type', 'folder': 'Folders', 'text': 'Documents and text', 'image': 'Images', 'audio': 'Audio',
            'video': 'Video', 'archive': 'Archives', 'file': 'Other files'}


def modified_names():
    return {'any': 'Any time', 'today': 'Last 24 hours', 'week': 'Past 7 days', 'month': 'Past 30 days', 'year': 'Past year'}


def size_names():
    return {'any': 'Any size', 'small': 'Small (under 1 MB)', 'medium': 'Medium (1 – 100 MB)', 'large': 'Large (100 MB – 1 GB)',
            'huge': 'Huge (over 1 GB)'}


class SearchBar(Gtk.Revealer):
    __gtype_name__ = 'HiveSearchBar'

    def __init__(self, pane):
        super().__init__()
        self.pane = pane
        self._loading = False
        self._open = False
        self.set_transition_type(Gtk.RevealerTransitionType.SLIDE_DOWN)
        self.set_transition_duration(140)
        self.set_reveal_child(False)

        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        bar.add_css_class('hive-searchbar')
        self.entry = Gtk.SearchEntry()
        self.entry.set_hexpand(True)
        self.entry.add_css_class('hive-searchentry')
        if hasattr(self.entry, 'set_search_delay'):
            self.entry.set_search_delay(120)
        self.entry.connect('search-changed', self._on_text)
        self.entry.connect('activate', lambda _e: self._to_results())
        keys = Gtk.EventControllerKey()
        keys.connect('key-pressed', self._on_key)
        self.entry.add_controller(keys)
        bar.append(self.entry)

        scope = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        scope.add_css_class('hive-segment')
        self.folder_button = Gtk.ToggleButton(label='This folder')
        self.deep_button = Gtk.ToggleButton(label='All subfolders')
        self.deep_button.set_group(self.folder_button)
        for button in (self.folder_button, self.deep_button):
            button.add_css_class('hive-seg')
            button.set_focus_on_click(False)
            button.connect('toggled', self._on_scope)
            scope.append(button)
        self.deep_button.set_tooltip_text('Look in every subfolder too (Ctrl+F). Several words must all match; * and ? are wildcards.')
        bar.append(scope)

        self.filters = Gtk.MenuButton(label='Filters')
        self.filters.add_css_class('hive-dialog-button')
        self.filters.set_focus_on_click(False)
        self._build_filters()
        bar.append(self.filters)

        self.spinner = Gtk.Spinner()
        self.spinner.set_visible(False)
        bar.append(self.spinner)
        self.status = Gtk.Label(label='')
        self.status.add_css_class('hive-search-status')
        self.status.set_ellipsize(Pango.EllipsizeMode.END)
        self.status.set_max_width_chars(46)
        bar.append(self.status)

        close = fallbackicons.icon_button('window-close-symbolic', 14)
        close.set_has_frame(False)
        close.set_focus_on_click(False)
        close.set_tooltip_text('Close the search (Esc)')
        close.connect('clicked', lambda _b: self.pane.close_search())
        bar.append(close)
        scroll = Gtk.ScrolledWindow()                            # in a narrow pane the bar scrolls instead of being cut off
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
        scroll.set_propagate_natural_height(True)
        scroll.set_child(bar)
        self.set_child(scroll)
        self.sync()

    # ------------------------------------------------------------------ filters popover
    def _build_filters(self):
        from .prefs import Choice
        pop = Gtk.Popover()
        pop.add_css_class('hive-filters')
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_margin_top(10)
        box.set_margin_bottom(10)
        box.set_margin_start(12)
        box.set_margin_end(12)

        def row(text, widget):
            line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
            label = Gtk.Label(label=text)
            label.set_xalign(0.0)
            label.set_hexpand(True)
            line.append(label)
            line.append(widget)
            box.append(line)

        names = kind_names()
        self.kind = Choice(KINDS, [names[k] for k in KINDS], lambda v: self._changed(kind=v))
        row('Type', self.kind.button)
        names = modified_names()
        self.modified = Choice(MODIFIED, [names[k] for k in MODIFIED], lambda v: self._changed(modified=v))
        row('Modified', self.modified.button)
        names = size_names()
        self.size = Choice(SIZES, [names[k] for k in SIZES], lambda v: self._changed(size=v))
        row('Size', self.size.button)
        self.contents = Toggle(on_change=lambda t: self._changed(contents=t.get_active()))
        row('Search inside text files (looks in all subfolders)', self.contents)
        self.match_case = Toggle(on_change=lambda t: self._changed(match_case=t.get_active()))
        row('Match upper / lower case', self.match_case)
        reset = Gtk.Button(label='Reset filters')
        reset.add_css_class('hive-dialog-button')
        reset.set_halign(Gtk.Align.END)
        reset.connect('clicked', lambda _b: self.pane.set_search_option(kind='any', modified='any', size='any', contents=False, match_case=False))
        box.append(reset)
        pop.set_child(box)
        self.filters.set_popover(pop)

    def _changed(self, **change):
        if not self._loading:
            self.pane.set_search_option(**change)

    # ------------------------------------------------------------------ state shown from the pane
    def is_open(self):
        return self._open

    def sync(self):
        """Show the pane's scope and filters (without reporting them back)."""
        pane = self.pane
        opts = pane.search_opts
        self._loading = True
        try:
            self.deep_button.set_active(pane.deep)
            self.folder_button.set_active(not pane.deep)
            self.kind.set(opts['kind'])
            self.modified.set(opts['modified'])
            self.size.set(opts['size'])
            self.contents.set_active(opts['contents'])
            self.match_case.set_active(opts['match_case'])
            active = sum(1 for key in ('kind', 'modified', 'size') if opts[key] != 'any') + int(opts['contents']) + int(opts['match_case'])
            self.filters.set_label('Filters' + (f' ({active})' if active else ''))
            self.entry.set_placeholder_text('Search all subfolders: words, *.png, or text inside files' if pane.deep else 'Search this folder')
        finally:
            self._loading = False

    def open(self, focus=True):
        self._open = True
        self.set_reveal_child(True)
        self.mirror(self.pane.canvas.query)
        self.sync()
        if focus:
            self.entry.grab_focus()

    def close(self):
        self._open = False
        self.set_reveal_child(False)
        self.mirror('')
        root = self.get_root()
        if root is not None and self.entry.has_focus():
            root.set_focus(None)

    def mirror(self, text):
        """The view's query changed (type-to-search): show it in the field."""
        if self.entry.get_text() != text:
            self._loading = True
            try:
                self.entry.set_text(text)
                self.entry.set_position(-1)
            finally:
                self._loading = False

    def set_status(self, text, busy):
        self.status.set_text(text)
        self.status.set_visible(bool(text))
        self.spinner.set_visible(bool(busy))
        if busy:
            self.spinner.start()
        else:
            self.spinner.stop()

    # ------------------------------------------------------------------ user input
    def _on_text(self, entry):
        if not self._loading:
            self.pane.canvas.set_query(entry.get_text())

    def _on_scope(self, button):
        if self._loading or not button.get_active():
            return
        deep = button is self.deep_button
        self.pane.options['search_scope'] = 'deep' if deep else 'folder'
        self.pane.set_scope(deep)
        save = getattr(self.pane.host, 'save_config', None)
        if save is not None:
            save()

    def _on_key(self, controller, keyval, keycode, state):
        if keyval == Gdk.KEY_Escape:
            self.pane.close_search()
            return True
        if keyval in (Gdk.KEY_Down, Gdk.KEY_KP_Down):
            self._to_results()
            return True
        return False

    def _to_results(self):
        """Enter / Down in the field: the keyboard goes to the results (the first one gets selected)."""
        root = self.get_root()
        if root is not None:
            root.set_focus(None)
        view = self.pane.canvas
        if view is not None and not view.selected_entries():
            view.on_key(Gdk.KEY_Down, 0)
