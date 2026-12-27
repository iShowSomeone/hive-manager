# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The Hive Launcher presets (everything but Liquid Glass) expressed in Hive Manager's option names. A preset lists only
# what it changes; applying one resets every look option to its default first, so the result is always predictable.

import json

from .themes import DEFAULT_OPTIONS, LOOK_KEYS

PRESETS = {
    'honey': ('Honey Hive (default)', {}),
    'neon': ('Neon Nights', {
        'theme': 'catppuccin', 'tile_style': 'neon', 'tile_opacity': 0.9, 'sheen': False, 'border_width': 1.4,
        'border_mode': 'rainbow', 'border_opacity': 0.9, 'hover_effect': 'fill', 'open_anim': 'spin'}),
    'holo': ('Holographic', {
        'theme': 'tokyo', 'shape': 'circle', 'tile_style': 'holo', 'tile_opacity': 0.8, 'border_width': 1.0,
        'border_mode': 'rainbow', 'border_opacity': 0.7, 'gap': 6.0, 'open_anim': 'spin'}),
    'glass': ('Glass Circles', {
        'theme': 'nord', 'shape': 'circle', 'layout': 'grid', 'tile_style': 'glass', 'tile_opacity': 0.8,
        'border_width': 1.0, 'border_opacity': 0.35, 'gap': 8.0, 'show_empty': False, 'open_anim': 'fade'}),
    'blueprint': ('Blueprint', {
        'theme': 'tokyo', 'accent_color': '#9fd4ff', 'shape': 'rounded', 'layout': 'grid', 'corner': 0.06,
        'tile_style': 'outline', 'sheen': False, 'gap': 6.0, 'shadow': 0.0, 'border_style': 'solid', 'border_width': 1.0,
        'border_mode': 'custom', 'border_color': '#d6ecff', 'border_opacity': 0.8, 'label_size': 0.8,
        'label_font': 'monospace', 'label_case': 'upper', 'show_empty': False, 'hover_effect': 'fill', 'hover_scale': 1.06,
        'center_style': 'outline', 'icon_tint': 'custom', 'icon_tint_color': '#cfe8ff', 'icon_tint_strength': 0.85,
        'backdrop_color': '#0a2a5e', 'pattern': 'grid-paper', 'pattern_opacity': 0.2, 'pattern_spacing': 24.0,
        'search_style': 'square', 'vignette': False, 'open_anim': 'fade', 'min_scale': 0.4, 'kind_colors': 'subtle'}),
    'terminal': ('Terminal', {
        'theme': 'emerald', 'accent_color': '#3dff7a', 'shape': 'rounded', 'layout': 'grid', 'corner': 0.05,
        'tile_style': 'brackets', 'tile_color': '#04130a', 'tile_opacity': 0.6, 'sheen': False, 'gap': 7.0, 'shadow': 0.0,
        'border_style': 'solid', 'border_width': 1.3, 'border_mode': 'accent', 'border_opacity': 0.75, 'label_size': 0.85,
        'label_font': 'monospace', 'label_case': 'upper', 'label_glow': 0.6, 'show_empty': False, 'hover_effect': 'invert',
        'hover_scale': 1.05, 'center_style': 'outline', 'icon_tint': 'accent', 'icon_tint_strength': 0.9,
        'backdrop_color': '#000000', 'pattern': 'scanlines', 'pattern_opacity': 0.14, 'pattern_spacing': 4.0,
        'search_style': 'square', 'search_prompt': 'chevron', 'vignette': True, 'open_anim': 'rise', 'min_scale': 0.45,
        'kind_colors': 'subtle'}),
    'minimal': ('Flat & Minimal', {
        'theme': 'mono', 'shape': 'circle', 'layout': 'grid', 'tile_style': 'solid', 'tile_opacity': 0.14, 'sheen': False,
        'border_width': 0.0, 'show_empty': False, 'hover_effect': 'fill', 'vignette': False, 'open_anim': 'fade',
        'min_scale': 0.5}),
}


def preset_labels(custom=None):
    """[(id, label)] built-ins first, then user presets saved from Preferences."""
    out = [(pid, label) for pid, (label, _) in PRESETS.items()]
    out += [('custom:' + name, name) for name in sorted(custom or {})]
    return out


def apply_preset(options, preset_id, custom=None):
    """New options dict: behaviour settings kept, every look key reset to default then overridden by the preset."""
    if preset_id.startswith('custom:'):
        values = (custom or {}).get(preset_id[7:])
        if values is None:
            raise KeyError(preset_id)
    elif preset_id in PRESETS:
        values = PRESETS[preset_id][1]
    else:
        raise KeyError(preset_id)
    result = dict(options)
    for key in LOOK_KEYS:
        result[key] = DEFAULT_OPTIONS[key]
    result.update({k: v for k, v in values.items() if k in DEFAULT_OPTIONS})
    return result


def look_of(options):
    """The look-only part of an options dict (what 'save as preset' stores)."""
    return {k: options[k] for k in LOOK_KEYS if k in options}


LOOK_TAG = 'hive-manager-look'


def export_look(options, name='My look'):
    """The current look as shareable JSON text (behaviour settings are not part of a look)."""
    return json.dumps({LOOK_TAG: 1, 'name': str(name), 'look': look_of(options)}, indent=2, sort_keys=True)


def import_look(text):
    """JSON text from export_look -> (name, look dict). Unknown keys, wrong types and out-of-range values are dropped.
    Raises ValueError when the text is not a Hive Manager look at all."""
    from .config import sanitize
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        raise ValueError('not JSON')
    if not isinstance(data, dict) or LOOK_TAG not in data or not isinstance(data.get('look'), dict):
        raise ValueError('not a Hive Manager look')
    clean = sanitize({k: v for k, v in data['look'].items() if k in LOOK_KEYS})
    if not clean:
        raise ValueError('empty look')
    name = str(data.get('name') or 'Imported look').strip()[:40] or 'Imported look'
    return name, clean


SETTINGS_TAG = 'hive-manager-settings'


def export_settings(options):
    """EVERY option (look and behaviour) as shareable JSON text."""
    from .config import sanitize
    return json.dumps({SETTINGS_TAG: 1, 'options': sanitize(options)}, indent=2, sort_keys=True)


def import_settings(text):
    """JSON text from export_settings -> sanitised options dict (unknown keys / wrong types dropped). ValueError otherwise."""
    from .config import sanitize
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        raise ValueError('not JSON')
    if not isinstance(data, dict) or SETTINGS_TAG not in data or not isinstance(data.get('options'), dict):
        raise ValueError('not Hive Manager settings')
    clean = sanitize(data['options'])
    if not clean:
        raise ValueError('empty settings')
    return clean
