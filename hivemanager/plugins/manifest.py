# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
# plugin.json reader and validator (pure).

import json
import os
import re
import shlex

from . import API

RUNTIMES = ('window', 'command', 'extension')
ID_RE = re.compile(r'^[a-z0-9][a-z0-9-]{1,40}$')


class ManifestError(ValueError):
    pass


def version_tuple(text):
    """'v1.2.3' -> (1, 2, 3); anything unreadable counts as 0."""
    parts = re.findall(r'\d+', str(text).split('-')[0])[:3]
    return tuple(int(p) for p in parts) + (0,) * (3 - len(parts))


def _strings(value, what):
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ManifestError(f'"{what}" must be a list of text values')
    return value


def _deps(value):
    """{"debian": [...], "arch": [...], "fedora": [...], "suse": [...]}; other keys are ignored."""
    from .deps import FAMILIES, safe_name
    if not isinstance(value, dict):
        raise ManifestError('"deps" must be an object')
    out = {}
    for family in sorted(set(FAMILIES.values()) & set(value)):
        names = _strings(value[family], f'deps.{family}')
        if len(names) > 30 or not all(safe_name(n) for n in names):
            raise ManifestError(f'"deps.{family}" may only hold plain package names (30 at most)')
        out[family] = names
    return out


def parse(data, folder, app_version=None):
    """Validated dict with every key present. `folder` is where the plugin's files are."""
    if not isinstance(data, dict):
        raise ManifestError('plugin.json must hold one object')
    if data.get('api') != API:
        raise ManifestError(f'needs plugin API {data.get("api")!r}; this Hive Manager has API {API}')
    out = {}
    for key in ('id', 'name', 'version'):
        value = data.get(key)
        if not isinstance(value, str) or not value.strip():
            raise ManifestError(f'"{key}" is missing')
        out[key] = value.strip()
    if not ID_RE.match(out['id']):
        raise ManifestError('"id" may only use a-z, 0-9 and "-" (2 to 41 characters)')
    for key in ('description', 'author', 'license', 'homepage', 'min_app'):
        out[key] = str(data.get(key, '') or '')
    if app_version and out['min_app'] and version_tuple(out['min_app']) > version_tuple(app_version):
        raise ManifestError(f'needs Hive Manager {out["min_app"]} or newer')
    out['runtime'] = data.get('runtime', 'window')
    if out['runtime'] not in RUNTIMES:
        raise ManifestError(f'"runtime" must be one of: {", ".join(RUNTIMES)}')
    out['entry'] = out['command'] = ''
    if out['runtime'] == 'command':
        out['command'] = str(data.get('command', ''))
        try:
            ok = bool(shlex.split(out['command']))
        except ValueError:
            ok = False
        if not ok:
            raise ManifestError('"command" is missing or has an unclosed quote')
    else:
        entry = str(data.get('entry', 'main.py'))
        if os.path.basename(entry) != entry or not entry.endswith('.py'):
            raise ManifestError('"entry" must be a .py file in the plugin folder')
        if not os.path.isfile(os.path.join(folder, entry)):
            raise ManifestError(f'"{entry}" is not in the plugin folder')
        out['entry'] = entry
    opens = data.get('opens', {})
    if not isinstance(opens, dict):
        raise ManifestError('"opens" must be an object')
    out['extensions'] = [e.lower().lstrip('.') for e in _strings(opens.get('extensions', []), 'opens.extensions')]
    requires = data.get('requires', {})
    if not isinstance(requires, dict):
        raise ManifestError('"requires" must be an object')
    out['commands'] = _strings(requires.get('commands', []), 'requires.commands')
    out['modules'] = _strings(requires.get('modules', []), 'requires.modules')
    out['deps'] = _deps(data.get('deps', {}))
    out['folder'] = folder
    return out


def load(folder, app_version=None):
    try:
        with open(os.path.join(folder, 'plugin.json'), encoding='utf-8') as handle:
            data = json.load(handle)
    except OSError:
        raise ManifestError('no readable plugin.json')
    except ValueError as exc:
        raise ManifestError(f'plugin.json is not valid JSON: {exc}')
    return parse(data, folder, app_version)
