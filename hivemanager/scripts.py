# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Scripts menu (like Nautilus): executable files in ~/.config/hive-manager/scripts (and Nautilus' own
# ~/.local/share/nautilus/scripts) appear in the context menu and get the selection as arguments + environment variables.
# list_scripts() and build_env() are pure; run_script() starts the process detached and reports a failure through a callback.

import os
import subprocess
import threading

MAX_SCRIPTS = 12


def script_dirs(env=None):
    env = os.environ if env is None else env
    config = env.get('XDG_CONFIG_HOME') or os.path.join(os.path.expanduser('~'), '.config')
    data = env.get('XDG_DATA_HOME') or os.path.join(os.path.expanduser('~'), '.local', 'share')
    return [os.path.join(config, 'hive-manager', 'scripts'), os.path.join(data, 'nautilus', 'scripts')]


def list_scripts(dirs=None):
    """[(display name, path)] of executable regular files (one level deep, sorted, duplicates by name skipped)."""
    found, seen = [], set()
    for folder in (dirs if dirs is not None else script_dirs()):
        try:
            names = sorted(os.listdir(folder), key=str.casefold)
        except OSError:
            continue
        for name in names:
            path = os.path.join(folder, name)
            if name.startswith('.') or name in seen or not os.path.isfile(path) or not os.access(path, os.X_OK):
                continue
            seen.add(name)
            found.append((os.path.splitext(name)[0] or name, path))
    return found[:MAX_SCRIPTS]


def build_env(selected_paths, current_dir, base=None):
    env = dict(os.environ if base is None else base)
    paths = [p for p in selected_paths if p]
    env['NAUTILUS_SCRIPT_SELECTED_FILE_PATHS'] = ''.join(p + '\n' for p in paths)
    env['HIVE_SCRIPT_SELECTED_FILE_PATHS'] = env['NAUTILUS_SCRIPT_SELECTED_FILE_PATHS']
    env['NAUTILUS_SCRIPT_CURRENT_URI'] = 'file://' + (current_dir or '')
    env['HIVE_SCRIPT_CURRENT_DIR'] = current_dir or ''
    return env


def run_script(path, selected_paths, current_dir, on_error=None):
    """Run `path` with the selection as arguments, in the current folder. Never blocks; on_error(message) from a worker thread."""
    cwd = current_dir if current_dir and os.path.isdir(current_dir) else os.path.expanduser('~')
    try:
        process = subprocess.Popen([path] + [p for p in selected_paths if p], cwd=cwd, env=build_env(selected_paths, current_dir),
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, start_new_session=True)
    except OSError as exc:
        if on_error:
            on_error(str(exc))
        return False

    def wait():
        error = process.stderr.read().decode('utf-8', 'replace').strip()
        code = process.wait()
        if code != 0 and on_error:
            on_error((error.splitlines() or [f'exit code {code}'])[-1])
    threading.Thread(target=wait, daemon=True).start()
    return True
