# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
# The process of one "window" plugin:  hive-manager.py --plugin-host PLUGIN_FOLDER CURRENT_FOLDER [FILES...]
# It makes a themed window and puts the widget returned by the plugin's create(ctx) into it.

import importlib.util
import os
import sys
import traceback

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Gdk', '4.0')
from gi.repository import Gio, GLib, Gtk  # noqa: E402

from .. import __version__, config  # noqa: E402
from . import manifest, registry  # noqa: E402
from .extensions import ExtensionApi  # noqa: E402


class Context(ExtensionApi):
    """What a window plugin gets. Stable for plugin API 1."""

    def __init__(self, plugin, window, folder, files):
        super().__init__(plugin, window)
        self.folder = folder
        self.files = list(files)
        self.window = window
        self.close_guard = None          # callable -> True while there is unsaved work

    def set_title(self, text):
        self.window.title_label.set_label(str(text))
        self.window.set_title(str(text))

    def add_header_button(self, label, tooltip, callback):
        button = Gtk.Button(label=label)
        button.set_tooltip_text(tooltip)
        button.add_css_class('hive-dialog-button')
        button.connect('clicked', lambda _b: callback())
        self.window.header.pack_start(button)
        return button

    def add_shortcut(self, accelerator, callback):
        """accelerator like '<Control>s'."""
        controller = Gtk.ShortcutController()
        controller.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        controller.add_shortcut(Gtk.Shortcut.new(Gtk.ShortcutTrigger.parse_string(accelerator),
                                                 Gtk.CallbackAction.new(lambda *_a: callback() or True)))
        self.window.add_controller(controller)

    def set_close_guard(self, has_unsaved):
        self.close_guard = has_unsaved

    def notify(self, text, error=False):
        self.window.status.set_label(str(text))
        self.window.status.set_visible(True)

    def confirm(self, title, body, yes_label, callback):
        from ..dialogs import confirm
        confirm(self.window, title, body, yes_label, callback)


class PluginWindow(Gtk.ApplicationWindow):
    def __init__(self, app, title):
        super().__init__(application=app, title=title)
        self.set_default_size(960, 680)
        self.add_css_class('hive-props')
        self.header = Gtk.HeaderBar()
        self.header.add_css_class('hive-prefs-bar')
        self.title_label = Gtk.Label(label=title)
        self.title_label.set_ellipsize(3)
        self.header.set_title_widget(self.title_label)
        self.set_titlebar(self.header)
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.status = Gtk.Label(xalign=0.0, wrap=True, margin_start=10, margin_end=10, margin_top=4, margin_bottom=4)
        self.status.set_visible(False)
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.body.set_vexpand(True)
        outer.append(self.body)
        outer.append(self.status)
        self.set_child(outer)


def _apply_theme(app):
    try:
        from ..app import StyleManager
        from .. import shapes as S
        options = config.load()['options']
        S.configure(options)
        app.styles = StyleManager()
        app.styles.apply(S.cfg.palette, options)
    except Exception:
        traceback.print_exc()         # an unthemed window is better than none


def build(app, plugin, folder, files):
    """-> (window, ok)."""
    window = PluginWindow(app, plugin['name'])
    ctx = Context(plugin, window, folder, files)
    if files:
        ctx.set_title(f'{os.path.basename(files[0])}  ·  {plugin["name"]}')
    ok = True
    try:
        sys.path.insert(0, plugin['folder'])
        spec = importlib.util.spec_from_file_location('hive_plugin_main', os.path.join(plugin['folder'], plugin['entry']))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        widget = module.create(ctx)
        widget.set_vexpand(True)
        widget.set_hexpand(True)
        window.body.append(widget)
    except Exception as exc:
        traceback.print_exc()
        ok = False
        message = Gtk.Label(label=f'{plugin["name"]} could not start:\n{exc}', wrap=True, margin_top=40, margin_start=20, margin_end=20)
        window.body.append(message)

    def on_close(_window):
        if ctx.close_guard is None or not ctx.close_guard():
            return False

        def discard():
            ctx.close_guard = None
            window.close()
        ctx.confirm('Unsaved changes', 'Close and lose the changes?', 'Discard', discard)
        return True
    window.connect('close-request', on_close)
    return window, ok


def main(argv):
    """argv: PLUGIN_FOLDER CURRENT_FOLDER [FILES...]"""
    if len(argv) < 2 or registry.safe_mode():
        sys.stderr.write('hive-manager: plugins are not available here\n')
        return 2
    try:
        plugin = manifest.load(argv[0], __version__)
    except manifest.ManifestError as exc:
        sys.stderr.write(f'hive-manager: {exc}\n')
        return 2
    result = {'code': 0}
    GLib.set_prgname('com.github.iShowSomeone.HiveManager')
    app = Gtk.Application(application_id=None, flags=Gio.ApplicationFlags.NON_UNIQUE)

    def activate(application):
        _apply_theme(application)
        window, ok = build(application, plugin, argv[1], argv[2:])
        result['code'] = 0 if ok else 1
        window.present()
    app.connect('activate', activate)
    app.run([])
    return result['code']
