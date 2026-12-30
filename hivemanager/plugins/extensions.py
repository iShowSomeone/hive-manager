# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
# "extension" plugins: they run INSIDE Hive Manager and can change what it does. Every call is guarded: a hook that raises
# switches that extension off. A marker file catches one that hangs or crashes while loading.

import importlib.util
import json
import os
import sys
import traceback

from ..config import config_dir
from ..log import log_error
from . import deps, registry

_loaded = {}       # id -> (module, plugin)
_css = {}          # id -> [providers]
_started = False


class ExtensionApi:
    """The only thing an extension should use. A new object for every call, bound to the window it concerns."""

    def __init__(self, plugin, window=None):
        self.plugin_id = plugin['id']
        self.plugin_dir = plugin['folder']
        self._window = window

    @property
    def data_dir(self):
        return registry.data_dir(self.plugin_id)

    def notify(self, text, error=False):
        if self._window is not None:
            (self._window.flash_error if error else self._window.flash)(str(text))

    def current_folder(self):
        return self._window.active.current_dir() if self._window is not None else None

    def selected_paths(self):
        if self._window is None:
            return []
        return [e.path for e in self._window.active.targets() if e.path and not e.special]

    def navigate(self, path):
        if self._window is not None:
            self._window.active.navigate(path)

    def refresh(self):
        if self._window is not None:
            self._window.active.refresh()

    def copy_text(self, text):
        if self._window is not None:
            self._window.get_clipboard().set(str(text))

    def add_css(self, css):
        from gi.repository import Gdk, Gtk
        display = Gdk.Display.get_default()
        if display is None:
            return
        provider = Gtk.CssProvider()
        provider.load_from_data(css.encode())
        Gtk.StyleContext.add_provider_for_display(display, provider, Gtk.STYLE_PROVIDER_PRIORITY_USER + 1)
        _css.setdefault(self.plugin_id, []).append(provider)

    def get_setting(self, key, default=None):
        return _settings(self.plugin_id).get(key, default)

    def set_setting(self, key, value):
        data = _settings(self.plugin_id)
        data[key] = value
        with open(os.path.join(self.data_dir, 'settings.json'), 'w', encoding='utf-8') as handle:
            json.dump(data, handle)


def _settings(plugin_id):
    try:
        with open(os.path.join(registry.data_dir(plugin_id), 'settings.json'), encoding='utf-8') as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _marker():
    return os.path.join(config_dir(), 'plugin-loading')


def _fail(plugin_id, what):
    log_error(f'plugin {plugin_id}: {what}: {traceback.format_exc()}')
    registry.set_value('errors', plugin_id, f'{what} failed: {sys.exc_info()[1]!r}. The plugin was switched off.')
    registry.set_value('enabled', plugin_id, False)
    unload(plugin_id)


def load(plugin):
    """Import one extension and call activate(api). -> True when it is running."""
    pid = plugin['id']
    if pid in _loaded:
        return True
    os.makedirs(config_dir(), exist_ok=True)
    with open(_marker(), 'w', encoding='utf-8') as handle:
        handle.write(pid)
    try:
        name = 'hive_ext_' + pid.replace('-', '_')
        spec = importlib.util.spec_from_file_location(name, os.path.join(plugin['folder'], plugin['entry']))
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        _loaded[pid] = (module, plugin)
        if hasattr(module, 'activate'):
            module.activate(ExtensionApi(plugin))
        registry.set_value('errors', pid, '')
        return True
    except (Exception, SystemExit):
        _fail(pid, 'loading')
        return False
    finally:
        if os.path.exists(_marker()):
            os.remove(_marker())


def unload(plugin_id):
    item = _loaded.pop(plugin_id, None)
    if item and hasattr(item[0], 'deactivate'):
        try:
            item[0].deactivate(ExtensionApi(item[1]))
        except Exception:
            log_error(f'plugin {plugin_id}: deactivate: {traceback.format_exc()}')
    providers = _css.pop(plugin_id, [])
    if providers:
        from gi.repository import Gdk, Gtk
        for provider in providers:
            Gtk.StyleContext.remove_provider_for_display(Gdk.Display.get_default(), provider)


def sync():
    """Make the running extensions match the settings (after start-up and after any change in Preferences)."""
    if not _started:
        return
    wanted = {p['id']: p for p in registry.enabled_plugins() if p['runtime'] == 'extension' and not registry.missing(p) and not deps.missing(p)}
    for pid in list(_loaded):
        if pid not in wanted:
            unload(pid)
    for plugin in wanted.values():
        load(plugin)


def start():
    global _started
    try:
        with open(_marker(), encoding='utf-8') as handle:
            broken = handle.read().strip()
        os.remove(_marker())
        registry.set_value('enabled', broken, False)
        registry.set_value('errors', broken, 'Hive Manager stopped while loading this plugin, so it was switched off.')
    except OSError:
        pass
    _started = True
    sync()


def _call(hook, window, *args):
    """Run `hook` in every loaded extension -> [(plugin id, result)]."""
    out = []
    for pid, (module, plugin) in list(_loaded.items()):
        function = getattr(module, hook, None)
        if function is None:
            continue
        try:
            out.append((pid, function(ExtensionApi(plugin, window), *args)))
        except Exception:
            _fail(pid, hook)
    return out


def _guarded(pid, window, callback):
    def run():
        try:
            callback()
        except Exception:
            _fail(pid, 'menu entry')
            window.flash_error('A plugin failed and was switched off')
    return run


def _actions(results, window):
    out = []
    for pid, items in results:
        try:
            out += [(str(label), _guarded(pid, window, callback), '') for label, callback in list(items or [])[:5]]
        except Exception:
            _fail(pid, 'menu entries')
    return out


def context_actions(window, paths, folder):
    return _actions(_call('context_actions', window, paths, folder), window)


def main_actions(window):
    return _actions(_call('main_actions', window), window)


def on_activate(window, path):
    """True when an extension handled the double-click itself."""
    return any(result is True for _pid, result in _call('on_activate', window, path))


def on_folder_changed(window, path):
    _call('on_folder_changed', window, path)
