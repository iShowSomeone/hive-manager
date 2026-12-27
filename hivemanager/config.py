# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Settings persistence: ~/.config/hive-manager/config.json (honours XDG_CONFIG_HOME). Unknown / invalid values are ignored so
# a hand-edited or older file can never stop the app from starting.

import json
import os

from .log import log_warn
from .themes import (BORDER_MODES, BORDER_STYLES, CENTER_STYLES, DEFAULT_OPTIONS, HOVER_EFFECTS, ICON_TINTS, KIND_COLOR_MODES,
                     LABEL_CASES, LABEL_FONTS, LAYOUTS, OPEN_ANIMS, RENDERERS, SEARCH_STYLES, SHAPES, SORT_KEYS, THEMES,
                     TILE_STYLES, BACKDROP_PATTERNS, TREE_FORMATS, DENSITIES, VIEW_MODES, PADDINGS)


CHOICES = {
    'anim_rows': ['off', 'fade', 'stagger'], 'icon_fallback': ['auto', 'always', 'never'], 'file_icons': ['hive', 'gtk'], 'search_scope': ['folder', 'deep'], 'list_icon_size': ['auto', 'small', 'medium', 'large', 'huge'], 'grid_caption': ['none', 'size', 'modified', 'type'], 'grid_spacing': ['tight', 'normal', 'roomy'], 'grid_name_lines': ['auto', '1', '2', '3'], 'grid_zoom': ['small', 'medium', 'large', 'huge'], 'resource_profile': ['auto', 'light', 'balanced', 'full'], 'tree_gitignore': ['dim', 'hide', 'off'], 'thumb_external': ['off', 'pdf', 'pdf_video'], 'thumb_decoder': ['auto', 'gdkpixbuf'], 'thumb_workers': ['auto', '1', '2', '3', '4', '6', '8'], 'anim_style': ['smooth', 'springy', 'snappy'], 'menu_style': ['full', 'compact', 'minimal'], 'folder_stats': ['full', 'balanced', 'off'], 'size_units': ['decimal', 'binary'],
    'date_style': ['friendly', 'iso', 'long'], 'rename_select': ['name', 'all'], 'tab_bar': ['auto', 'always'], 'folder_peek': ['off', 'peek', 'wide'], 'click_feedback': ['off', 'press', 'deep'],
    'theme': list(THEMES), 'theme_dark': list(THEMES), 'theme_light': list(THEMES), 'shape': SHAPES, 'layout': LAYOUTS, 'tile_style': TILE_STYLES, 'hover_effect': HOVER_EFFECTS,
    'border_style': BORDER_STYLES, 'border_mode': BORDER_MODES, 'pattern': BACKDROP_PATTERNS, 'open_anim': OPEN_ANIMS,
    'label_font': LABEL_FONTS, 'label_case': LABEL_CASES, 'icon_tint': ICON_TINTS, 'center_style': CENTER_STYLES,
    'search_style': SEARCH_STYLES, 'kind_colors': KIND_COLOR_MODES, 'sort_key': SORT_KEYS, 'renderer': RENDERERS,
    'surface_mode': ['solid', 'glass', 'theme', 'gradient'], 'surface_gradient': ['vertical', 'diagonal', 'horizontal', 'radial'],
    'window_border': ['none', 'thin', 'accent'], 'archive_open': ['auto', 'extract', 'app'], 'click_tolerance': ['system', 'relaxed', 'generous'],
    'cloud_thumbnails': ['never', 'cached-only', 'always'], 'cloud_previews': ['never', 'small', 'always'], 'cloud_search': ['folder', 'deep'], 'cloud_meta_cache': ['off', '25', '100', '500', '2000'], 'gsk_renderer': ['auto', 'gl', 'software'], 'cloud_file_cache': ['off', '256', '1024', '5120', '20480', '51200'], 'cloud_open_mode': ['smart', 'cached', 'direct'], 'thumb_ram': ['profile', 'small', 'minimal'], 'thumb_disk': ['full', 'read', 'off'],
    'search_prompt': ['none', 'chevron'], 'tree_format': TREE_FORMATS, 'ui_density': DENSITIES, 'ui_padding': PADDINGS, 'view_mode': VIEW_MODES,
}
RANGES = {
    'tile_size': (0.6, 1.5), 'gap': (0, 20), 'icon_scale': (0.6, 1.5), 'min_scale': (0.12, 1), 'zoom': (0.5, 1.8),
    'tile_opacity': (0.05, 1), 'hover_scale': (1, 1.4), 'corner': (0.05, 1), 'border_width': (0, 6), 'border_opacity': (0, 1),
    'shadow': (0, 1), 'pattern_opacity': (0.02, 0.6), 'pattern_spacing': (2, 80), 'anim_speed': (0.4, 2.5),
    'label_size': (0.6, 1.6), 'label_glow': (0, 1), 'caption_lines': (1, 3), 'icon_tint_strength': (0, 1),
    'col_w_size': (48, 600), 'col_w_date': (48, 600), 'col_w_type': (48, 600), 'col_w_perm': (48, 600), 'col_w_owner': (48, 600),
    'miller_width': (160, 480), 'search_max_results': (500, 100000), 'sidebar_width': (150, 900), 'tree_depth': (1, 10), 'ui_radius': (0, 20), 'ui_font_size': (11, 17),
    'open_with_count': (0, 6), 'surface_opacity': (0.2, 1.0), 'menu_opacity': (0.4, 1.0), 'bars_opacity': (0.4, 1.0),
}


def config_dir():
    base = os.environ.get('XDG_CONFIG_HOME') or os.path.join(os.path.expanduser('~'), '.config')
    return os.path.join(base, 'hive-manager')


def config_path():
    return os.path.join(config_dir(), 'config.json')


def sanitize(options):
    """Keep only known keys with values of the right type / range / choice; everything else falls back to the default."""
    clean = {}
    for key, default in DEFAULT_OPTIONS.items():
        if key not in options:
            continue
        value = options[key]
        if isinstance(default, bool):
            if isinstance(value, bool):
                clean[key] = value
        elif isinstance(default, (int, float)):
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                low, high = RANGES.get(key, (-1e9, 1e9))
                number = max(low, min(high, value))
                clean[key] = int(round(number)) if isinstance(default, int) else float(number)
        elif isinstance(default, str):
            if isinstance(value, str) and (key not in CHOICES or value in CHOICES[key]):
                clean[key] = value
    return clean


BACKUP_KEEP = 7                # daily copies of a good config.json
_BAK_REFRESH_SECONDS = 20      # the rolling .bak is refreshed at most this often (sliders save many times a second)
_blocked = {}                  # path -> why: a config file that EXISTS but could not be read must never be overwritten


def backup_path():
    return config_path() + '.bak'


def backups_dir():
    return os.path.join(config_dir(), 'backups')


def _read_file(path):
    """-> (dict, 'ok') | (None, 'missing') | (None, 'corrupt') | (None, 'unreadable'). An empty or non-object file is 'corrupt'."""
    try:
        with open(path, encoding='utf-8') as handle:
            text = handle.read()
    except FileNotFoundError:
        return None, 'missing'
    except (OSError, UnicodeDecodeError):
        return None, 'unreadable'
    try:
        data = json.loads(text)
    except ValueError:
        return None, 'corrupt'
    return (data, 'ok') if isinstance(data, dict) else (None, 'corrupt')


def _newest_backup():
    """The newest daily backup that still parses, or None."""
    try:
        names = sorted((n for n in os.listdir(backups_dir()) if n.startswith('config-') and n.endswith('.json')), reverse=True)
    except OSError:
        return None
    for name in names:
        data, state = _read_file(os.path.join(backups_dir(), name))
        if state == 'ok' and data.get('options'):
            return data, name
    return None


def _quarantine(path):
    """Keep a damaged file for inspection instead of letting the next save overwrite it."""
    import time
    target = f'{path}.corrupt-{time.strftime("%Y%m%d-%H%M%S")}'
    try:
        os.replace(path, target)
        return target
    except OSError:
        return None


def _recover(path):
    """The config file is damaged: take the rolling .bak, else the newest daily backup. -> (data, source) or (None, '')."""
    data, state = _read_file(backup_path())
    if state == 'ok' and data.get('options') is not None:
        return data, 'config.json.bak'
    found = _newest_backup()
    if found:
        return found
    return None, ''


def load():
    """-> dict with 'options' (full, sanitised), 'preset', 'custom_presets', 'window', 'last_folder', 'sort_by_folder'.
    A damaged settings file is kept aside (config.json.corrupt-<time>) and replaced by the last good copy; a file that exists
    but cannot be read at all is never overwritten later in this run. 'recovered' says what happened (or '')."""
    path = config_path()
    _blocked.pop(path, None)
    data, state = _read_file(path)
    recovered = ''
    if state == 'corrupt':
        kept = _quarantine(path)
        restored, source = _recover(path)
        log_warn(f'the settings file was damaged (kept as {kept}); ' + (f'restored from {source}' if restored else 'no backup to restore'))
        recovered = f'restored from {source}' if restored else 'damaged, no backup'
        data = restored
        if restored is not None:
            _write(path, restored)                 # the app finds a normal file from now on
    elif state == 'unreadable':
        restored, source = _recover(path)
        _blocked[path] = 'unreadable'
        log_warn('the settings file cannot be read (permissions or disk error): using ' + (f'{source} for this run' if restored else 'defaults')
                 + ' and NOT writing the file, so it is not overwritten')
        recovered = 'unreadable: not overwritten'
        data = restored
    if not isinstance(data, dict):
        data = {}
    options = dict(DEFAULT_OPTIONS)
    options.update(sanitize(data.get('options', {}) if isinstance(data.get('options'), dict) else {}))
    if 'menu_slim_v1' not in (data.get('options') if isinstance(data.get('options'), dict) else {}) and isinstance(data.get('options'), dict):
        # one-time migration of an older settings file: hide the main-menu entries that repeat the window's own controls
        from .menuconfig import SLIM_MAIN_HIDDEN, parse, serialize
        options['main_menu_hidden'] = serialize(parse(options.get('main_menu_hidden', '')) | set(SLIM_MAIN_HIDDEN))
    custom = {}
    if isinstance(data.get('custom_presets'), dict):
        for name, values in data['custom_presets'].items():
            if isinstance(name, str) and isinstance(values, dict):
                custom[name] = sanitize(values)
    window = data.get('window')
    if not (isinstance(window, list) and len(window) == 2 and all(isinstance(n, int) and 300 < n < 10000 for n in window)):
        window = None
    last = data.get('last_folder') if isinstance(data.get('last_folder'), str) else None
    saved = data.get('options') if isinstance(data.get('options'), dict) else {}
    return {'saved_options': dict(saved), 'options': options, 'preset': data.get('preset') if isinstance(data.get('preset'), str) else 'honey',
            'custom_presets': custom, 'window': window, 'last_folder': last,
            'folder_prefs': data.get('folder_prefs') if isinstance(data.get('folder_prefs'), dict) else {},
            'session': data.get('session') if isinstance(data.get('session'), dict) else {}, 'recovered': recovered}


def _write(path, payload):
    """Atomically replace `path` with `payload` as JSON: write a temp file, flush it to the disk, rename it over the old one, flush the
    folder entry. Without the flushes a logout, crash or power cut right after a save can leave a zero-length file."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temp = path + '.tmp'
    with open(temp, 'w', encoding='utf-8') as handle:
        json.dump(payload, handle, indent=2, sort_keys=True)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, path)
    try:
        folder = os.open(os.path.dirname(path), os.O_RDONLY)
        try:
            os.fsync(folder)
        finally:
            os.close(folder)
    except OSError:
        pass


def _refresh_rolling_backup(path):
    """Keep the file that is about to be replaced as config.json.bak (it is known good: it was written by _write)."""
    import shutil
    import time
    bak = backup_path()
    try:
        if os.path.getsize(path) > 2 and (not os.path.exists(bak) or time.time() - os.path.getmtime(bak) > _BAK_REFRESH_SECONDS):
            shutil.copyfile(path, bak + '.tmp')
            os.replace(bak + '.tmp', bak)
    except OSError:
        pass


def backup_daily():
    """Once per day keep a copy of a settings file that has real content (called at start-up). The newest BACKUP_KEEP are kept: the way
    back if the file was ever replaced by a valid but wrong one (for example defaults)."""
    import shutil
    import time
    path = config_path()
    data, state = _read_file(path)
    if state != 'ok' or not data.get('options'):
        return None
    target = os.path.join(backups_dir(), f'config-{time.strftime("%Y%m%d")}.json')
    try:
        os.makedirs(backups_dir(), exist_ok=True)
        if not os.path.exists(target):
            shutil.copyfile(path, target)
        names = sorted(n for n in os.listdir(backups_dir()) if n.startswith('config-') and n.endswith('.json'))
        for old in names[:-BACKUP_KEEP]:
            os.remove(os.path.join(backups_dir(), old))
        return target
    except OSError:
        return None


def save(options, preset='honey', custom_presets=None, window=None, last_folder=None, folder_prefs=None, session=None):
    payload = {'version': 1, 'preset': preset, 'options': options, 'custom_presets': custom_presets or {},
               'window': window, 'last_folder': last_folder, 'folder_prefs': folder_prefs or {}, 'session': session or {}}
    path = config_path()
    if path in _blocked:
        return False                      # the existing file could not be read: it is not ours to overwrite
    try:
        _refresh_rolling_backup(path)
        _write(path, payload)
        return True
    except OSError as exc:
        log_warn(f'cannot save config: {exc}')
        return False
