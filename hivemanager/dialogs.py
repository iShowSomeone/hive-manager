# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Small modal windows: question / conflict dialogs, the "Open with" chooser, the Quick Look preview and the shortcut help.
# (Gtk.AlertDialog needs GTK 4.10, so these are plain windows that work on every GTK4.)

import os

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Gdk', '4.0')
gi.require_version('Pango', '1.0')
from gi.repository import Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

from . import fs  # noqa: E402
from .filetypes import KIND_LABELS  # noqa: E402
from . import dialogkeys
from .foldertools import format_size  # noqa: E402
from .widgets import compact_titlebar, tick_button  # noqa: E402
from . import fallbackicons  # noqa: E402

PREVIEW_TEXT_BYTES = 64 * 1024


def _clear(box):
    child = box.get_first_child()
    while child is not None:
        following = child.get_next_sibling()
        box.remove(child)
        child = following


def choose_folder(parent, title, callback, start=None):
    """Folder chooser: Gtk.FileDialog on GTK 4.10+, Gtk.FileChooserNative before. callback(path) runs only if one was chosen."""
    if hasattr(Gtk, 'FileDialog'):
        dialog = Gtk.FileDialog()
        dialog.set_title(title)
        if start and os.path.isdir(start):
            dialog.set_initial_folder(Gio.File.new_for_path(start))

        def done(source, result):
            try:
                gfile = source.select_folder_finish(result)
            except GLib.Error:
                return
            if gfile is not None and gfile.get_path():
                callback(gfile.get_path())
        dialog.select_folder(parent, None, done)
        return
    chooser = Gtk.FileChooserNative.new(title, parent, Gtk.FileChooserAction.SELECT_FOLDER, 'Select', 'Cancel')
    if start and os.path.isdir(start):
        chooser.set_current_folder(Gio.File.new_for_path(start))

    def response(native, code):
        gfile = native.get_file() if code == Gtk.ResponseType.ACCEPT else None
        parent._hive_chooser = None
        if gfile is not None and gfile.get_path():
            callback(gfile.get_path())
    chooser.connect('response', response)
    parent._hive_chooser = chooser      # keep it alive while it is open
    chooser.show()


class BookmarksDialog(Gtk.Window):
    """Rename, reorder and remove the bookmarks shown in the places sidebar (the same file Nautilus and Thunar use)."""

    def __init__(self, parent, on_change):
        super().__init__(title='Edit Bookmarks')
        self.set_transient_for(parent)
        self.set_default_size(520, 420)
        self.add_css_class('hive-props')
        compact_titlebar(self)
        self._on_change = on_change
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        outer.add_css_class('hive-props-body')
        head = Gtk.Label(label='Bookmarks')
        head.set_xalign(0.0)
        head.add_css_class('hive-props-title')
        outer.append(head)
        note = Gtk.Label(label='Rename a bookmark by editing its name and pressing Enter. Drag a folder onto the sidebar to add one.')
        note.set_xalign(0.0)
        note.set_wrap(True)
        note.add_css_class('hive-props-key')
        outer.append(note)
        scroller = Gtk.ScrolledWindow()
        scroller.set_vexpand(True)
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        scroller.set_child(self._list)
        outer.append(scroller)
        close = Gtk.Button(label='Close')
        close.add_css_class('hive-dialog-button')
        close.set_halign(Gtk.Align.END)
        close.connect('clicked', lambda _b: self.close())
        outer.append(close)
        self.set_child(outer)
        keys = Gtk.EventControllerKey.new()
        keys.connect('key-pressed', lambda c, k, kc, s: (self.close(), True)[1] if k == Gdk.KEY_Escape else False)
        self.add_controller(keys)
        self.rebuild()

    def rebuild(self):
        from . import places
        child = self._list.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self._list.remove(child)
            child = following
        marks = places.read_bookmarks()
        if not marks:
            empty = Gtk.Label(label='No bookmarks yet. Press Ctrl+D in a folder to add one.')
            empty.add_css_class('hive-props-key')
            self._list.append(empty)
        for path, label in marks:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            entry = Gtk.Entry()
            entry.set_text(label)
            entry.set_width_chars(16)
            entry.add_css_class('hive-rename-entry')
            entry.connect('activate', lambda e, p=path: self._act(places.rename_bookmark, p, e.get_text()))
            row.append(entry)
            row.append(tick_button(lambda e=entry, p=path: self._act(places.rename_bookmark, p, e.get_text()), 'Save name (Enter)'))
            where = Gtk.Label(label=path)
            where.set_xalign(0.0)
            where.set_hexpand(True)
            where.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
            where.add_css_class('hive-props-key')
            row.append(where)
            for icon, tip, action in (('go-up-symbolic', 'Move up', lambda p=path: places.move_bookmark(p, -1)),
                                      ('go-down-symbolic', 'Move down', lambda p=path: places.move_bookmark(p, 1)),
                                      ('edit-delete-symbolic', 'Remove', lambda p=path: places.remove_bookmark(p))):
                button = fallbackicons.icon_button(icon)
                button.set_tooltip_text(tip)
                button.set_has_frame(False)
                button.add_css_class('hive-nav')
                button.connect('clicked', lambda _b, a=action: self._act(lambda: a()))
                row.append(button)
            self._list.append(row)

    def _act(self, func, *args):
        func(*args)
        self._on_change()
        self.rebuild()


class PromptDialog(Gtk.Window):
    """One line of text. callback(text) runs on OK / Enter."""

    def __init__(self, parent, title, body, default, ok_label, callback):
        super().__init__(title=title)
        self.set_transient_for(parent)
        self.set_modal(True)
        self.set_resizable(False)
        self.add_css_class('hive-props')
        compact_titlebar(self)
        self._callback = callback
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.add_css_class('hive-props-body')
        head = Gtk.Label(label=title)
        head.set_xalign(0.0)
        head.add_css_class('hive-props-title')
        box.append(head)
        text = Gtk.Label(label=body)
        text.set_xalign(0.0)
        text.set_wrap(True)
        text.set_max_width_chars(48)
        text.add_css_class('hive-props-value')
        box.append(text)
        self._entry = Gtk.Entry()
        self._entry.set_text(default)
        self._entry.set_width_chars(36)
        self._entry.add_css_class('hive-rename-entry')
        self._entry.connect('activate', lambda _e: self._ok())
        self._entry.set_hexpand(True)
        line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        line.append(self._entry)
        line.append(tick_button(self._ok, ok_label))
        box.append(line)
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row.set_halign(Gtk.Align.END)
        cancel = Gtk.Button(label='Cancel')
        cancel.add_css_class('hive-dialog-button')
        cancel.connect('clicked', lambda _b: self.close())
        ok = Gtk.Button(label=ok_label)
        ok.add_css_class('hive-dialog-button')
        ok.add_css_class('suggested')
        ok.connect('clicked', lambda _b: self._ok())
        row.append(cancel)
        row.append(ok)
        box.append(row)
        self.set_child(box)
        keys = Gtk.EventControllerKey.new()
        keys.connect('key-pressed', lambda c, k, kc, s: (self.close(), True)[1] if k == Gdk.KEY_Escape else False)
        self.add_controller(keys)
        self._entry.grab_focus()

    def _ok(self):
        value = self._entry.get_text().strip()
        self.close()
        if value:
            self._callback(value)


class AskDialog(Gtk.Window):
    """A question with buttons. callback(value, checked) is called once; value is None if the window is just closed."""

    def __init__(self, parent, title, body, buttons, check_label=None, callback=None, default=None):
        super().__init__(title=title)
        self.set_transient_for(parent)
        self.set_modal(True)
        self.set_resizable(False)
        self.add_css_class('hive-props')
        compact_titlebar(self)
        self._callback = callback
        self._done = False
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.add_css_class('hive-props-body')
        head = Gtk.Label(label=title)
        head.set_xalign(0.0)
        head.add_css_class('hive-props-title')
        box.append(head)
        text = Gtk.Label(label=body)
        text.set_xalign(0.0)
        text.set_wrap(True)
        text.set_max_width_chars(54)
        text.set_selectable(False)
        text.add_css_class('hive-props-value')
        box.append(text)
        self._check = None
        if check_label:
            self._check = Gtk.CheckButton(label=check_label)
            box.append(self._check)
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row.set_halign(Gtk.Align.END)
        # Enter confirms: the default button is the one the caller names, else the LAST button (the affirmative one: Cancel comes first)
        self._default_value = default if default is not None else (buttons[-1][1] if buttons else None)
        default_button = None
        for label, value, style in buttons:
            button = Gtk.Button(label=label)
            button.add_css_class('hive-dialog-button')
            if style:
                button.add_css_class(style)
            button.connect('clicked', lambda _b, v=value: self._answer(v))
            row.append(button)
            if value == self._default_value and value is not None:
                default_button = button
        box.append(row)
        self.set_child(box)
        self.connect('close-request', self._on_close)
        keys = Gtk.EventControllerKey.new()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)          # before a focused button or the check box sees the key
        keys.connect('key-pressed', self._on_key)
        self.add_controller(keys)
        if default_button is not None:
            self.set_default_widget(default_button)
            default_button.add_css_class('hive-default')
            default_button.grab_focus()

    def _on_key(self, _controller, keyval, _keycode, _state):
        if keyval == Gdk.KEY_Escape:
            self._answer(None)
            return True
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_ISO_Enter) and self._default_value is not None:
            self._answer(self._default_value)
            return True
        return False

    def _answer(self, value):
        if self._done:
            return
        self._done = True
        checked = bool(self._check and self._check.get_active())
        self.close()
        if self._callback:
            self._callback(value, checked)

    def _on_close(self, _window):
        if not self._done:
            self._done = True
            if self._callback:
                self._callback(None, False)
        return False


def confirm(parent, title, body, yes_label, callback, danger=True):
    """callback() runs only when the user confirms."""
    AskDialog(parent, title, body, [('Cancel', None, ''), (yes_label, 'yes', 'danger' if danger else 'suggested')],
              callback=lambda value, _c: callback() if value == 'yes' else None, default='yes').present()      # Enter confirms


def conflict(parent, src, dst, is_dir, respond):
    """Ask what to do about an existing destination. respond(choice, apply_all)."""
    name = os.path.basename(dst)
    verb = 'Merge' if is_dir else 'Replace'
    body = (f'“{name}” already exists in “{os.path.dirname(dst)}”.\n\n'
            f'{verb} it, skip this item, or keep both by giving the new one a different name?')
    AskDialog(parent, 'File already exists', body,
              [('Cancel', 'cancel', ''), ('Skip', 'skip', ''), ('Keep both', 'keep', ''), (verb, 'replace', 'danger')],
              check_label='Apply to all remaining conflicts', default='keep',            # Enter keeps both: nothing is lost
              callback=lambda value, all_: respond(value or 'cancel', all_)).present()


class AppChooser(Gtk.Window):
    """"Open with…": pick any installed application. on_choose(app_info, make_default)."""

    def __init__(self, parent, apps, content_type, on_choose):
        super().__init__(title='Open with…')
        self.set_transient_for(parent)
        self.set_modal(True)
        self.set_default_size(420, 520)
        self.add_css_class('hive-props')
        compact_titlebar(self)
        self._apps = apps
        self._on_choose = on_choose
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.add_css_class('hive-props-body')
        head = Gtk.Label(label='Choose an application')
        head.set_xalign(0.0)
        head.add_css_class('hive-props-title')
        box.append(head)
        scroller = Gtk.ScrolledWindow()
        scroller.set_vexpand(True)
        self._list = Gtk.ListBox()
        self._list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self._list.connect('row-activated', lambda _l, row: self._choose(row))
        for app in apps:
            row = Gtk.ListBoxRow()
            line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            gicon = app.get_icon()
            if gicon is not None and not fallbackicons.use_drawing_for_gicon(gicon):
                icon = Gtk.Image.new_from_gicon(gicon)
            else:                                           # an application without an icon (or a theme without it) still gets a picture
                icon = fallbackicons.FallbackIcon('application-x-executable-symbolic', 28)
            icon.set_pixel_size(28)
            line.append(icon)
            name = Gtk.Label(label=app.get_name())
            name.set_xalign(0.0)
            line.append(name)
            row.set_child(line)
            self._list.append(row)
        scroller.set_child(self._list)
        box.append(scroller)
        self._default = Gtk.CheckButton(label=f'Always use for {KIND_LABELS.get(content_type, content_type) if content_type else "this type"} files')
        self._default.set_sensitive(bool(content_type))
        box.append(self._default)
        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        buttons.set_halign(Gtk.Align.END)
        cancel = Gtk.Button(label='Cancel')
        cancel.add_css_class('hive-dialog-button')
        cancel.connect('clicked', lambda _b: self.close())
        buttons.append(cancel)
        ok = Gtk.Button(label='Open')
        ok.add_css_class('hive-dialog-button')
        ok.add_css_class('suggested')
        ok.connect('clicked', lambda _b: self._choose(self._list.get_selected_row()))
        buttons.append(ok)
        box.append(buttons)
        self.set_child(box)
        dialogkeys.install_enter_default(self)

    def _choose(self, row):
        if row is None:
            return
        app = self._apps[row.get_index()]
        make_default = self._default.get_active()
        self.close()
        self._on_choose(app, make_default)


class PreviewWindow(Gtk.Window):
    """Quick Look: Space on a tile. Images are shown, text files show their first 64 KB, everything else its details."""

    def __init__(self, parent, entry):
        super().__init__(title=entry.name)
        self.set_transient_for(parent)
        self.set_default_size(720, 560)
        self.add_css_class('hive-props')
        compact_titlebar(self)
        body = None
        path = entry.path
        if entry.kind == 'image':
            picture = Gtk.Picture.new_for_filename(path)
            picture.set_can_shrink(True)
            if hasattr(picture, 'set_content_fit'):
                picture.set_content_fit(Gtk.ContentFit.CONTAIN)
            body = picture
        elif entry.kind in ('text', 'file') and not entry.is_dir:
            text = self._read_text(path)
            if text is not None:
                view = Gtk.TextView()
                view.set_editable(False)
                view.set_cursor_visible(False)
                view.set_monospace(True)
                view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
                view.set_left_margin(14)
                view.set_right_margin(14)
                view.set_top_margin(10)
                view.get_buffer().set_text(text)
                scroller = Gtk.ScrolledWindow()
                scroller.set_child(view)
                body = scroller
        if body is None:
            lines = [entry.name, KIND_LABELS.get(entry.kind, 'File')]
            if not entry.is_dir:
                lines.append(format_size(entry.size))
            label = Gtk.Label(label='\n'.join(lines))
            label.add_css_class('hive-props-title')
            body = label
        self.set_child(body)
        keys = Gtk.EventControllerKey.new()
        keys.connect('key-pressed', self._on_key)
        self.add_controller(keys)

    @staticmethod
    def _read_text(path):
        try:
            with open(path, 'rb') as handle:
                data = handle.read(PREVIEW_TEXT_BYTES)
        except OSError:
            return None
        if b'\0' in data:
            return None
        try:
            return data.decode('utf-8')
        except UnicodeDecodeError:
            return data.decode('latin-1')

    def _on_key(self, controller, keyval, keycode, state):
        if keyval in (Gdk.KEY_Escape, Gdk.KEY_space):
            self.close()
            return True
        return False


SHORTCUTS = [
    ('Navigation', [
        ('Open folder / file', 'Double-click or Enter'), ('Go up', 'Backspace, Alt+Up or Left (list)'), ('Enter selected folder', 'Right (list)'), ('Reopen closed tab', 'Ctrl+Shift+T'), ('Move focus without selecting / toggle (list)', 'Ctrl+↑↓ / Ctrl+Space'), ('Properties', 'Alt+Enter'), ('Back / Forward', 'Alt+←  /  Alt+→'),
        ('Places', 'Alt+Home'), ('Type a path', 'Ctrl+L'), ('Refresh', 'F5'), ('Search', 'Just start typing'),
        ('Search subfolders', 'Ctrl+F'), ('Move between items', 'Arrow keys, Home, End, Page Up / Down')]),
    ('Tabs and panes', [
        ('New tab', 'Ctrl+T'), ('Close tab', 'Ctrl+W'), ('Next / previous tab', 'Ctrl+Tab  /  Ctrl+Shift+Tab'),
        ('Go to tab 1 – 9', 'Ctrl+1 … Ctrl+9'), ('Open folder in a new tab', 'Middle-click a folder'),
        ('Split view on / off', 'F3'), ('Switch pane', 'F6'), ('Copy / move to the other pane', 'F7  /  F8')]),
    ('Selection', [
        ('Select several', 'Ctrl+click, Shift+click'), ('Rubber band (honeycomb)', 'Shift+drag on empty space'),
        ('Select all / invert', 'Ctrl+A  /  Ctrl+I'), ('Select by pattern', 'Ctrl+S'), ('Extend with the keyboard', 'Shift+arrows')]),
    ('Files', [
        ('Copy / Cut / Paste', 'Ctrl+C  /  Ctrl+X  /  Ctrl+V'), ('New folder', 'Ctrl+Shift+N'), ('Rename (batch rename for several)', 'F2'),
        ('Move to Trash', 'Delete'), ('Delete permanently', 'Shift+Delete'), ('Undo / Redo', 'Ctrl+Z  /  Ctrl+Shift+Z'),
        ('Quick preview', 'Space'), ('Copy path', 'Ctrl+Shift+C'), ('Open terminal here', 'F4'), ('Bookmark this folder', 'Ctrl+D'), ('Open with…', 'Ctrl+O'), ('New window', 'Ctrl+N')]),
    ('View', [
        ('List / Grid / Columns / Honeycomb view', 'Alt+1 … Alt+4'), ('Search bar: this folder or all subfolders', 'Ctrl+F'), ('Show / hide the places sidebar', 'Ctrl+B'),
        ('Show / hide the inspector', 'F9'), ('Show hidden files', 'Ctrl+H'), ('Preferences', 'Ctrl+,'),
        ('Frame-time meter', 'Ctrl+Shift+F'), ('This window', 'F1')]),
]


class HelpWindow(Gtk.Window):
    def __init__(self, parent):
        super().__init__(title='Keyboard shortcuts')
        self.set_transient_for(parent)
        self.set_default_size(560, 620)
        self.add_css_class('hive-props')
        compact_titlebar(self)
        scroller = Gtk.ScrolledWindow()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.add_css_class('hive-props-body')
        for title, rows in SHORTCUTS:
            head = Gtk.Label(label=title)
            head.set_xalign(0.0)
            head.add_css_class('hive-props-title')
            head.set_margin_top(10)
            box.append(head)
            grid = Gtk.Grid(column_spacing=24, row_spacing=4)
            for index, (what, keys) in enumerate(rows):
                left = Gtk.Label(label=what)
                left.set_xalign(0.0)
                left.add_css_class('hive-props-value')
                right = Gtk.Label(label=keys)
                right.set_xalign(0.0)
                right.add_css_class('hive-props-key')
                grid.attach(left, 0, index, 1, 1)
                grid.attach(right, 1, index, 1, 1)
            box.append(grid)
        scroller.set_child(box)
        self.set_child(scroller)
        keys = Gtk.EventControllerKey.new()
        keys.connect('key-pressed', lambda c, k, kc, s: (self.close(), True)[1] if k in (Gdk.KEY_Escape, Gdk.KEY_F1) else False)
        self.add_controller(keys)


# ============================================================================ Part C dialogs
class CompressDialog(Gtk.Window):
    """Name + format for a new archive. on_ok(destination_path, format_key)."""

    def __init__(self, parent, paths, on_ok):
        from . import archive
        super().__init__(title='Compress')
        self.set_transient_for(parent)
        self.set_modal(True)
        self.set_resizable(False)
        self.add_css_class('hive-props')
        compact_titlebar(self)
        self._paths = paths
        self._on_ok = on_ok
        self._formats = archive.available_formats()
        directory = os.path.dirname(paths[0].rstrip('/'))
        self._directory = directory
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.add_css_class('hive-props-body')
        head = Gtk.Label(label='Compress' + (f' “{os.path.basename(paths[0].rstrip("/"))}”' if len(paths) == 1 else f' {len(paths)} items'))
        head.set_xalign(0.0)
        head.add_css_class('hive-props-title')
        box.append(head)
        self._name = Gtk.Entry()
        self._name.add_css_class('hive-rename-entry')
        self._name.set_width_chars(34)
        self._name.set_text(os.path.basename(paths[0].rstrip('/')) if len(paths) == 1 else 'Archive')
        box.append(self._name)
        self._format = Gtk.DropDown.new_from_strings([f'{label}  ({ext})' for _k, ext, label in self._formats])
        box.append(self._format)
        self._error = Gtk.Label(label='')
        self._error.set_xalign(0.0)
        self._error.add_css_class('hive-menu-error')
        box.append(self._error)
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row.set_halign(Gtk.Align.END)
        cancel = Gtk.Button(label='Cancel')
        cancel.set_has_frame(False)
        cancel.add_css_class('hive-dialog-button')
        cancel.connect('clicked', lambda _b: self.close())
        ok = Gtk.Button(label='Compress')
        ok.set_has_frame(False)
        ok.add_css_class('hive-dialog-button')
        ok.add_css_class('suggested')
        ok.connect('clicked', self._submit)
        self._name.connect('activate', self._submit)
        row.append(cancel)
        row.append(ok)
        box.append(row)
        self.set_child(box)
        dialogkeys.install_enter_default(self)

    def _submit(self, *_args):
        name = self._name.get_text().strip()
        problem = fs.validate_name(name)
        if problem:
            self._error.set_text(problem)
            return
        key, ext, _label = self._formats[self._format.get_selected()]
        if name.lower().endswith(ext):
            name = name[:-len(ext)]
        destination = os.path.join(self._directory, name + ext)
        self.close()
        self._on_ok(destination, key)


class BatchRenameDialog(Gtk.Window):
    """Rename several items with find / replace, prefix / suffix, case, numbering and extension rules, with a live preview."""

    def __init__(self, parent, directory, entries, on_apply):
        from . import batchrename
        super().__init__(title='Batch rename')
        self.set_transient_for(parent)
        self.set_modal(True)
        self.set_default_size(620, 640)
        self.add_css_class('hive-props')
        compact_titlebar(self)
        self._br = batchrename
        self._directory = directory
        self._names = [e.name for e in entries]
        self._existing = set(os.listdir(directory)) if os.path.isdir(directory) else set()
        self._on_apply = on_apply
        self._problems = []
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        outer.add_css_class('hive-props-body')
        head = Gtk.Label(label='Batch rename' + f'  ·  {len(self._names)} ' + 'items')
        head.set_xalign(0.0)
        head.add_css_class('hive-props-title')
        outer.append(head)
        grid = Gtk.Grid(column_spacing=10, row_spacing=6)
        self._fields = {}

        def entry(key, label, row, placeholder='', col=0):
            lab = Gtk.Label(label=label)
            lab.set_xalign(1.0)
            lab.add_css_class('hive-props-key')
            widget = Gtk.Entry()
            widget.set_placeholder_text(placeholder)
            widget.set_hexpand(True)
            widget.add_css_class('hive-rename-entry')
            widget.connect('changed', lambda _w: self._update())
            grid.attach(lab, col, row, 1, 1)
            grid.attach(widget, col + 1, row, 1, 1)
            self._fields[key] = widget

        entry('find', 'Find', 0)
        entry('replace', 'Replace with', 1)
        self._regex = Gtk.CheckButton(label='Regular expression')
        self._regex.connect('toggled', lambda _w: self._update())
        grid.attach(self._regex, 1, 2, 1, 1)
        entry('prefix', 'Add before', 3)
        entry('suffix', 'Add after', 4)
        entry('extension', 'New extension', 5, 'leave empty to keep')
        lab = Gtk.Label(label='Letter case')
        lab.set_xalign(1.0)
        lab.add_css_class('hive-props-key')
        self._case = Gtk.DropDown.new_from_strings(batchrename.CASES)
        self._case.connect('notify::selected', lambda *_a: self._update())
        grid.attach(lab, 0, 6, 1, 1)
        grid.attach(self._case, 1, 6, 1, 1)
        self._number = Gtk.CheckButton(label='Number the items')
        self._number.connect('toggled', lambda _w: self._update())
        grid.attach(self._number, 1, 7, 1, 1)
        numbers = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._start = Gtk.SpinButton.new_with_range(0, 99999, 1)
        self._start.set_value(1)
        self._width = Gtk.SpinButton.new_with_range(1, 8, 1)
        self._width.set_value(2)
        self._where = Gtk.DropDown.new_from_strings(['after the name', 'before the name'])
        for widget, text in ((self._start, 'from'), (self._width, 'digits'), (self._where, '')):
            if text:
                numbers.append(Gtk.Label(label=text))
            numbers.append(widget)
        self._start.connect('value-changed', lambda _w: self._update())
        self._width.connect('value-changed', lambda _w: self._update())
        self._where.connect('notify::selected', lambda *_a: self._update())
        grid.attach(numbers, 1, 8, 1, 1)
        outer.append(grid)
        scroller = Gtk.ScrolledWindow()
        scroller.set_vexpand(True)
        scroller.set_min_content_height(180)
        self._preview = Gtk.ListBox()
        self._preview.set_selection_mode(Gtk.SelectionMode.NONE)
        scroller.set_child(self._preview)
        outer.append(scroller)
        self._status = Gtk.Label(label='')
        self._status.set_xalign(0.0)
        self._status.add_css_class('hive-menu-error')
        outer.append(self._status)
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row.set_halign(Gtk.Align.END)
        cancel = Gtk.Button(label='Cancel')
        cancel.set_has_frame(False)
        cancel.add_css_class('hive-dialog-button')
        cancel.connect('clicked', lambda _b: self.close())
        self._apply = Gtk.Button(label='Rename')
        self._apply.set_has_frame(False)
        self._apply.add_css_class('hive-dialog-button')
        self._apply.add_css_class('suggested')
        self._apply.connect('clicked', self._submit)
        row.append(cancel)
        row.append(self._apply)
        outer.append(row)
        self.set_child(outer)
        dialogkeys.install_enter_default(self)
        self._update()

    def _rules(self):
        f = self._fields
        extension = f['extension'].get_text().strip()
        return self._br.Rules(
            find=f['find'].get_text(), replace=f['replace'].get_text(), regex=self._regex.get_active(),
            prefix=f['prefix'].get_text(), suffix=f['suffix'].get_text(), case=self._br.CASES[self._case.get_selected()],
            number=self._number.get_active(), number_start=int(self._start.get_value()), number_width=int(self._width.get_value()),
            number_position='prefix' if self._where.get_selected() == 1 else 'suffix', extension=extension or None)

    def _update(self):
        self._new, self._problems = self._br.compute(self._names, self._rules(), self._existing)
        _clear(self._preview)
        bad = {i for i, _m in self._problems}
        for index, (old, new) in enumerate(zip(self._names, self._new)):
            row = Gtk.ListBoxRow()
            line = Gtk.Label(label=(old if old == new else f'{old}   →   {new}'))
            line.set_xalign(0.0)
            line.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
            line.add_css_class('hive-menu-error' if index in bad else 'hive-props-value')
            row.set_child(line)
            self._preview.append(row)
        changed = sum(1 for a, b in zip(self._names, self._new) if a != b)
        self._status.set_text(self._problems[0][1] if self._problems else (f'{changed} ' + 'will be renamed' if changed else 'Nothing to change yet'))
        self._apply.set_sensitive(not self._problems and changed > 0)

    def _submit(self, _button):
        if self._problems:
            return
        moves = self._br.plan_moves(self._directory, self._names, self._new)
        self.close()
        self._on_apply(moves)


class ConnectDialog(Gtk.Window):
    """Connect to Server…: type smb://, sftp://, ftp://, dav://, nfs:// address. on_connect(uri, remember)."""

    def __init__(self, parent, on_connect):
        from . import places
        super().__init__(title='Connect to Server')
        self.set_transient_for(parent)
        self.set_modal(True)
        self.set_resizable(False)
        self.add_css_class('hive-props')
        compact_titlebar(self)
        self._places = places
        self._on_connect = on_connect
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.add_css_class('hive-props-body')
        head = Gtk.Label(label='Connect to Server')
        head.set_xalign(0.0)
        head.add_css_class('hive-props-title')
        box.append(head)
        self._entry = Gtk.Entry()
        self._entry.set_width_chars(44)
        self._entry.set_placeholder_text('smb://server/share   sftp://user@host/folder   ftp://host   dav://host/path')
        self._entry.add_css_class('hive-rename-entry')
        self._entry.connect('activate', self._submit)
        box.append(self._entry)
        note = Gtk.Label(label='Needs GVFS (gvfs-backends on Debian / Ubuntu). Passwords are asked by the system.')
        note.set_xalign(0.0)
        note.set_wrap(True)
        note.add_css_class('hive-note')
        box.append(note)
        self._remember = Gtk.CheckButton(label='Remember this server (adds a bookmark)')
        self._remember.set_active(True)
        box.append(self._remember)
        self._error = Gtk.Label(label='')
        self._error.set_xalign(0.0)
        self._error.set_wrap(True)
        self._error.add_css_class('hive-menu-error')
        box.append(self._error)
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row.set_halign(Gtk.Align.END)
        cancel = Gtk.Button(label='Cancel')
        cancel.set_has_frame(False)
        cancel.add_css_class('hive-dialog-button')
        cancel.connect('clicked', lambda _b: self.close())
        ok = Gtk.Button(label='Connect')
        ok.set_has_frame(False)
        ok.add_css_class('hive-dialog-button')
        ok.add_css_class('suggested')
        ok.connect('clicked', self._submit)
        row.append(cancel)
        row.append(ok)
        box.append(row)
        self.set_child(box)
        dialogkeys.install_enter_default(self)

    def _submit(self, *_args):
        uri, error = self._places.normalize_uri(self._entry.get_text())
        if uri is None:
            self._error.set_text(error)
            return
        remember = self._remember.get_active()
        self.close()
        self._on_connect(uri, remember)
