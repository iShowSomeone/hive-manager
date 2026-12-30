# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
# Preferences > About: identity, updates, links, system details.

import os
import platform
import threading

from gi.repository import Gio, GLib, Gtk

from . import __version__, updates
from .widgets import ClickBox

APP_ID = 'com.github.iShowSomeone.HiveManager'
LINKS = (('Source code', 'Read, star or fork the project on GitHub', ''),
         ('Release notes', 'What changed in each version', '/releases'),
         ('Report a problem', 'Open an issue', '/issues'),
         ('Write a plugin', 'The guide for users and plugin authors', '/blob/main/docs/PLUGINS.md'))


def system_rows():
    return [('Python', platform.python_version()),
            ('GTK', f'{Gtk.get_major_version()}.{Gtk.get_minor_version()}.{Gtk.get_micro_version()}'),
            ('System', f'{platform.system()} {platform.release()}'),
            ('Processor', platform.machine())]


def system_info():
    return '\n'.join([f'Hive Manager {__version__}'] + [f'{k} {v}' for k, v in system_rows()])


def _icon():
    """The app icon: from the source folder, or where install.sh put it, else by theme name."""
    data = os.environ.get('XDG_DATA_HOME') or os.path.expanduser('~/.local/share')
    for base in (os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), 'data'), data, '/usr/share'):
        path = os.path.join(base, 'icons', 'hicolor', 'scalable', 'apps', APP_ID + '.svg')
        if os.path.isfile(path):
            image = Gtk.Image.new_from_file(path)
            break
    else:
        image = Gtk.Image.new_from_icon_name(APP_ID)
    image.set_pixel_size(96)
    return image


def _label(text, css, xalign=0.0):
    label = Gtk.Label(label=text, xalign=xalign, wrap=True)
    label.add_css_class(css)
    return label


def _open(address):
    try:
        Gio.AppInfo.launch_default_for_uri(address, None)
    except GLib.Error:
        pass


def _button(text):
    button = Gtk.Button(label=text, valign=Gtk.Align.CENTER, halign=Gtk.Align.END)
    button.add_css_class('hive-dialog-button')
    return button


def _hero(box):
    hero = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=8, margin_bottom=6)
    hero.append(_icon())
    hero.append(_label('Hive Manager', 'hive-about-name', 0.5))
    pill = _label(f'Version {__version__}', 'hive-about-pill', 0.5)
    pill.set_halign(Gtk.Align.CENTER)
    hero.append(pill)
    hero.append(_label('A honeycomb file manager by iShowSomeone', 'hive-prefs-desc', 0.5))
    box.add_plain(hero)


def _updates(prefs, box):
    prefs._heading(box, 'Updates')
    line = Gtk.Box(spacing=16, margin_top=10, margin_bottom=10)
    words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, valign=Gtk.Align.CENTER)
    status = _label('Check for a newer release', 'hive-props-value')
    words.append(status)
    words.append(_label('Contacts GitHub only when you press the button.', 'hive-props-key'))
    line.append(words)
    view = _button('Open release page')
    view.set_visible(False)
    check = _button('Check for Updates')
    line.append(view)
    line.append(check)
    page = {'url': updates.REPO_URL}
    view.connect('clicked', lambda _b: _open(page['url']))

    def done(result):
        state, text, url = result
        page['url'] = url
        status.set_label(text)
        view.set_visible(state == 'new')
        check.set_sensitive(True)
        return False

    def start(_button_):
        check.set_sensitive(False)
        status.set_label('Checking…')
        threading.Thread(target=lambda: GLib.idle_add(done, updates.check()), daemon=True).start()
    check.connect('clicked', start)
    box.append(line)


def _links(prefs, box):
    prefs._heading(box, 'Links')
    for title, hint, path in LINKS:
        row = ClickBox(on_click=lambda _b, p=path: _open(updates.REPO_URL + p))
        row.add_css_class('hive-about-link')
        words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        words.append(_label(title, 'hive-props-value'))
        words.append(_label(hint, 'hive-props-key'))
        row.append(words)
        row.append(_label('↗', 'hive-props-key'))
        box.append(row)


def _system(prefs, box):
    prefs._heading(box, 'This computer')
    grid = Gtk.Grid(column_spacing=24, row_spacing=4, margin_top=10, margin_bottom=10)
    for number, (key, value) in enumerate(system_rows()):
        grid.attach(_label(key, 'hive-props-key'), 0, number, 1, 1)
        grid.attach(_label(value, 'hive-props-value'), 1, number, 1, 1)
    line = Gtk.Box(spacing=16)
    grid.set_hexpand(True)
    line.append(grid)
    copy = _button('Copy')

    def copied(button):
        button.get_clipboard().set(system_info())
        button.set_label('Copied')
    copy.connect('clicked', copied)
    line.append(copy)
    box.append(line)


def build_page(prefs, box):
    _hero(box)
    _updates(prefs, box)
    _links(prefs, box)
    _system(prefs, box)
    box.add_plain(_label('Free software under GPL-3.0-or-later. © 2026 iShowSomeone', 'hive-prefs-hint', 0.5))
