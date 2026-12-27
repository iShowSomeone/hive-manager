# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Custom actions: your own commands in the right-click menu, defined in ~/.config/hive-manager/actions.json
#   [{"name": "Open in VS Code", "command": "code %F", "requires": "code", "when": "any",
#     "patterns": ["*.py"], "min": 1, "max": 0, "terminal": false}]
# %f = first selected path, %F = all selected paths (separate arguments), %d = current folder, %n = first name, %% = a percent
# sign. The command is split like a shell would but NEVER run through a shell, so file names cannot inject commands.

import fnmatch
import json
import os
import shlex
import shutil

from .config import config_dir

EXAMPLE = [
    {'name': 'Open in VS Code', 'command': 'code %F', 'requires': 'code', 'when': 'any'},
    {'name': 'Compare with Meld', 'command': 'meld %F', 'requires': 'meld', 'when': 'any', 'min': 2, 'max': 2},
    {'name': 'Print', 'command': 'lp %F', 'requires': 'lp', 'when': 'files'},
    {'name': 'Run in terminal', 'command': 'python3 %f', 'when': 'files', 'patterns': ['*.py'], 'terminal': True, 'max': 1},
]


def actions_path():
    return os.path.join(config_dir(), 'actions.json')


def ensure_example():
    """Create actions.json with examples when it does not exist. -> path."""
    path = actions_path()
    if not os.path.exists(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as handle:
            json.dump(EXAMPLE, handle, indent=2)
    return path


def load(path=None):
    """Validated list of action dicts (bad entries are ignored)."""
    try:
        with open(path or actions_path(), encoding='utf-8') as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return []
    out = []
    for item in data if isinstance(data, list) else []:
        if isinstance(item, dict) and isinstance(item.get('name'), str) and isinstance(item.get('command'), str) and item['name'].strip():
            out.append(item)
    return out


def applicable(action, entries, which=shutil.which):
    """Whether `action` should show for the selected `entries` (objects with .path and .is_dir)."""
    count = len(entries)
    low = int(action.get('min', 1) or 0)
    high = int(action.get('max', 0) or 0)
    if count < low or (high and count > high):
        return False
    when = action.get('when', 'any')
    if when == 'files' and any(e.is_dir for e in entries):
        return False
    if when == 'folders' and not all(e.is_dir for e in entries):
        return False
    requires = action.get('requires')
    if requires and not which(requires):
        return False
    patterns = action.get('patterns')
    if patterns and not all(any(fnmatch.fnmatch(os.path.basename(e.path).lower(), p.lower()) for p in patterns) for e in entries):
        return False
    return True


def build_argv(action, paths, cwd):
    """Substitute the placeholders -> argv list (no shell)."""
    try:
        template = shlex.split(action['command'])
    except ValueError as exc:
        raise ValueError(f'bad command: {exc}')
    first = paths[0] if paths else ''
    argv = []
    for token in template:
        if token == '%F':
            argv.extend(paths)
            continue
        out, i = '', 0
        while i < len(token):
            if token[i] == '%' and i + 1 < len(token):
                code = token[i + 1]
                if code == '%':
                    out += '%'
                elif code == 'f':
                    out += first
                elif code == 'd':
                    out += cwd
                elif code == 'n':
                    out += os.path.basename(first)
                elif code == 'F':
                    out += ' '.join(paths)
                else:
                    out += '%' + code
                i += 2
            else:
                out += token[i]
                i += 1
        argv.append(out)
    if not argv:
        raise ValueError('empty command')
    return argv
