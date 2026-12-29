# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# "Open with" support (GIO app infos) and "open a terminal here" for whatever terminal emulator the system has.

import os
import shutil

from gi.repository import Gio, GLib

# terminal -> arguments that make it start in a directory ({} is replaced with the path); () = inherits the working directory
TERMINALS = [
    ('kitty', ['--directory', '{}']), ('alacritty', ['--working-directory', '{}']), ('foot', ['--working-directory={}']),
    ('wezterm', ['start', '--cwd', '{}']), ('ptyxis', ['--working-directory={}']), ('kgx', ['--working-directory={}']),
    ('gnome-terminal', ['--working-directory={}']), ('konsole', ['--workdir', '{}']),
    ('xfce4-terminal', ['--working-directory={}']), ('tilix', ['--working-directory={}']),
    ('terminator', ['--working-directory={}']), ('lxterminal', ['--working-directory={}']),
    ('x-terminal-emulator', []), ('xterm', []),
]


_DESKTOP_FIRST = {'gnome': ('ptyxis', 'kgx', 'gnome-terminal'), 'kde': ('konsole',), 'xfce': ('xfce4-terminal',), 'lxqt': ('qterminal',),
                  'lxde': ('lxterminal',), 'cosmic': ('cosmic-term',), 'budgie': ('gnome-terminal', 'tilix'), 'cinnamon': ('gnome-terminal',),
                  'mate': ('mate-terminal', 'gnome-terminal'), 'pantheon': ('io.elementary.terminal',)}


def TERMINALS_BY_DESKTOP(env=None):  # noqa: N802  (kept next to TERMINALS)
    """TERMINALS with the current desktop's own terminal first (GNOME: Ptyxis / Console / Terminal; KDE: Konsole ...)."""
    env = os.environ if env is None else env
    desktop = (env.get('XDG_CURRENT_DESKTOP') or '').lower()
    first = []
    for key, names in _DESKTOP_FIRST.items():
        if key in desktop:
            first = list(names)
            break
    table = dict(TERMINALS)
    extra = {'qterminal': ['--workdir', '{}'], 'mate-terminal': ['--working-directory={}'], 'cosmic-term': [],
             'io.elementary.terminal': ['--working-directory={}']}
    ordered = [(name, table.get(name) if name in table else extra.get(name, [])) for name in first]
    return ordered + [(exe, args) for exe, args in TERMINALS if exe not in first]


def _flags_for(exe):
    """Start-in-directory arguments for a terminal executable (looked up by its real name, so wrappers resolve)."""
    name = os.path.basename(exe)
    if name in dict(TERMINALS):
        return dict(TERMINALS)[name]
    real = os.path.basename(os.path.realpath(shutil.which(exe) or exe))
    for known, args in TERMINALS:
        if real == known or real.startswith(known):
            return args
    return []


# Some launchers cannot be trusted to start where they are told. Ptyxis (GNOME's terminal) ignores --working-directory when none of its
# windows is open, and opens in the folder of the LAST CLOSED terminal; xdg-terminal-exec may hand over to it. For these the new
# terminal is given a command that changes into the folder itself, which no terminal setting or saved session can override.
_SHELL_THERE = ['sh', '-c', 'cd -- "$1" && exec "${SHELL:-/bin/sh}"', 'sh']
_RUN_THERE = ['sh', '-c', 'cd -- "$1" && shift && exec "$@"', 'sh']


def _needs_cd(words):
    """-> 'ptyxis', 'xdg' or '' for the terminal command `words` (already ending in a command of its own: '')."""
    if any(w in ('--', '-x', '-e', '--execute') for w in words[1:]):
        return ''
    name = os.path.basename(words[0])
    if name == 'x-terminal-emulator':                    # a link to the distribution's choice
        name = os.path.basename(os.path.realpath(shutil.which(words[0]) or words[0]))
    if name.startswith('ptyxis'):
        return 'ptyxis'
    return 'xdg' if name == 'xdg-terminal-exec' else ''


def _start_in(words, directory, command=None):
    """The argv that runs `words` (a terminal) in `directory`, with a shell or with `command`."""
    kind = _needs_cd(words)
    if not kind:
        return words + ['-e'] + command if command else words
    if kind == 'ptyxis':
        words = [w for w in words if not w.startswith('--working-directory')]
        if '--tab' not in words and '--new-window' not in words:
            words = words + ['--new-window']
        words = words + ['--']
    inner = _RUN_THERE + [directory] + command if command else _SHELL_THERE + [directory]
    return words + inner


def system_default_terminal():
    """The terminal chosen in GNOME's 'default applications' (gsettings), or None."""
    try:
        source = Gio.SettingsSchemaSource.get_default()
        if source is None or source.lookup('org.gnome.desktop.default-applications.terminal', True) is None:
            return None
        return Gio.Settings.new('org.gnome.desktop.default-applications.terminal').get_string('exec') or None
    except Exception:
        return None


def terminal_candidates(directory, custom='', env=None, which=shutil.which, default_terminal=system_default_terminal):
    """Every terminal command worth trying, best first: the user's setting, $TERMINAL, the desktop default, then what is installed."""
    env = os.environ if env is None else env
    found = []

    def add(argv):
        argv = _start_in(argv, directory) if argv else argv
        if argv and argv not in found:
            found.append(argv)

    def with_dir(words):
        if not words or not which(words[0]):
            return None
        if '{}' in ' '.join(words):
            return [w.replace('{}', directory) for w in words]
        return words + [a.replace('{}', directory) for a in _flags_for(words[0])]

    add(with_dir((custom or '').split()))
    add(with_dir((env.get('TERMINAL') or '').split()))
    desktop = default_terminal()
    if desktop:
        add(with_dir(desktop.split()))
    # A terminal we can TELL where to start comes before the generic launchers: xdg-terminal-exec / x-terminal-emulator only inherit the
    # working directory, and a terminal that runs as a service (Ptyxis, GNOME Console, GNOME Terminal) ignores it when an instance is
    # already running, so those sometimes opened in the home folder wherever you were.
    for exe, args in TERMINALS_BY_DESKTOP(env):
        if which(exe):
            add([exe] + [a.replace('{}', directory) for a in args])
    if which('xdg-terminal-exec'):
        add(['xdg-terminal-exec'])             # last resorts: they start in the working directory, which open_terminal() sets
    if which('x-terminal-emulator'):
        add(['x-terminal-emulator'] + [a.replace('{}', directory) for a in _flags_for('x-terminal-emulator')])
    return found


def terminal_command(directory, env=None, which=shutil.which, command=None):
    """-> argv list for a terminal opened in `directory` (running `command` when given), or None when there is no terminal."""
    found = terminal_candidates(directory, '', env, which, default_terminal=lambda: None)
    if not found:
        return None
    if not command:
        return found[0]
    words = found[0]
    if words[-len(_SHELL_THERE) - 1:-1] == _SHELL_THERE:          # swap the shell for the command
        return words[:-len(_SHELL_THERE) - 1] + _RUN_THERE + [directory] + command
    return words + ['-e'] + command


def open_terminal(directory, custom='', on_error=None):
    """Open a terminal in `directory`; if one fails to start, the next candidate is tried. -> (ok, error message).

    on_error(message) is called later when every candidate failed after having been started."""
    candidates = terminal_candidates(directory, custom)
    if not candidates:
        return False, 'No terminal emulator found (set one under Preferences > Behaviour, or set $TERMINAL)'

    def attempt(index):
        argv = candidates[index]
        try:
            launcher = Gio.SubprocessLauncher.new(Gio.SubprocessFlags.STDOUT_SILENCE | Gio.SubprocessFlags.STDERR_PIPE)
            launcher.set_cwd(directory)
            launcher.setenv('PWD', directory, True)
            proc = launcher.spawnv(argv)
        except GLib.Error as error:
            return fail(index, error.message)

        def finished(source, result):
            try:
                _ok, _out, err = source.communicate_utf8_finish(result)
            except GLib.Error:
                return
            if source.get_if_exited() and source.get_exit_status() not in (0,) and not source.get_if_signaled():
                fail(index, f'{argv[0]}: {(err or "").strip() or "exit code " + str(source.get_exit_status())}')
        proc.communicate_utf8_async(None, None, finished)
        return True, ''

    def fail(index, message):
        if index + 1 < len(candidates):
            return attempt(index + 1)
        if on_error is not None:
            on_error(message)
        return False, message
    return attempt(0)


def apps_for(content_type, limit=4):
    """Applications able to open `content_type`: (default or None, [others up to limit])."""
    if not content_type:
        return None, []
    default = Gio.AppInfo.get_default_for_type(content_type, False)
    others = []
    for app in Gio.AppInfo.get_all_for_type(content_type):
        if default is not None and app.get_id() == default.get_id():
            continue
        if app.should_show():
            others.append(app)
    return default, others[:limit]


_FILE_MANAGERS = ('nautilus', 'dolphin', 'thunar', 'nemo.desktop', 'caja', 'pcmanfm', 'hivemanager', 'hive-manager')


def is_file_manager(app):
    """A file manager registered as the handler of a type (GNOME makes Nautilus the default for .zip)."""
    ident = (app.get_id() or '').lower()
    if any(name in ident for name in _FILE_MANAGERS):
        return True
    categories = getattr(app, 'get_categories', lambda: '')() or ''
    return 'FileManager' in categories.split(';')


def all_apps():
    return sorted((a for a in Gio.AppInfo.get_all() if a.should_show()), key=lambda a: a.get_name().casefold())


def launch(app, paths, context=None):
    """Launch `app` on files. -> (ok, error message)."""
    try:
        app.launch([Gio.File.new_for_path(p) for p in paths], context)
        return True, ''
    except GLib.Error as error:
        return False, error.message
