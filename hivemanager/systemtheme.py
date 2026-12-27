# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# "Follow the system light / dark setting": reads org.gnome.desktop.interface color-scheme (GNOME, also set by KDE's portal
# bridge) and picks the dark or the light theme the user chose. effective_theme() is pure.

_SCHEMA = 'org.gnome.desktop.interface'


def _settings():
    try:
        from gi.repository import Gio
        source = Gio.SettingsSchemaSource.get_default()
        if source is None or source.lookup(_SCHEMA, True) is None:
            return None
        return Gio.Settings.new(_SCHEMA)
    except Exception:
        return None


def system_is_dark():
    """True / False, or None when the desktop does not say."""
    settings = _settings()
    if settings is None:
        return None
    try:
        value = settings.get_string('color-scheme')
    except Exception:
        return None
    if value == 'prefer-dark':
        return True
    if value == 'prefer-light':
        return False
    return None if value != 'default' else False


def effective_theme(options, dark=None):
    """The theme id to draw with: the chosen one, or the dark / light pick while following the system."""
    if not options.get('follow_system'):
        return options['theme']
    if dark is None:
        dark = system_is_dark()
    if dark is None:
        return options['theme']
    return options.get('theme_dark' if dark else 'theme_light') or options['theme']


def watch(callback):
    """Call `callback()` whenever the system colour scheme changes. Returns the Gio.Settings (keep it alive) or None."""
    settings = _settings()
    if settings is not None:
        settings.connect('changed::color-scheme', lambda *_a: callback())
    return settings
