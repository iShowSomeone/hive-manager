# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The folder tree shown in the inspector (like the file tree on GitHub): folders expand in place, children are listed lazily
# the first time a folder opens, junk folders (.git, node_modules, ...) are dimmed, a click on a file reveals it in the pane
# and a double-click on a folder opens it. visible_text() returns exactly what is on screen so it can be copied.

import os
import weakref

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Pango', '1.0')
from gi.repository import GLib, Gtk, Pango  # noqa: E402

from . import foldertools, gitignore, runtime, workers  # noqa: E402
from .filetypes import classify, kind_color  # noqa: E402

MAX_ROWS = 400
FIRST_BATCH = 20            # rows built at once so something shows immediately ...
BATCH = 24                  # ... the rest follow in small idle batches (a 400-row tree used to block the window for 130-440 ms)


def _hex(color):
    return '#%02x%02x%02x' % tuple(int(max(0, min(1, c)) * 255) for c in color)


class _TreeRow(Gtk.Box):
    """One recycled row of the tree. Rows are NOT created and destroyed on every rebuild any more: measured with the real app, a destroyed
    row (box + 4 labels + a click controller) is never returned to the allocator (about 24 KB each: 8 MB for every folder shown in the
    inspector, 300 MB after a few dozen folders). A row is reconfigured instead, so at most MAX_ROWS of them ever exist."""
    __gtype_name__ = 'HiveTreeRow'

    def __init__(self, on_press):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self.add_css_class('hive-tree-row')
        self.path = ''
        self.is_dir = False
        self.arrow = Gtk.Label()
        self.arrow.add_css_class('hive-tree-arrow')
        self.dot = Gtk.Label()
        self.label = Gtk.Label()
        self.label.set_xalign(0.0)
        self.label.set_hexpand(True)
        self.label.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        self.label.add_css_class('hive-tree-name')
        self.info = Gtk.Label()
        self.info.add_css_class('hive-tree-size')
        for part in (self.arrow, self.dot, self.label, self.info):
            self.append(part)
        click = Gtk.GestureClick.new()
        click.set_button(1)
        click.connect('pressed', on_press)
        self.add_controller(click)

    def configure(self, depth, name, path, is_dir, size, junk, expanded, color):
        self.path, self.is_dir = path, is_dir
        if junk:
            self.add_css_class('dim')
        else:
            self.remove_css_class('dim')
        self.set_margin_start(depth * 14)
        self.arrow.set_text(('\u25be' if expanded else '\u25b8') if is_dir else '')
        self.dot.set_markup(f'<span foreground="{color}">{"■" if is_dir else "●"}</span>')
        self.label.set_text(name + ('/' if is_dir else ''))
        self.info.set_text('' if is_dir else foldertools.format_size(size))
        self.info.set_visible(not is_dir)


class TreePanel(Gtk.Box):
    def __init__(self, on_reveal, on_open_dir):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self._on_reveal = on_reveal
        self._on_open_dir = on_open_dir
        self._root = None
        self._hidden = False
        self._accent = (0.96, 0.7, 0.0)
        self._expanded = set()
        self._children = {}
        self._truncated = False
        self._gen = 0
        self._pool = []                  # recycled _TreeRow widgets
        self._all_rows = []              # every row ever made: keeps their Python wrappers (and .path) alive; freed with the panel
        self._scroll = Gtk.ScrolledWindow()
        self._scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._scroll.set_min_content_height(120)
        self._scroll.set_max_content_height(360)
        self._scroll.set_propagate_natural_height(True)
        self._scroll.add_css_class('framed')
        self._box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._box.set_margin_top(4)
        self._box.set_margin_bottom(4)
        self._scroll.set_child(self._box)
        self.append(self._scroll)

    # ------------------------------------------------------------------ data
    def set_root(self, path, show_hidden=False, accent=None, keep_state=True):
        if accent:
            self._accent = accent
        same = path == self._root
        self._root, self._hidden = path, show_hidden
        if not (same and keep_state):
            self._expanded = set()
        self._children = {}
        self._rebuild()

    def _list(self, path):
        if path not in self._children:
            items, error = foldertools.list_children(path, self._hidden)
            self._children[path] = (items, error)
        return self._children[path]

    # ------------------------------------------------------------------ rows
    def _clear(self):
        child = self._box.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self._box.remove(child)
            if isinstance(child, _TreeRow) and len(self._pool) < MAX_ROWS + 20:
                self._pool.append(child)                   # kept for the next rebuild (see _TreeRow)
            child = following

    def _rebuild(self):
        self._gen += 1
        gen = self._gen
        self._clear()
        self._truncated = False
        if not self._root:
            return
        if self._root not in self._children:                       # first listing of this folder: off the main thread
            loading = Gtk.Label(label='Loading…')
            loading.set_xalign(0.0)
            loading.add_css_class('hive-note')
            loading.set_margin_start(8)
            self._box.append(loading)
            root, hidden = self._root, self._hidden

            def work():
                result = foldertools.list_children(root, hidden)
                GLib.idle_add(done, result)

            def done(result):
                if gen == self._gen and root == self._root:
                    self._children.setdefault(root, result)
                    self._rebuild()
                return GLib.SOURCE_REMOVE
            workers.submit(work)
            return
        specs = []
        count = [0]
        self._collect(self._root, 0, count, specs)
        if count[0] == 0:
            items, error = self._list(self._root)
            specs.append(('note', 'This folder is empty' if not error else error, 0, True))
        self._emit(specs, gen)

    def _collect(self, path, depth, count, specs):
        """The rows to show, as cheap tuples (no widgets yet)."""
        items, error = self._list(path)
        if error:
            specs.append(('note', error, depth, False))
            return
        mode = runtime.get('tree_gitignore', 'dim')
        ignore = gitignore.for_folder(path) if mode != 'off' else None
        for name, is_dir, size, _mtime, link in items:
            ignored = bool(ignore) and ignore.ignored(os.path.join(path, name), is_dir and not link)
            if ignored and mode == 'hide' and name != '.git':
                continue
            if count[0] >= MAX_ROWS:
                if not self._truncated:
                    self._truncated = True
                    specs.append(('more',))
                return
            count[0] += 1
            full = os.path.join(path, name)
            real_dir = is_dir and not link
            specs.append(('row', depth, name, full, real_dir, size, ignored or name in foldertools.JUNK_NAMES))
            if real_dir and full in self._expanded:
                self._collect(full, depth + 1, count, specs)

    def _emit(self, specs, gen):
        """Build the widgets: a first batch now, the rest in idle batches (abandoned when the tree is rebuilt meanwhile)."""
        state = {'at': 0}

        def build(limit):
            end = min(len(specs), state['at'] + limit)
            while state['at'] < end:
                spec = specs[state['at']]
                state['at'] += 1
                if spec[0] == 'row':
                    self._box.append(self._row(*spec[1:]))
                elif spec[0] == 'more':
                    more = Gtk.Label(label='… more items (use Copy tree for everything)')
                    more.set_xalign(0.0)
                    more.add_css_class('hive-note')
                    more.set_margin_start(8)
                    self._box.append(more)
                else:
                    note = Gtk.Label(label=spec[1])
                    note.set_xalign(0.0)
                    note.add_css_class('hive-note')
                    note.set_margin_start(8 + (0 if spec[3] else spec[2] * 14))
                    self._box.append(note)

        def more_batches():
            if gen != self._gen:
                return GLib.SOURCE_REMOVE
            build(BATCH)
            return GLib.SOURCE_CONTINUE if state['at'] < len(specs) else GLib.SOURCE_REMOVE
        build(FIRST_BATCH)
        if state['at'] < len(specs):
            GLib.idle_add(more_batches, priority=GLib.PRIORITY_LOW)

    def _row(self, depth, name, path, is_dir, size, junk):
        if self._pool:
            row = self._pool.pop()
        else:
            row = _TreeRow(self._weak_pressed())
            self._all_rows.append(row)
        color = _hex(kind_color(classify('', name, is_dir), self._accent))
        row.configure(depth, name, path, is_dir, size, junk, path in self._expanded, color)
        return row

    def _weak_pressed(self):
        """The click handler of a row, holding this panel only WEAKLY. A row is a child of the panel, so a callback on the row that holds the
        panel (a lambda over `self`, or a bound method) is a reference cycle that runs through C (panel -> row -> controller -> callback ->
        panel): Python's collector cannot see it, and every panel ever built, with its 400 rows, stayed alive (8 MB per folder shown)."""
        ref = weakref.WeakMethod(self._row_pressed)

        def pressed(gesture, n_press, x, y):
            method = ref()
            if method is not None:
                method(gesture, n_press, x, y)
        return pressed

    def _row_pressed(self, gesture, n_press, _x, _y):
        row = gesture.get_widget()
        if isinstance(row, _TreeRow):
            self._clicked(row.path, row.is_dir, n_press)

    def _clicked(self, path, is_dir, n_press):
        if is_dir:
            if n_press >= 2:
                self._on_open_dir(path)
                return
            if path in self._expanded:
                self._expanded.discard(path)
            else:
                self._expanded.add(path)
            self._rebuild()
        else:
            self._on_reveal(path)

    # ------------------------------------------------------------------ copying
    def _nodes(self, path):
        nodes = []
        for name, is_dir, size, _mtime, link in self._list(path)[0]:
            full = os.path.join(path, name)
            real_dir = is_dir and not link
            nodes.append({'name': name, 'dir': real_dir, 'size': size,
                          'children': self._nodes(full) if real_dir and full in self._expanded else []})
        return nodes

    def visible_text(self, fmt='ascii', sizes=False):
        """The tree exactly as shown (only expanded folders), in the given format."""
        if not self._root:
            return ''
        nodes = self._nodes(self._root)
        name = os.path.basename(self._root.rstrip('/')) or self._root
        if fmt == 'json':
            import json
            return json.dumps({'name': name, 'type': 'directory', 'children': foldertools._json(nodes)}, indent=2, ensure_ascii=False)
        if fmt == 'paths':
            return '\n'.join(foldertools._paths(nodes))
        if fmt == 'markdown':
            return f'- **{name}/**\n' + '\n'.join(foldertools._render(nodes, 'markdown', sizes, '  '))
        return f'{name}/\n' + '\n'.join(foldertools._render(nodes, 'ascii', sizes))

    def expand_all(self, depth=2):
        """Expand every folder down to `depth` levels."""
        def walk(path, level):
            if level >= depth:
                return
            for name, is_dir, _s, _m, link in self._list(path)[0]:
                full = os.path.join(path, name)
                if is_dir and not link and name not in foldertools.JUNK_NAMES:
                    self._expanded.add(full)
                    walk(full, level + 1)
        if self._root:
            walk(self._root, 0)
            self._rebuild()

    def collapse_all(self):
        self._expanded = set()
        self._rebuild()
