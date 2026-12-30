# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
# Preferences > Plugins.

import threading

from gi.repository import Gio, GLib, Gtk

from . import updates
from .dialogs import confirm
from .plugins import deps, depsui, extensions, install, registry
from .plugins.manifest import version_tuple
from .widgets import Toggle

KINDS = {'window': 'Own window', 'command': 'External program', 'extension': 'Extension'}
TABS = (('installed', 'Installed'), ('discover', 'Discover'), ('add', 'Add'))


def _label(text, css='hive-prefs-hint'):
    label = Gtk.Label(label=text, xalign=0.0, wrap=True)
    label.add_css_class(css)
    return label


def _button(text, handler):
    button = Gtk.Button(label=text)
    button.add_css_class('hive-dialog-button')
    button.connect('clicked', lambda _b: handler())
    return button


def _toggle(active, handler):
    """A switch that reports only the user's changes, not its starting position."""
    toggle = Toggle(active=active)
    toggle.on_change = handler
    toggle.set_hexpand(False)                  # the knob expands inside it; without this the switch filled the row
    toggle.set_halign(Gtk.Align.END)
    return toggle


def _clear(box):
    while box.get_first_child() is not None:
        box.remove(box.get_first_child())


def _card():
    card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    card.add_css_class('hive-prefs-group')
    card.add_css_class('hive-plugin-card')
    return card


def _badge(name):
    badge = Gtk.Label(label=(name.strip() or '?')[0].upper(), valign=Gtk.Align.CENTER)
    badge.add_css_class('hive-plugin-badge')
    badge.set_size_request(40, 40)
    return badge


def _title_row(name, meta):
    """Badge, name and small print; the caller appends the control on the right."""
    row = Gtk.Box(spacing=12)
    row.append(_badge(name))
    words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, valign=Gtk.Align.CENTER)
    words.append(_label(name, 'hive-plugin-name'))
    words.append(_label(meta, 'hive-props-key'))
    row.append(words)
    return row


class PluginsPage:
    def __init__(self, prefs, box):
        self.prefs = prefs
        self.loaded_catalog = False

        top = _card()
        line = Gtk.Box(spacing=16)
        words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        words.append(_label('Allow plugins', 'hive-plugin-name'))
        words.append(_label('A plugin can do anything your user account can. Only use ones you trust.', 'hive-props-key'))
        line.append(words)
        line.append(_toggle(registry.load_state()['master'], lambda t: self._master(t.get_active())))
        top.append(line)
        if registry.safe_mode():
            top.append(_label('Plugins are off in this window (safe mode or administrator).', 'hive-plugin-warn'))
        box.add_plain(top)

        self.stack = Gtk.Stack(vhomogeneous=False, hhomogeneous=False)
        bar = Gtk.Box(spacing=6, margin_top=14, margin_bottom=4)
        self.tabs = {}
        for key, title in TABS:
            button = _button(title, lambda k=key: self.show_tab(k))
            button.add_css_class('hive-plugin-tab')
            self.tabs[key] = button
            bar.append(button)
        box.add_plain(bar)
        self.status = _label('')
        self.status.set_visible(False)
        box.add_plain(self.status)

        self.list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.stack.add_named(self.list, 'installed')
        self.stack.add_named(self._discover_tab(), 'discover')
        self.stack.add_named(self._add_tab(), 'add')
        box.add_plain(self.stack)
        self.refresh()
        self.show_tab('installed')

    def show_tab(self, key):
        for name, button in self.tabs.items():
            (button.add_css_class if name == key else button.remove_css_class)('on')
        self.stack.set_visible_child_name(key)
        if key == 'discover' and not self.loaded_catalog:
            self._browse()

    def _set_status(self, text):
        self.status.set_label(text)
        self.status.set_visible(bool(text))

    # ---------------------------------------------------------------- installed
    def refresh(self):
        _clear(self.list)
        plugins = registry.discover()
        state = registry.load_state()
        self.tabs['installed'].set_label(f'Installed ({len(plugins)})' if plugins else 'Installed')
        if not plugins:
            card = _card()
            card.append(_label('No plugins yet', 'hive-plugin-name'))
            card.append(_label('Plugins add viewers, editors and new menu actions.', 'hive-props-key'))
            row = Gtk.Box(spacing=8)
            row.append(_button('Discover plugins', lambda: self.show_tab('discover')))
            row.append(_button('Add your own', lambda: self.show_tab('add')))
            card.append(row)
            self.list.append(card)
        for plugin in plugins:
            self.list.append(self._plugin_card(plugin, state))

    def _plugin_card(self, plugin, state):
        pid = plugin['id']
        card = _card()
        kind = KINDS.get(plugin['runtime'], 'Cannot be loaded')
        top = _title_row(plugin['name'], ' · '.join(x for x in (kind, plugin['version'], plugin.get('author')) if x))
        if not plugin.get('error'):
            switch = _toggle(bool(state['enabled'].get(pid)), lambda t: self._enable(plugin, t))
            switch.set_valign(Gtk.Align.CENTER)
            top.append(switch)
        card.append(top)
        if plugin['description']:
            card.append(_label(plugin['description'], 'hive-props-value'))
        if plugin['extensions'] and plugin['runtime'] != 'extension':
            more = '  …' if len(plugin['extensions']) > 10 else ''
            card.append(_label('  '.join('.' + e for e in plugin['extensions'][:10]) + more, 'hive-props-key'))

        packages = deps.missing(plugin)
        lacking = [] if packages else registry.missing(plugin)
        for problem in (plugin.get('error'), state['errors'].get(pid), lacking and 'Needs: ' + ', '.join(lacking),
                        packages and 'Missing dependencies: ' + ', '.join(packages),
                        plugin.get('deps') and not deps.wanted(plugin) and 'No packages are listed for your distribution.'):
            if problem:
                card.append(_label(problem, 'hive-plugin-warn'))

        foot = Gtk.Box(spacing=8)
        spacer = Gtk.Box(hexpand=True)
        if plugin['extensions'] and plugin['runtime'] != 'extension':
            twice = _toggle(bool(state['double_click'].get(pid)), lambda t: registry.set_value('double_click', pid, t.get_active()))
            twice.set_valign(Gtk.Align.CENTER)
            foot.append(twice)
            words = _label('Open on double-click', 'hive-props-key')
            words.set_wrap(False)
            foot.append(words)
        foot.append(spacer)
        if packages:
            foot.append(_button('Install dependencies', lambda: depsui.offer(self.prefs, plugin, self._say, self._apply)))
        page = plugin.get('homepage', '')
        if page.startswith('https://'):
            foot.append(_button('Website', lambda: Gio.AppInfo.launch_default_for_uri(page, None)))
        foot.append(_button('Remove', lambda: self._ask_remove(plugin)))
        card.append(foot)
        return card

    def _say(self, text):
        self._set_status(text)
        self.prefs._tell(text)                  # the status line can be off screen

    def _apply(self):
        extensions.sync()
        self.refresh()

    def _master(self, on):
        registry.set_master(on)
        self._apply()

    def _enable(self, plugin, toggle):
        on = toggle.get_active()

        def commit():
            registry.set_value('enabled', plugin['id'], on)
            registry.set_value('errors', plugin['id'], '')
            self._apply()
        if not on:
            commit()
            return

        def allow():
            if plugin['runtime'] == 'extension':
                confirm(self.prefs, f'Switch on {plugin["name"]}?',
                        'This plugin runs inside Hive Manager and can change what it does, including what happens to your files.',
                        'Switch on', commit)
            else:
                commit()
        names = deps.missing(plugin)
        if names or plugin['runtime'] == 'extension':
            self.refresh()                      # stays off until everything is agreed
        depsui.offer(self.prefs, plugin, self._say, allow, names)

    def _ask_remove(self, plugin):
        def run():
            try:
                install.remove(plugin)
                self._set_status(f'Removed {plugin["name"]}.')
            except (install.InstallError, OSError) as exc:
                self._set_status(str(exc))
            self._apply()
        confirm(self.prefs, f'Remove {plugin["name"]}?', 'The plugin files are deleted.', 'Remove', run)

    # ---------------------------------------------------------------- adding
    def _add_tab(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        card = _card()
        card.append(_label('Install a plugin', 'hive-plugin-name'))
        card.append(_label('Paste a GitHub address, or the path of a folder or .zip file.', 'hive-props-key'))
        row = Gtk.Box(spacing=8)
        self.entry = Gtk.Entry(hexpand=True)
        self.entry.set_placeholder_text('https://github.com/name/my-hive-plugin')
        self.entry.add_css_class('hive-rename-entry')
        self.entry.connect('activate', lambda e: self._ask_install(e.get_text()))
        row.append(self.entry)
        row.append(_button('Install', lambda: self._ask_install(self.entry.get_text())))
        card.append(row)
        if hasattr(Gtk, 'FileDialog'):
            pick = Gtk.Box(spacing=8)
            pick.append(_button('Choose .zip…', self._choose))
            pick.append(_button('Choose folder…', self._choose_folder))
            card.append(pick)
        page.append(card)
        more = _card()
        more.append(_label('Make your own', 'hive-plugin-name'))
        more.append(_label('A plugin is a folder with a plugin.json and a little Python, or any program.', 'hive-props-key'))
        row = Gtk.Box(spacing=8)
        row.append(_button('Plugin guide', self._open_guide))
        row.append(_button('Open plugins folder', self._open_folder))
        more.append(row)
        page.append(more)
        return page

    def _choose_folder(self):
        def chosen(dialog, result):
            try:
                self.entry.set_text(dialog.select_folder_finish(result).get_path() or '')
            except GLib.Error:
                pass                       # cancelled
        Gtk.FileDialog().select_folder(self.prefs, None, chosen)

    def _background(self, work, done):
        def run():
            try:
                result, error = work(), ''
            except Exception as exc:               # never leave "Loading…" on screen
                result, error = None, str(exc)
            GLib.idle_add(lambda: done(result, error) and False)
        threading.Thread(target=run, daemon=True).start()

    def _ask_install(self, source):
        if not source.strip():
            self._set_status('Type a folder, a .zip file or a GitHub address first.')
            return

        def done(plugin, error):
            self._set_status(error or f'Installed {plugin["name"]}. Switch it on above.')
            self._apply()
            if self.loaded_catalog:
                self._browse()                     # Install buttons become "Installed"
            if not error:                       # then offer whatever packages it needs
                def ready():
                    self._say(f'{plugin["name"]} is ready. Switch it on above.')
                    self._apply()
                depsui.offer(self.prefs, plugin, self._say, ready)

        def run():
            self._set_status('Installing…')
            self._background(lambda: install.install(source), done)
        confirm(self.prefs, 'Install this plugin?', f'{source}\n\nA plugin can do anything your user account can.', 'Install', run)

    def _choose(self):
        def chosen(dialog, result):
            try:
                self.entry.set_text(dialog.open_finish(result).get_path() or '')
            except GLib.Error:
                pass                       # cancelled
        Gtk.FileDialog().open(self.prefs, None, chosen)

    def _open_folder(self):
        import os
        os.makedirs(registry.plugins_dir(), exist_ok=True)
        Gio.AppInfo.launch_default_for_uri(GLib.filename_to_uri(registry.plugins_dir(), None), None)

    def _open_guide(self):
        Gio.AppInfo.launch_default_for_uri(updates.REPO_URL + '/blob/main/docs/PLUGINS.md', None)

    # ---------------------------------------------------------------- discover
    def _discover_tab(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        row = Gtk.Box(spacing=12)
        words = _label('Official plugins from GitHub.', 'hive-props-key')
        words.set_hexpand(True)
        row.append(words)
        row.append(_button('Refresh', self._browse))
        page.append(row)
        self.catalog = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        page.append(self.catalog)
        return page

    def _browse(self):
        self.loaded_catalog = True
        self._set_status('Loading the list…')
        self._background(install.catalog, self._show_catalog)

    def _show_catalog(self, rows, error):
        self._set_status(error)
        self.loaded_catalog = not error            # try again next time the tab is opened
        _clear(self.catalog)
        installed = {p['id']: p['version'] for p in registry.discover()}
        if rows == []:
            self.catalog.append(_label('No plugins are published yet.'))
        for row in rows or []:
            card = _card()
            top = _title_row(row['name'], f'Version {row["version"]}')
            have = installed.get(row['id'])
            if have is not None and version_tuple(row['version']) <= version_tuple(have):
                done = _label('Installed', 'hive-about-pill')
                done.set_valign(Gtk.Align.CENTER)
                top.append(done)
            else:
                button = _button('Update' if have else 'Install', lambda url=row['url']: self._ask_install(url))
                button.set_valign(Gtk.Align.CENTER)
                top.append(button)
            card.append(top)
            card.append(_label(row['description'], 'hive-props-value'))
            self.catalog.append(card)


def build_page(prefs, box):
    prefs.plugins_page = PluginsPage(prefs, box)
