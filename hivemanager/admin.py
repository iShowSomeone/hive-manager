# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Administrator access. GVFS's admin:/// has no local folder unless gvfs-fuse runs, and this app browses with ordinary file
# paths, so "Open as Administrator" starts a second Hive Manager window as root through polkit (pkexec) - the same approach
# Thunar and PCManFM use. The root window reads the user's look from their config folder but never writes it
# (--no-save), runs without a session bus (GSETTINGS_BACKEND=memory) and is clearly marked: red top line and status bar.

import os
import shutil
import sys

# what the root process needs to reach the user's display (pkexec starts with an empty environment)
FORWARD = ('DISPLAY', 'XAUTHORITY', 'WAYLAND_DISPLAY', 'XDG_RUNTIME_DIR', 'XDG_SESSION_TYPE', 'GDK_BACKEND', 'LANG', 'LANGUAGE',
           'LC_ALL', 'GTK_THEME', 'GDK_SCALE', 'GDK_DPI_SCALE')


def is_root():
    return hasattr(os, 'geteuid') and os.geteuid() == 0


def in_flatpak():
    return os.path.exists('/.flatpak-info')


def available():
    """True when an administrator window can be started from here."""
    if is_root() or in_flatpak():
        return False
    return bool(shutil.which('pkexec'))


def script_path():
    return os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), 'hive-manager.py')


def build_command(path, env=None, python=None, script=None, config_home=None):
    """The argv that starts an administrator window at `path` (pure, so it can be tested)."""
    env = os.environ if env is None else env
    assignments = [f'{key}={env[key]}' for key in FORWARD if env.get(key)]
    if config_home:
        assignments.append(f'XDG_CONFIG_HOME={config_home}')
    assignments += ['GSETTINGS_BACKEND=memory', 'HIVE_ADMIN=1']
    return ['pkexec', 'env', *assignments, python or sys.executable, script or script_path(), '--no-save', path or '/']


def launch(path, done):
    """Start the administrator window. done(ok: bool, message: str) is called when pkexec finishes (or could not start)."""
    from gi.repository import Gio, GLib
    argv = build_command(path, config_home=GLib.get_user_config_dir())
    try:
        process = Gio.Subprocess.new(argv, Gio.SubprocessFlags.NONE)
    except GLib.Error as error:
        done(False, error.message)
        return

    def finished(source, result):
        try:
            source.wait_finish(result)
        except GLib.Error as error:
            done(False, error.message)
            return
        status = source.get_exit_status() if source.get_if_exited() else -1
        if status == 0:
            done(True, '')
        elif status in (126, 127):
            done(False, 'Authentication was cancelled or refused')
        else:
            done(False, f'The administrator window stopped (exit code {status}); see the terminal for details')
    process.wait_async(None, finished)
