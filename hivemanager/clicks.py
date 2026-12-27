# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# How exact must a double-click be? GTK's defaults (400 ms, 5 px between the two presses) suit a steady hand on a desktop mouse and are
# unforgiving on a touchpad, a laptop on your knees or a high-resolution mouse: a second press 6 px away from the first counts as a NEW
# single click, so the item only gets selected (user report 2026-12-15). Hive Manager asks GTK for more room, for this program only.

from gi.repository import Gtk

LEVELS = ('system', 'relaxed', 'generous')
# level: (distance in px, shortest double-click time in ms)
TABLE = {'relaxed': (12, 500), 'generous': (24, 700)}
_system = {}


def _number(name, fallback):
    try:
        settings = Gtk.Settings.get_default()
        return int(settings.get_property(name))
    except (TypeError, ValueError, AttributeError):
        return fallback


def values(level, system_distance, system_time):
    """(distance, time) for a level; never less than the system's own values."""
    if level not in TABLE:
        return system_distance, system_time
    distance, millis = TABLE[level]
    return max(distance, system_distance), max(millis, system_time)


def drag_threshold():
    """Pixels the pointer may move during a press before it is a drag (GTK's own setting)."""
    return _number('gtk-dnd-drag-threshold', 8)


def double_click_limits():
    """(distance px, time s) as GTK uses them now: for the honeycomb's own double-click check."""
    return _number('gtk-double-click-distance', 5), _number('gtk-double-click-time', 400) / 1000.0


def apply(options):
    settings = Gtk.Settings.get_default()
    if settings is None:
        return
    if not _system:                                     # what the desktop says, remembered before the first change
        _system['distance'] = _number('gtk-double-click-distance', 5)
        _system['time'] = _number('gtk-double-click-time', 400)
    distance, millis = values(options.get('click_tolerance', 'relaxed'), _system['distance'], _system['time'])
    settings.set_property('gtk-double-click-distance', distance)
    settings.set_property('gtk-double-click-time', millis)
