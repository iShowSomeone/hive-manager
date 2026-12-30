# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
# Where plugins live, which are switched on, and how a window / command plugin is started (pure: no GTK).

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading

from .. import __version__
from ..config import config_dir
from . import manifest


def _data_home():
    return os.environ.get('XDG_DATA_HOME') or os.path.join(os.path.expanduser('~'), '.local', 'share')


def plugins_dir():
    # NOT inside share/hive-manager: install.sh replaces that whole folder on every install.
    return os.path.join(_data_home(), 'hive-manager-plugins')


def data_dir(plugin_id):
    path = os.path.join(_data_home(), 'hive-manager-plugin-data', plugin_id)
    os.makedirs(path, exist_ok=True)
    return path


def state_path():
    return os.path.join(config_dir(), 'plugins.json')


def load_state():
    try:
        with open(state_path(), encoding='utf-8') as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        data = {}
    data = data if isinstance(data, dict) else {}
    out = {'master': data.get('master') is not False}
    for key in ('enabled', 'double_click', 'errors'):
        out[key] = data[key] if isinstance(data.get(key), dict) else {}
    return out


def save_state(state):
    os.makedirs(config_dir(), exist_ok=True)
    handle_id, temp = tempfile.mkstemp(dir=config_dir(), prefix='.plugins-')      # own name: threads save too
    with os.fdopen(handle_id, 'w', encoding='utf-8') as handle:
        json.dump(state, handle, indent=2)
    os.replace(temp, state_path())


def set_value(key, plugin_id, value):
    state = load_state()
    if value:
        state[key][plugin_id] = value
    else:
        state[key].pop(plugin_id, None)
    save_state(state)


def set_master(on):
    state = load_state()
    state['master'] = bool(on)
    save_state(state)


def safe_mode():
    """--no-plugins / HIVE_NO_PLUGINS=1, and always in the administrator window."""
    return bool(os.environ.get('HIVE_NO_PLUGINS') or os.environ.get('HIVE_ADMIN') or os.geteuid() == 0 and os.environ.get('PKEXEC_UID'))


def search_paths():
    extra = [p for p in os.environ.get('HIVE_PLUGIN_PATH', '').split(os.pathsep) if p]
    return extra + [plugins_dir()]


def discover():
    """-> list of plugin dicts, sorted by name. Broken ones have an 'error' and cannot be switched on."""
    found = {}
    for root in search_paths():
        try:
            names = sorted(os.listdir(root))
        except OSError:
            continue
        for name in names:
            folder = os.path.join(root, name)
            if name.startswith('.') or not os.path.isfile(os.path.join(folder, 'plugin.json')):
                continue
            try:
                plugin = manifest.load(folder, __version__)
            except manifest.ManifestError as exc:
                plugin = {'id': name, 'name': name, 'version': '', 'description': '', 'runtime': '', 'folder': folder,
                          'extensions': [], 'commands': [], 'modules': [], 'deps': {}, 'error': str(exc)}
            found.setdefault(plugin['id'], plugin)
    return sorted(found.values(), key=lambda p: p['name'].lower())


def missing(plugin):
    """Requirements this computer does not have."""
    out = [c for c in plugin['commands'] if not shutil.which(c)]
    for name in plugin['modules']:
        try:
            present = importlib.util.find_spec(name) is not None
        except (ImportError, ValueError):
            present = False
        if not present:
            out.append(f'Python module {name}')
    return out


def enabled_plugins():
    if safe_mode():
        return []
    state = load_state()
    if not state['master']:
        return []
    return [p for p in discover() if not p.get('error') and state['enabled'].get(p['id'])]


def openers(path, plugins=None):
    """Enabled plugins that open this file."""
    name = os.path.basename(path).lower()
    plugins = enabled_plugins() if plugins is None else plugins
    return [p for p in plugins if p['runtime'] != 'extension' and any(name.endswith('.' + e) for e in p['extensions'])]


def double_click_opener(path):
    wanted = load_state()['double_click']
    return next((p for p in openers(path) if wanted.get(p['id'])), None)


def build_argv(plugin, files, folder):
    if plugin['runtime'] == 'command':
        from ..useractions import build_argv as substitute
        return substitute({'command': plugin['command']}, files, folder)
    script = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__)))), 'hive-manager.py')
    return [sys.executable, script, '--plugin-host', plugin['folder'], folder, *files]


def launch(plugin, files, folder, on_error=None):
    """Start the plugin in its own process. -> (ok, message). `on_error(text)` is called from a thread if it fails later."""
    lacking = missing(plugin)
    if lacking:
        return False, f'{plugin["name"]} needs: {", ".join(lacking)}'
    log = os.path.join(data_dir(plugin['id']), 'last-run.log')
    try:
        with open(log, 'w', encoding='utf-8') as handle:
            child = subprocess.Popen(build_argv(plugin, files, folder), stdin=subprocess.DEVNULL, stdout=handle, stderr=handle,
                                     cwd=folder if os.path.isdir(folder) else None, start_new_session=True)
    except (OSError, ValueError) as exc:
        return False, f'{plugin["name"]}: {exc}'

    def wait():
        code = child.wait()
        message = f'{plugin["name"]} stopped with an error (code {code}). Details: {log}' if code > 0 else ''
        set_value('errors', plugin['id'], message)
        if message and on_error:
            on_error(message)
    threading.Thread(target=wait, daemon=True).start()
    return True, ''
