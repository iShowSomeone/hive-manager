# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The command line of `hive-manager`: the option parser and the terminal commands (the ones that print something, change the
# settings or talk to a running Hive Manager and exit without opening a window). Nothing here needs GTK or a display, so
# `hive-manager --doctor` works exactly when a start fails. hive-manager.py runs run_tools() before it imports GTK.

import argparse
import json
import os
import sys
import time

from . import __version__

OPTION_LISTS = ('presets', 'themes', 'shapes', 'layouts', 'views', 'sort-keys', 'renderers', 'styles', 'hovers', 'patterns',
                'open-animations', 'border-styles', 'border-modes', 'options')
SHELLS = ('bash', 'zsh', 'fish')
_TRUE = ('1', 'true', 'yes', 'on')
_FALSE = ('0', 'false', 'no', 'off')


# ============================================================================ the parser
def build_parser():
    from .presets import PRESETS
    from .themes import (BACKDROP_PATTERNS, BORDER_MODES, BORDER_STYLES, HOVER_EFFECTS, LAYOUTS, OPEN_ANIMS, RENDERERS, SHAPES,
                         SORT_KEYS, THEMES, TILE_STYLES, VIEW_MODES)
    parser = argparse.ArgumentParser(
        prog='hive-manager', description='A honeycomb file manager.',
        epilog='Examples:  hive-manager ~/Pictures --view grid --sort date --reverse   |   hive-manager --select ~/Documents/report.pdf   |   '
               'hive-manager --set view_mode=grid   |   hive-manager --doctor   |   hive-manager --list options')
    parser.add_argument('path', nargs='?', default=None, help='folder to open (default: your home folder)')

    start = parser.add_argument_group('how it starts')
    start.add_argument('--new-window', action='store_true', help='always open a new window for the folder')
    start.add_argument('--view', dest='view_mode', choices=VIEW_MODES, help='start in this view: list, grid, columns or hive')
    start.add_argument('--sort', dest='sort_key', choices=SORT_KEYS, help='sort by name, size, date or type')
    start.add_argument('--reverse', dest='sort_desc', action='store_true', default=None, help='sort descending (with --sort)')
    start.add_argument('--show-hidden', action='store_true', default=None, help='show dotfiles (Ctrl+H toggles)')
    start.add_argument('-o', '--option', action='append', default=[], metavar='KEY=VALUE',
                       help='set any option for THIS run only (repeatable; see --list options). Nothing is saved.')
    start.add_argument('--no-restore', action='store_true', help='do not reopen the tabs of the last session')
    start.add_argument('--maximized', action='store_true', help='open the window maximized')
    start.add_argument('--fullscreen', action='store_true', help='open the window fullscreen')
    start.add_argument('--no-save', action='store_true', help='do not write the config file (used by --bench / --selftest)')
    start.add_argument('--show-items', '--select', nargs='+', metavar='PATH',
                       help='open the folder of each item and select it (--select is the short name)')
    start.add_argument('--show-folders', nargs='+', metavar='PATH', help='open each folder in its own window')
    start.add_argument('--show-properties', nargs='+', metavar='PATH', help='show the Properties window of the items')

    look = parser.add_argument_group('look (for this run; --set makes them permanent)')
    look.add_argument('--preset', choices=sorted(PRESETS), help='start with a look preset (replaces your saved look)')
    look.add_argument('--theme', choices=sorted(THEMES))
    look.add_argument('--shape', choices=SHAPES)
    look.add_argument('--layout', choices=LAYOUTS)
    look.add_argument('--style', dest='tile_style', choices=TILE_STYLES)
    look.add_argument('--hover', dest='hover_effect', choices=HOVER_EFFECTS)
    look.add_argument('--border-style', choices=BORDER_STYLES)
    look.add_argument('--border-mode', choices=BORDER_MODES)
    look.add_argument('--pattern', choices=BACKDROP_PATTERNS)
    look.add_argument('--open-anim', choices=OPEN_ANIMS)
    look.add_argument('--renderer', choices=RENDERERS, help='gpu (default) or cairo')
    look.add_argument('--tile-size', type=float, help='0.6 - 1.5')
    look.add_argument('--min-scale', type=float, help='fisheye edge scale 0.12 - 1')

    info = parser.add_argument_group('information (print and exit, no window)')
    info.add_argument('--list', dest='list_what', choices=OPTION_LISTS, metavar='WHAT',
                      help='list what can be chosen: ' + ', '.join(OPTION_LISTS))
    info.add_argument('--list-presets', action='store_true', help='same as --list presets')
    info.add_argument('--doctor', action='store_true', help='check this system: Python, GTK, helper programs, settings, cloud tools, Flatpak')
    info.add_argument('--config-path', action='store_true', help='print where the settings file is')
    info.add_argument('--config-show', nargs='?', const='*', metavar='KEY', help='print the effective settings (or one of them)')
    info.add_argument('--cloud-list', action='store_true', help='list your cloud accounts and whether they are connected')
    info.add_argument('--is-running', action='store_true', help='exit with 0 when a Hive Manager window is open, 1 when not')
    info.add_argument('--json', action='store_true', help='print --list, --doctor, --config-show and --cloud-list as JSON')
    info.add_argument('--completion', choices=SHELLS, metavar='SHELL', help='print a tab-completion script: ' + ', '.join(SHELLS))
    info.add_argument('--version', action='version', version=f'Hive Manager {__version__}')

    act = parser.add_argument_group('settings and control (print/act and exit, no window)')
    act.add_argument('--set', action='append', default=[], metavar='KEY=VALUE', help='change a setting for good (repeatable)')
    act.add_argument('--unset', action='append', default=[], metavar='KEY', help='put a setting back to its default (repeatable)')
    act.add_argument('--backup-settings', nargs='?', const='', metavar='FILE', help='copy the settings to FILE (default: a dated file here)')
    act.add_argument('--restore-settings', metavar='FILE', help='replace the settings by the ones in FILE (the current ones are kept aside)')
    act.add_argument('--reset-settings', action='store_true', help='forget all settings and presets (the old file is kept aside)')
    act.add_argument('-y', '--yes', action='store_true', help='do not ask for confirmation')
    act.add_argument('--cloud-connect', metavar='NAME', help='connect a cloud account (by name) and leave it connected')
    act.add_argument('--cloud-disconnect', metavar='NAME', help='disconnect a cloud account by name, or "all"')
    act.add_argument('--quit', action='store_true', help='close the running Hive Manager')

    tech = parser.add_argument_group('technical')
    tech.add_argument('--bench', action='store_true', help='measure frame times (gpu vs cairo) while panning, print, and exit')
    tech.add_argument('--seconds', type=float, default=5.0, help='seconds per renderer for --bench (default 5)')
    tech.add_argument('--selftest', action='store_true', help='exercise the app for a few seconds, print a report and exit')
    tech.add_argument('--portal-backend', action='store_true', help='run as the system file chooser backend (GTK-free; started by D-Bus activation; see install.sh --file-chooser)')
    tech.add_argument('--file-manager-service', action='store_true', help='answer "Show in folder" calls (GTK-free; started by D-Bus activation; see install.sh --show-in-folder)')
    tech.add_argument('--chooser-request', action='store_true', help='(internal) show the Open / Save request given as JSON on stdin and print the answer as one JSON line')
    return parser


def parse_args(argv):
    return build_parser().parse_args(argv)


# ============================================================================ helpers
def _emit(out, value, as_json, text=None):
    if as_json:
        out.write(json.dumps(value, indent=2, ensure_ascii=False) + '\n')
    else:
        out.write((text if text is not None else str(value)) + '\n')


def coerce(key, text):
    """The text typed after KEY= as the type the option has. -> (value, error or '')."""
    from .themes import DEFAULT_OPTIONS
    if key not in DEFAULT_OPTIONS:
        return None, f'unknown option "{key}" (see: hive-manager --list options)'
    default = DEFAULT_OPTIONS[key]
    try:
        if isinstance(default, bool):
            lowered = str(text).strip().lower()
            if lowered in _TRUE:
                return True, ''
            if lowered in _FALSE:
                return False, ''
            return None, f'"{key}" is on/off: use true or false'
        if isinstance(default, int):
            return int(float(text)), ''
        if isinstance(default, float):
            return float(text), ''
    except ValueError:
        return None, f'"{key}" needs a number, not "{text}"'
    return str(text), ''


def parse_pairs(pairs):
    """['sort_key=size', 'view_mode=grid'] -> ({key: validated value}, [error messages])."""
    from . import config
    values, errors = {}, []
    for pair in pairs or []:
        key, sep, text = str(pair).partition('=')
        key = key.strip()
        if not sep:
            errors.append(f'"{pair}": write it as KEY=VALUE')
            continue
        value, error = coerce(key, text)
        if error:
            errors.append(error)
            continue
        clean = config.sanitize({key: value})
        if key not in clean:
            choices = config.CHOICES.get(key)
            errors.append(f'"{text}" is not a valid value for {key}' + (f' (choose from: {", ".join(map(str, choices))})' if choices else ''))
            continue
        values[key] = clean[key]
    return values, errors


def _stamp():
    return time.strftime('%Y%m%d-%H%M%S')


def _running():
    """True when a Hive Manager window answers on the session bus."""
    from . import single
    return single.forward('ping', [], '', timeout_ms=1500)


# ============================================================================ commands
def option_table():
    from . import config
    from .themes import DEFAULT_OPTIONS
    rows = []
    for key, default in DEFAULT_OPTIONS.items():
        rows.append({'key': key, 'type': type(default).__name__, 'default': default, 'choices': list(config.CHOICES.get(key, []))})
    return rows


def list_what(what, out, as_json):
    from .presets import PRESETS
    from . import themes
    if what == 'presets':
        rows = [{'id': pid, 'label': label} for pid, (label, _v) in PRESETS.items()]
        _emit(out, rows, as_json, '\n'.join(f'{r["id"]:10} {r["label"]}' for r in rows))
    elif what == 'options':
        rows = option_table()
        if as_json:
            _emit(out, rows, True)
        else:
            for row in rows:
                choices = f'   [{" | ".join(map(str, row["choices"]))}]' if row['choices'] else ''
                out.write(f'{row["key"]:28} {row["type"]:6} default {row["default"]!r}{choices}\n')
    else:
        source = {'themes': sorted(themes.THEMES), 'shapes': themes.SHAPES, 'layouts': themes.LAYOUTS, 'views': themes.VIEW_MODES,
                  'sort-keys': themes.SORT_KEYS, 'renderers': themes.RENDERERS, 'styles': themes.TILE_STYLES,
                  'hovers': themes.HOVER_EFFECTS, 'patterns': themes.BACKDROP_PATTERNS, 'open-animations': themes.OPEN_ANIMS,
                  'border-styles': themes.BORDER_STYLES, 'border-modes': themes.BORDER_MODES}[what]
        _emit(out, list(source), as_json, '\n'.join(source))
    return 0


def config_show(key, out, err, as_json):
    from . import config
    loaded = config.load()
    options = loaded['options']
    if key and key != '*':
        if key not in options:
            err.write(f'hive-manager: unknown option "{key}" (see: hive-manager --list options)\n')
            return 2
        _emit(out, options[key], as_json, str(options[key]))
        return 0
    if as_json:
        _emit(out, options, True)
    else:
        for name in sorted(options):
            out.write(f'{name} = {options[name]}\n')
    return 0


def _save_options(loaded, saved_options, err):
    from . import config
    done = config.save(saved_options, loaded['preset'], loaded['custom_presets'], loaded['window'], loaded['last_folder'],
                       loaded['folder_prefs'], loaded['session'])
    if not done:
        err.write('hive-manager: the settings file could not be written (it may be unreadable or read-only); nothing was changed\n')
    return done


def settings_change(args, out, err):
    """--set / --unset"""
    from . import config
    from .themes import DEFAULT_OPTIONS
    values, errors = parse_pairs(args.set)
    for key in args.unset:
        if key not in DEFAULT_OPTIONS:
            errors.append(f'unknown option "{key}" (see: hive-manager --list options)')
    if errors:
        for message in errors:
            err.write(f'hive-manager: {message}\n')
        return 2
    loaded = config.load()
    saved = dict(loaded['saved_options'])
    for key in args.unset:
        saved.pop(key, None)
    saved.update(values)
    if not _save_options(loaded, saved, err):
        return 1
    for key, value in values.items():
        out.write(f'{key} = {value}\n')
    for key in args.unset:
        out.write(f'{key}: back to the default ({DEFAULT_OPTIONS[key]!r})\n')
    if _running():
        out.write('Note: Hive Manager is open. It keeps its own copy of the settings and saves it again: close it first, or '
                  'use Preferences, for the change to stick.\n')
    return 0


def _read_settings_text(path):
    try:
        with open(path, encoding='utf-8') as handle:
            return handle.read()
    except OSError:
        return None


def backup_settings(target, out, err):
    from . import atomicio, config
    path = config.config_path()
    data, state = config._read_file(path)
    if state != 'ok':
        err.write(f'hive-manager: there are no readable settings to back up ({state}): {path}\n')
        return 1
    target = target or f'hive-manager-settings-{_stamp()}.json'
    atomicio.write_text(os.path.abspath(target), json.dumps(data, indent=2, sort_keys=True))
    out.write(f'Settings copied to {os.path.abspath(target)}\n')
    return 0


def restore_settings(source, out, err):
    from . import atomicio, config
    data, state = config._read_file(source)
    if state != 'ok' or not isinstance(data.get('options', {}), dict) or 'options' not in data:
        err.write(f'hive-manager: {source} is not a Hive Manager settings file ({state})\n')
        return 1
    path = config.config_path()
    current = _read_settings_text(path)
    if current is not None:
        keep = f'{path}.before-restore-{_stamp()}'
        atomicio.write_text(keep, current)
        out.write(f'The current settings were kept as {keep}\n')
    atomicio.write_text(path, json.dumps(data, indent=2, sort_keys=True))
    config._blocked.pop(path, None)
    out.write(f'Settings restored from {source}\n')
    if _running():
        out.write('Note: Hive Manager is open: close and reopen it so it reads them (it would save its own copy over them).\n')
    return 0


def reset_settings(assume_yes, out, err, stdin=None):
    from . import atomicio, config
    path = config.config_path()
    current = _read_settings_text(path)
    if current is None:
        out.write('There are no settings to reset.\n')
        return 0
    if not assume_yes:
        stdin = stdin or sys.stdin
        out.write(f'This forgets ALL your Hive Manager settings, presets and window layout ({path}).\nThe old file is kept next to it. Type yes to continue: ')
        out.flush()
        if (stdin.readline() or '').strip().lower() != 'yes':
            out.write('Nothing changed.\n')
            return 1
    keep = f'{path}.reset-{_stamp()}'
    atomicio.write_text(keep, current)
    os.remove(path)
    config._blocked.pop(path, None)
    out.write(f'Settings reset. The old file is kept as {keep}  (restore with: hive-manager --restore-settings "{keep}")\n')
    return 0


# ---- doctor
def _tool(name):
    import shutil
    return shutil.which(name) or ''


def doctor_report():
    """-> list of (status, name, detail); status is ok, warn or info. Needs no GTK."""
    import platform
    rows = []

    def add(status, name, detail):
        rows.append((status, name, detail))
    add('ok', 'hive-manager', f'{__version__}  ({os.path.dirname(os.path.dirname(os.path.abspath(__file__)))})')
    version = sys.version_info
    add('ok' if version >= (3, 8) else 'warn', 'python', f'{platform.python_version()}  ({sys.executable})' + ('' if version >= (3, 8) else '  needs 3.8 or newer'))
    session = os.environ.get('XDG_SESSION_TYPE') or ('wayland' if os.environ.get('WAYLAND_DISPLAY') else 'x11' if os.environ.get('DISPLAY') else 'none')
    add('ok' if session != 'none' else 'warn', 'session', f'{session}, desktop: {os.environ.get("XDG_CURRENT_DESKTOP") or "unknown"}'
        + ('' if session != 'none' else '  (no display: windows cannot open)'))
    try:
        import gi
        add('ok', 'PyGObject', gi.__version__ if hasattr(gi, '__version__') else 'present')
        try:
            gi.require_version('Gtk', '4.0')
            from gi.repository import Gtk
            add('ok', 'GTK 4', f'{Gtk.get_major_version()}.{Gtk.get_minor_version()}.{Gtk.get_micro_version()}')
        except (ValueError, ImportError) as exc:
            add('warn', 'GTK 4', f'not available: {exc}')
    except ImportError:
        add('warn', 'PyGObject', 'not installed (python3-gi / python3-gobject)')
    try:
        import cairo
        add('ok', 'pycairo', getattr(cairo, 'version', 'present'))
    except ImportError:
        add('warn', 'pycairo', 'not installed (python3-gi-cairo / python3-cairo)')
    try:
        import PIL
        add('ok', 'Pillow', f'{PIL.__version__}  (photo thumbnails)')
    except ImportError:
        add('info', 'Pillow', 'not installed (optional: photo thumbnails)')
    for name, why, required in (('xdg-open', 'opens files with your applications', True), ('git', 'repository information', False),
                                ('ffmpeg', 'video information', False), ('7z', 'archives', False), ('zstd', 'archives', False),
                                ('pkexec', 'administrator mode', False)):
        path = _tool(name)
        add('ok' if path else ('warn' if required else 'info'), name, path or f'not found ({why})')
    # settings
    from . import config
    path = config.config_path()
    _data, state = config._read_file(path)
    backups = 0
    try:
        backups = len([n for n in os.listdir(config.backups_dir()) if n.startswith('config-')])
    except OSError:
        pass
    add({'ok': 'ok', 'missing': 'info'}.get(state, 'warn'), 'settings', f'{path}  [{state}]  ({backups} daily backups)')
    # cloud
    from .cloud import detect
    if detect.in_flatpak():
        from .cloud import host
        host.configure_from_settings()
        if host.enabled():
            status = host.reachable()
            add('ok' if status.ok else 'warn', 'flatpak', 'Flatpak, Cloud features run on your computer (host mode)'
                + ('' if status.ok else f'  but the sandbox may not start programs there yet: {host.OVERRIDE_COMMAND}'))
        else:
            add('info', 'flatpak', 'Flatpak: Cloud features are off (turn them on in Preferences > Cloud, or: hive-manager --set flatpak_cloud_host=true)')
    rclone = _tool('rclone') or ''
    fuse = _tool('fusermount3') or _tool('fusermount')
    add('ok' if rclone else 'info', 'rclone', rclone or 'not found (needed for cloud accounts; the Cloud page can install it)')
    add('ok' if fuse else 'info', 'fusermount', fuse or 'not found (needed for cloud accounts: install fuse3)')
    add('ok' if os.path.exists('/dev/fuse') else 'info', '/dev/fuse', 'present' if os.path.exists('/dev/fuse') else 'missing (cloud accounts need FUSE)')
    try:
        from .cloud import accounts
        count = len(accounts.load())
        add('info', 'cloud accounts', str(count))
    except Exception as exc:
        add('warn', 'cloud accounts', f'unreadable: {exc!r}')
    try:
        running = _running()
    except Exception:
        running = False
    add('info', 'running', 'a Hive Manager window is open' if running else 'no window is open')
    return rows


def doctor(out, as_json):
    rows = doctor_report()
    if as_json:
        _emit(out, [{'status': s, 'name': n, 'detail': d} for s, n, d in rows], True)
    else:
        out.write('Hive Manager system check\n')
        for status, name, detail in rows:
            out.write(f'  {status:5} {name:16} {detail}\n')
    return 1 if any(s == 'warn' and n in ('python', 'PyGObject', 'GTK 4', 'pycairo', 'xdg-open') for s, n, _d in rows) else 0


# ---- cloud
def _find_account(accounts, name):
    lowered = str(name).strip().lower()
    for account in accounts:
        if account.get('id') == name or str(account.get('name', '')).lower() == lowered:
            return account
    for account in accounts:
        if lowered and lowered in str(account.get('name', '')).lower():
            return account
    return None


def cloud_list(out, as_json):
    from .cloud import accounts, mountinfo
    rows = []
    for account in accounts.load():
        mount = account.get('mount', '')
        rows.append({'name': account.get('name', ''), 'id': account.get('id', ''), 'provider': account.get('provider', ''),
                     'mount': mount, 'connected': bool(mount) and mountinfo.is_mountpoint(mount)})
    if as_json:
        _emit(out, rows, True)
    elif not rows:
        out.write('No cloud accounts. Add one in Preferences > Cloud.\n')
    else:
        for row in rows:
            out.write(f'{row["name"]:24} {row["provider"]:12} {"connected" if row["connected"] else "not connected":14} {row["mount"]}\n')
    return 0


def cloud_action(kind, name, out, err, manager=None, timeout=120):
    """--cloud-connect / --cloud-disconnect. The mount is made by rclone and stays when this command ends: a Hive Manager window
    that opens later adopts it."""
    import threading
    from .cloud import detect, host
    if detect.in_flatpak():
        host.configure_from_settings()
        if not host.enabled():
            err.write('hive-manager: Cloud features are off in this Flatpak. Turn them on in Preferences > Cloud, or run: '
                      'hive-manager --set flatpak_cloud_host=true   (they then run rclone and fusermount on your computer)\n')
            return 1
        status = host.reachable()
        if not status.ok:
            err.write(f'hive-manager: this Flatpak may not start programs on your computer yet. Run once: {host.OVERRIDE_COMMAND}\n')
            return 1
    if manager is None:
        from .cloud import manager as cloud_manager
        manager = cloud_manager.CloudManager()
    accounts = list(manager.accounts)
    targets = accounts if (kind == 'disconnect' and str(name).lower() == 'all') else [_find_account(accounts, name)]
    if not targets or targets[0] is None:
        err.write(f'hive-manager: no cloud account called "{name}" (see: hive-manager --cloud-list)\n')
        return 1
    status = 0
    for account in targets:
        done, box = threading.Event(), []

        def finished(result, box=box, done=done):
            box.append(result)
            done.set()
        started = manager.connect(account['id'], finished) if kind == 'connect' else manager.disconnect(account['id'], finished)
        if not started and not box:
            err.write(f'hive-manager: {account["name"]}: busy or not possible right now\n')
            status = 1
            continue
        if not done.wait(timeout):
            err.write(f'hive-manager: {account["name"]}: no answer after {timeout} s\n')
            status = 1
            continue
        result = box[0]
        if result.ok:
            out.write(f'{account["name"]}: {"connected" if kind == "connect" else "disconnected"}\n')
        else:
            err.write(f'hive-manager: {account["name"]}: {result.message or result.code}\n')
            status = 1
    return status


# ---- completion
def completion(shell):
    parser = build_parser()
    options, with_choices = [], {}
    for action in parser._actions:
        for flag in action.option_strings:
            options.append(flag)
            if action.choices:
                with_choices[flag] = sorted(str(c) for c in action.choices)
    if shell == 'bash':
        cases = '\n'.join(f'        {flag}) COMPREPLY=( $(compgen -W "{" ".join(values)}" -- "$cur") ); return ;;' for flag, values in sorted(with_choices.items()))
        return ('# bash completion for hive-manager: put in ~/.local/share/bash-completion/completions/hive-manager, or run: '
                'eval "$(hive-manager --completion bash)"\n_hive_manager() {\n    local cur prev\n    cur="${COMP_WORDS[COMP_CWORD]}"; prev="${COMP_WORDS[COMP_CWORD-1]}"\n'
                f'    case "$prev" in\n{cases}\n    esac\n'
                f'    if [[ "$cur" == -* ]]; then COMPREPLY=( $(compgen -W "{" ".join(sorted(options))}" -- "$cur") ); else COMPREPLY=( $(compgen -d -- "$cur") ); fi\n'
                '}\ncomplete -o filenames -F _hive_manager hive-manager\n')
    if shell == 'fish':
        lines = ['# fish completion for hive-manager: save as ~/.config/fish/completions/hive-manager.fish']
        for action in parser._actions:
            longs = [f[2:] for f in action.option_strings if f.startswith('--')]
            shorts = [f[1:] for f in action.option_strings if f.startswith('-') and not f.startswith('--')]
            if not longs and not shorts:
                continue
            line = 'complete -c hive-manager' + ''.join(f' -l {name}' for name in longs[:1]) + ''.join(f' -s {name}' for name in shorts[:1])
            if action.choices:
                line += ' -x -a "' + ' '.join(sorted(str(c) for c in action.choices)) + '"'
            help_text = (action.help or '').replace('"', "'").replace('\n', ' ')
            lines.append(line + (f' -d "{help_text[:90]}"' if help_text else ''))
        return '\n'.join(lines) + '\n'
    flags = []
    for action in parser._actions:
        text = (action.help or '').replace("'", '').replace('[', '(').replace(']', ')').replace(':', ' -')[:80]
        for flag in action.option_strings:
            spec = f"'{flag}[{text}]'"
            if action.choices:
                spec = f"'{flag}[{text}]:value:({' '.join(sorted(str(c) for c in action.choices))})'"
            elif action.metavar or (action.nargs not in (0, None) and action.nargs != '?') or action.type:
                spec = f"'{flag}[{text}]:value:'"
            flags.append(spec)
    return '#compdef hive-manager\n# zsh completion: save as _hive_manager in a folder of your $fpath\n_arguments -s \\\n  ' + ' \\\n  '.join(flags) + " \\\n  '*:folder:_files -/'\n"


# ============================================================================ entry
def run_tools(args, out=None, err=None, manager=None, stdin=None):
    """Run the terminal command asked for, if any. -> an exit status, or None when this is a normal start (open a window)."""
    out = out or sys.stdout
    err = err or sys.stderr
    if args.completion:
        out.write(completion(args.completion))
        return 0
    if args.list_presets:
        return list_what('presets', out, False)
    if args.list_what:
        return list_what(args.list_what, out, args.json)
    if args.doctor:
        return doctor(out, args.json)
    if args.config_path:
        from . import config
        out.write(config.config_path() + '\n')
        return 0
    if args.config_show is not None:
        return config_show(args.config_show, out, err, args.json)
    if args.set or args.unset:
        return settings_change(args, out, err)
    if args.backup_settings is not None:
        return backup_settings(args.backup_settings, out, err)
    if args.restore_settings:
        return restore_settings(args.restore_settings, out, err)
    if args.reset_settings:
        return reset_settings(args.yes, out, err, stdin)
    if args.cloud_list:
        return cloud_list(out, args.json)
    if args.cloud_connect:
        return cloud_action('connect', args.cloud_connect, out, err, manager)
    if args.cloud_disconnect:
        return cloud_action('disconnect', args.cloud_disconnect, out, err, manager)
    if args.is_running:
        return 0 if _running() else 1
    if args.quit:
        from . import single
        if single.forward('quit', [], '', timeout_ms=3000):
            out.write('Hive Manager is closing.\n')
            return 0
        err.write('hive-manager: no Hive Manager window is open\n')
        return 1
    return None


def run_tools_from_argv(argv):
    """hive-manager.py calls this before GTK is imported. Invalid options print the usual argparse message and exit with 2."""
    args = parse_args(argv)
    return run_tools(args)
