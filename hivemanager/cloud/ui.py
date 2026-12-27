# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# GTK side of the cloud feature: the Preferences > Cloud page (tool check, accounts, defaults), the Add / Settings dialogs, the Places
# integration helpers. `hive-manager.py --selftest` drives the cloud flow end to end against a fake rclone. Everything that touches a
# process or a file lives in manager.py (tested without a display).
#
# Threads: the manager calls back from worker threads; every callback is wrapped in `_main()` (GLib.idle_add) here.

import os

import gi

gi.require_version('Gtk', '4.0')
from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

from .. import dialogkeys, runtime  # noqa: E402
from ..log import log_warn  # noqa: E402
from ..widgets import Toggle, compact_titlebar  # noqa: E402
from . import accounts as acc  # noqa: E402
from . import controller, detect, host, manager as manager_mod, providers, rclonecfg  # noqa: E402


def state_text(state, message='', provider=''):
    """The status sentence of an account (state codes: manager.status)."""
    if state == 'starting' and provider == 'mega':
        return 'Connecting… (the first connection loads your file list; big accounts can take a minute)'
    texts = {'mounted': 'Connected', 'starting': 'Connecting…', 'stopping': 'Disconnecting…', 'idle': 'Not connected',
             'unconfigured': 'Needs sign-in', 'failed': 'Problem'}
    text = texts.get(state, '')
    return f'{text}: {message}' if message and state == 'failed' else text


def activity_lines(mgr):
    """What the status bar says while cloud work is going on (empty list when nothing is)."""
    lines = []
    for name, kind, seconds, phase in mgr.activities():
        secs = int(seconds)
        if kind == 'connect':
            if phase in ('preparing', 'megacmd_check', ''):
                text = 'Preparing %s…' % name
            elif phase == 'spawned':
                text = 'Starting rclone for %s…' % name
            elif phase == 'megacmd_mount':
                text = 'Mounting %s with MEGAcmd…' % name
            elif secs < 10:
                text = 'Establishing connection to %(name)s… (%(s)d s)' % {'name': name, 's': secs}
            elif secs < 45:
                text = 'Establishing connection to %(name)s… (%(s)d s): signing in and reading the file list' % {'name': name, 's': secs}
            else:
                text = 'Still connecting to %(name)s… (%(s)d s): slow connection or a very large account?' % {'name': name, 's': secs}
        elif kind == 'disconnect':
            text = 'Disconnecting %s…' % name
        elif kind == 'signin':
            text = 'Signing in to %s…' % name
        elif kind == 'browser':
            text = 'Waiting for you to sign in to %s in the browser…' % name
        elif kind == 'test':
            text = 'Testing the connection to %s…' % name
        elif kind == 'remove':
            text = 'Removing %s…' % name
        else:
            continue
        lines.append(text)
    return lines


def sync_activity(app):
    """Push the current cloud activity into every window's status bar (called on every change and once a second)."""
    mgr = manager_mod.manager
    text = '  ·  '.join(activity_lines(mgr)) if mgr is not None else ''
    for window in list(getattr(app, 'windows', [])):
        try:
            window.set_activity('cloud', text or None)
        except Exception as exc:
            log_warn(f'cloud activity: {exc!r}')


def _main(function):
    """Wrap a callback so it runs on the GTK main loop (the manager calls from worker threads)."""
    def wrapper(*args):
        GLib.idle_add(lambda: (function(*args), GLib.SOURCE_REMOVE)[1])
    return wrapper


def get_manager(window=None):
    """The shared manager; its notifications refresh every window's Places sidebar and open account lists."""
    mgr = manager_mod.get(notify=_main(_changed), profile_getter=_profile)
    return mgr


_listeners = []          # callables run after any account changed (account lists, windows)


def _changed(_account_id=None):
    for listener in list(_listeners):
        try:
            listener()
        except Exception as exc:
            log_warn(f'cloud ui refresh: {exc!r}')


def add_listener(function):
    _listeners.append(function)


def remove_listener(function):
    if function in _listeners:
        _listeners.remove(function)


def _profile():
    try:
        from .. import resources, runtime
        return resources.plan(runtime.options)['profile']
    except Exception:
        return 'balanced'


def install(app):
    """Application hook: create the manager, adopt/auto-connect mounts, refresh Places on changes, health timer, unmount on quit."""
    mgr = get_manager()
    from . import fileopen
    fileopen.apply_limit()

    def refresh_windows():
        for window in list(getattr(app, 'windows', [])):
            try:
                window.places.refresh()
                window.refresh_places()
            except Exception as exc:
                log_warn(f'cloud places refresh: {exc!r}')
    add_listener(refresh_windows)
    add_listener(lambda: sync_activity(app))
    GLib.timeout_add_seconds(1, lambda: (sync_activity(app), GLib.SOURCE_CONTINUE)[1])      # the seconds counter while connecting

    def health():
        for _id in mgr.health_check():
            _changed()
        return GLib.SOURCE_CONTINUE
    GLib.timeout_add_seconds(15, health)
    GLib.idle_add(lambda: (mgr.start(), GLib.SOURCE_REMOVE)[1], priority=GLib.PRIORITY_LOW)
    return mgr


def shutdown(app):
    """Called when the application quits: unmount what Hive mounted (accounts without keep-connected); empty the file cache if asked."""
    from .. import runtime
    if runtime.get('cloud_file_cache_clear_on_quit', False):
        try:
            from . import filecache
            filecache.cache.clear()
        except Exception as exc:
            log_warn(f'file cache clear: {exc!r}')
    mgr = manager_mod.manager
    if mgr is not None:
        try:
            mgr.shutdown()
        except Exception as exc:
            log_warn(f'cloud shutdown: {exc!r}')


# ---------------------------------------------------------------------------------------------- Places helpers
def place_entries():
    """FileEntry list for the 'Cloud' group of the Places sidebar (always listed, also when not connected)."""
    from ..fs import FileEntry
    mgr = manager_mod.manager
    if mgr is None:
        return []
    entries = []
    for account in mgr.accounts:
        state, message = mgr.status(account['id'])
        entry = FileEntry(account['name'], account['mount'], True, kind='cloud', special='cloud', subtitle=state_text(state, message, account['provider']))
        entry.ref = account['id']
        entries.append(entry)
    return entries


def open_account(pane, entry):
    """Click on a Cloud entry: open it when connected, otherwise connect first (or send the user to sign-in)."""
    mgr = get_manager()
    account_id = entry.ref
    state, _message = mgr.status(account_id)
    if state == 'mounted':
        pane.navigate(entry.path)
        return
    if state == 'unconfigured':
        pane.host.show_preferences()
        pane.host.flash('This account needs to be signed in: Preferences > Cloud')
        return
    pane.host.flash('Connecting' + f' {entry.name}…')

    def done(result):
        if result.ok:
            pane.host.flash(f'{entry.name} ' + 'connected')
            pane.navigate(entry.path)
        else:
            pane.host.flash_error(f'{entry.name}: {result.message}')
    mgr.connect(account_id, _main(done))


def place_actions(window, entry):
    """Context-menu actions for a Cloud entry in the sidebar: [(label, callback, style)]."""
    mgr = get_manager()
    state, _message = mgr.status(entry.ref)
    actions = []
    if state == 'mounted':
        actions.append(('Disconnect', lambda: mgr.disconnect(entry.ref, _main(lambda r: None if r.ok else window.flash_error(r.message))), ''))
    elif state in ('idle', 'failed'):
        actions.append(('Connect', lambda: mgr.connect(entry.ref, _main(lambda r: None if r.ok else window.flash_error(r.message))), ''))
    actions.append(('Cloud settings…', lambda: open_settings(window, entry.ref), ''))
    return actions


# ---------------------------------------------------------------------------------------------- small widget helpers
def _label(text, css='hive-props-value', wrap=True, selectable=False):
    label = Gtk.Label(label=text)
    label.set_xalign(0.0)
    label.set_wrap(wrap)
    label.set_selectable(selectable)
    if selectable:
        label.set_focusable(False)
    label.add_css_class(css)
    return label


def _button(text, callback, suggested=False):
    button = Gtk.Button(label=text)
    button.add_css_class('hive-dialog-button')
    if suggested:
        button.add_css_class('suggested')
    button.connect('clicked', lambda _b: callback())
    return button


def _entry(text='', placeholder='', secret=False, width=30):
    entry = Gtk.Entry()
    entry.set_text(text)
    entry.set_placeholder_text(placeholder)
    entry.set_width_chars(width)
    entry.add_css_class('hive-rename-entry')
    if secret:
        entry.set_visibility(False)
        entry.set_input_purpose(Gtk.InputPurpose.PASSWORD)
    return entry


def _line(box, text, widget):
    row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
    row.add_css_class('hive-prefs-row')
    label = _label(text)
    label.set_hexpand(True)
    row.append(label)
    widget.set_halign(Gtk.Align.END)
    widget.set_valign(Gtk.Align.CENTER)
    row.append(widget)
    box.append(row)
    return row


GOOGLE_CLIENT_HELP = 'https://rclone.org/drive/#making-your-own-client-id'


def _open_link(url):
    try:
        Gio.AppInfo.launch_default_for_uri(url, None)
    except Exception as exc:
        log_warn(f'open link: {exc!r}')


def _copy(text):
    try:
        Gdk.Display.get_default().get_clipboard().set_content(Gdk.ContentProvider.new_for_value(text))
    except Exception as exc:
        log_warn(f'copy: {exc!r}')


# ---------------------------------------------------------------------------------------------- tool check
class EnvironmentBox(Gtk.Box):
    """What is installed (rclone, FUSE, MEGAcmd), "Install missing tools…" (tools.py: no terminal) and "Check again"."""

    def __init__(self, on_change=None, prefs=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self._on_change = on_change
        self._prefs = prefs
        self.refresh(check=False)

    # ---- Flatpak: the tools run on the user's computer (cloud/host.py), after the user said yes
    def _remember_host(self, value):
        """Store the choice. The options dict is the one the settings use; asking a window to save writes it to the file."""
        runtime.options[host.OPTION] = bool(value)
        owner = getattr(self._prefs, '_host', None)
        if owner is None:
            root = self.get_root()
            owner = root.get_transient_for() if hasattr(root, 'get_transient_for') and root.get_transient_for() else root
        if hasattr(owner, 'options'):
            owner.options[host.OPTION] = bool(value)
        if hasattr(owner, 'save_config'):
            owner.save_config()
        host.forget()
        self.refresh(True)

    def _flatpak_card(self):
        self.append(_label(detect.install_hint('flatpak')))
        for line in ('Hive Manager starts rclone and fusermount on your computer instead of inside the sandbox.',
                     'Nothing else changes: browsing, thumbnails and everything else stay in the sandbox.',
                     'If a tool is missing, one button installs it for you. Your computer asks for your password, like any software installation.',
                     'You can switch it off again here whenever you like.'):
            self.append(_label('•  ' + line, css='hive-props-key'))
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row.append(_button('Turn on Cloud features', lambda: self._remember_host(True), suggested=True))
        self.append(row)

    def _flatpak_fix(self):
        self.append(_label(detect.install_hint('flatpak_host')))
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row.append(_button('Copy the command', lambda: _copy(host.OVERRIDE_COMMAND), suggested=True))
        row.append(_button('Check again', lambda: self.refresh(True)))
        row.append(_button('Turn off', lambda: self._remember_host(False)))
        self.append(row)

    def refresh(self, check=True):
        child = self.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self.remove(child)
            child = following
        if check:
            host.forget()
        mgr = get_manager()
        env = mgr.check_environment() if (check or mgr.env is None) else mgr.env
        if env.flatpak and not env.host_mode:
            self._flatpak_card()
            return
        if env.flatpak and env.host_error:
            self._flatpak_fix()
            return
        missing = False
        if env.ready('rclone'):
            version = '.'.join(str(n) for n in (env.rclone_version or ())) or '?'
            where = 'Hive Manager’s own copy' if env.own_rclone else env.rclone
            self.append(_label('rclone %s (%s) and FUSE 3 are installed. Cloud accounts can be connected.' % (version, where)))
            if not env.has_backend('mega'):
                missing = True
                self.append(_label(detect.install_hint('rclone_backend', env.distro), css='hive-props-key'))
        else:
            missing = True
            for code, text in detect_hints(env):
                self.append(_label(text))
        if env.megacmd:
            self.append(_label('MEGAcmd is installed (optional engine for MEGA, needed for two-factor accounts).', css='hive-props-key'))
        else:
            self.append(_label('MEGAcmd is not installed (optional: only needed for MEGA accounts with two-factor sign-in).', css='hive-props-key'))
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        label = 'Install missing tools…' if missing else ('Install MEGAcmd…' if not env.megacmd else 'Update rclone…' if env.own_rclone else '')
        if label:
            row.append(_button(label, lambda: open_installer(self, engine='rclone' if missing else ('megacmd' if not env.megacmd else 'rclone'),
                                                              provider='mega', on_done=lambda: self.refresh(True), update=not missing and bool(env.megacmd)),
                               suggested=missing))
        row.append(_button('Check again', lambda: self.refresh(True)))
        if env.host_mode:
            row.append(_button('Turn off Cloud features', lambda: self._remember_host(False)))
        self.append(row)
        if env.host_mode:
            self.append(_label('Cloud features are running through your computer (Flatpak). The tools above are the ones on your computer.', css='hive-props-key'))
        if self._on_change and check:
            self._on_change()


def detect_hints(env):
    hints = detect.hints(env)
    return hints or [('', 'Everything needed is installed.')]


# ---------------------------------------------------------------------------------------------- Preferences page
def build_page(prefs, box):
    """Preferences > Cloud (called by PreferencesWindow._build_cloud)."""
    mgr = get_manager()
    prefs._heading(box, 'Tools', first=True)
    box.append(EnvironmentBox(prefs=prefs))
    prefs._heading(box, 'Accounts')
    holder = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    box.append(holder)
    note = _label(('Hive Manager mounts your cloud storage as a normal folder using rclone. Passwords and sign-in tokens are kept in a private file '
                    '(mode 600) that only you can read; they are never written to logs or settings. Files are opened and copied as from any folder.'),
                  css='hive-props-key')
    box.append(note)

    def rebuild():
        child = holder.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            holder.remove(child)
            child = following
        if not mgr.accounts:
            holder.append(_label('No cloud accounts yet.', css='hive-props-key'))
        for account in mgr.accounts:
            holder.append(_account_row(prefs, account))
        holder.append(_button('Add cloud account…', lambda: AddAccountDialog(prefs, rebuild).present(), suggested=True))
    rebuild()
    add_listener(rebuild)
    prefs.connect('close-request', lambda *_a: (remove_listener(rebuild), False)[1])
    prefs._heading(box, 'What Hive Manager loads from cloud folders')
    box.append(_label(('Listing a folder is done by rclone and depends on your connection and the provider. These options decide what Hive reads on top of that: '
                        'each of them downloads file contents or asks the provider for more. Fewer items means less data and fewer provider requests, '
                        'but it does not make the listing itself faster.'), css='hive-props-key'))
    prefs._choice(box, 'cloud_thumbnails', ['never', 'cached-only', 'always'],
                  lambda v: {'never': 'Never: no pictures (saves downloads and data)',
                             'cached-only': 'Only when the system already has the picture',
                             'always': 'Always: downloads each image to make a thumbnail (slow, uses data)'}[v], behaviour=True)
    prefs._choice(box, 'cloud_previews', ['never', 'small', 'always'],
                  lambda v: {'never': 'Never: the inspector shows details only',
                             'small': 'Small images and text (up to 1 MB)',
                             'always': 'Always: downloads the file to show a preview'}[v], behaviour=True)
    prefs._switch(box, 'cloud_folder_info', 'Item counts, folder statistics and Git info', behaviour=True)
    prefs._choice(box, 'cloud_search', ['folder', 'deep'],
                  lambda v: {'folder': 'Only the open folder', 'deep': 'Include sub-folders (slow, many requests)'}[v], behaviour=True)
    prefs._switch(box, 'cloud_warm', 'Read the top folder in the background after connecting', behaviour=True)
    prefs._heading(box, 'Remembered folder listings')
    box.append(_label(('Hive Manager keeps the names, sizes and dates of the cloud folders you opened (never file contents) in a private file on this computer. '
                        'A folder you opened before appears at once, also after a restart, and is refreshed in the background. The oldest folders are '
                        'dropped when the limit is reached.'), css='hive-props-key'))
    prefs._choice(box, 'cloud_meta_cache', ['off', '25', '100', '500', '2000'],
                  lambda v: 'Off' if v == 'off' else f'{v} MB', behaviour=True)
    usage = _label('', css='hive-props-key')

    def show_usage():
        from . import metacache
        size, count = metacache.cache.usage()
        usage.set_text('Stored: %(n)d folders, %(mb).1f MB' % {'n': count, 'mb': size / (1024 * 1024)})
    show_usage()
    box.append(usage)
    box.append(_button('Forget remembered listings', lambda: (__import__('hivemanager.cloud.metacache', fromlist=['x']).cache.clear(), show_usage())))
    prefs._heading(box, 'Hive Manager’s file cache')
    box.append(_label(('Copies of cloud files that Hive Manager downloads itself, for opening, previews and thumbnails. It is separate from rclone’s own cache '
                        '(the per-account “Local cache”, which only buffers what programs read and write in the folder). When the limit is reached the '
                        'least recently used copies are removed. Copies are stored read-only in a private folder on this computer, unencrypted.'),
                      css='hive-props-key'))

    def size_name(value):
        if value == 'off':
            return 'Off'
        megabytes = int(value)
        return f'{megabytes // 1024} GB' if megabytes >= 1024 else f'{megabytes} MB'
    prefs._choice(box, 'cloud_file_cache', ['off', '256', '1024', '5120', '20480', '51200'], size_name, behaviour=True)
    prefs._choice(box, 'cloud_open_mode', ['smart', 'cached', 'direct'],
                  lambda v: {'smart': 'Smart: pictures, sound, video and PDF up to 200 MB',
                             'cached': 'Every file (opens as a read-only copy: you cannot save changes to the cloud)',
                             'direct': 'Never: open files straight from the cloud folder'}[v], behaviour=True)
    prefs._switch(box, 'cloud_file_cache_clear_on_quit', 'Empty the file cache when Hive Manager quits', behaviour=True)
    file_usage = _label('', css='hive-props-key')

    def show_file_usage():
        from . import filecache
        size, count = filecache.cache.usage()
        file_usage.set_text('In the file cache: %(n)d files, %(mb).1f MB' % {'n': count, 'mb': size / (1024 * 1024)})
    show_file_usage()
    box.append(file_usage)
    box.append(_button('Empty the file cache', lambda: (__import__('hivemanager.cloud.filecache', fromlist=['x']).cache.clear(), show_file_usage())))
    prefs._reset_footer(box, 'cloud')


def _account_row(prefs, account):
    mgr = get_manager()
    state, message = mgr.status(account['id'])
    frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
    frame.add_css_class('hive-prefs-row')
    head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
    title = _label(account['name'], css='hive-props-title')
    title.set_hexpand(True)
    head.append(title)
    head.append(_label(state_text(state, '', account['provider']), css='hive-props-key', wrap=True))
    frame.append(head)
    if message:
        frame.append(_label(message, css='hive-props-key'))
    frame.append(_label(f"{providers.PROVIDERS[account['provider']]['title']} → {account['mount']}", css='hive-props-key'))
    if account['provider'] == 'gdrive' and not rclonecfg.read(mgr.config_file()).get(account['remote'], {}).get('client_id'):
        frame.append(_label('Using rclone’s shared Google key: slower and sometimes blocked. Settings → “Sign in again…” lets you use your own client ID.',
                            css='hive-props-key'))
    buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    if state == 'mounted':
        buttons.append(_button('Disconnect', lambda a=account['id']: mgr.disconnect(a, _main(lambda r: None))))
    elif state == 'unconfigured':
        buttons.append(_button('Sign in…', lambda a=account: SignInDialog(prefs, a)))
    elif state in ('idle', 'failed'):
        buttons.append(_button('Connect', lambda a=account['id']: mgr.connect(a, _main(lambda r: None if r.ok else prefs._tell(r.message, True)))))
    buttons.append(_button('Settings…', lambda a=account['id']: open_settings(prefs, a)))
    frame.append(buttons)
    return frame


# ---------------------------------------------------------------------------------------------- dialogs
class _Dialog(Gtk.Window):
    def __init__(self, parent, title, width=460):
        super().__init__(title=title)
        try:
            self.set_transient_for(parent if isinstance(parent, Gtk.Window) else parent.get_root())
        except Exception:
            pass
        self.set_modal(True)
        self.set_resizable(False)
        self.set_default_size(width, -1)
        self.add_css_class('hive-props')
        self.add_css_class('hive-solid')              # opaque: on a glass theme the page behind showed through
        compact_titlebar(self)
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.body.add_css_class('hive-props-body')
        self.set_child(self.body)
        keys = Gtk.EventControllerKey.new()
        keys.connect('key-pressed', lambda c, k, kc, s: (self.close(), True)[1] if k == Gdk.KEY_Escape else False)
        self.add_controller(keys)
        dialogkeys.install_enter_default(self)         # Enter = the main button (Sign in / Add / Install / Close)

    def clear(self):
        child = self.body.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self.body.remove(child)
            child = following


class AddAccountDialog(_Dialog):
    """Provider -> details -> sign in. All validation happens in manager.add() and accounts.check_mount_dir()."""

    def __init__(self, parent, on_done=None):
        super().__init__(parent, 'Add cloud account')
        self._parent, self._on_done, self._signin = parent, on_done, None
        self._account = None
        self._choose_provider()

    def _choose_provider(self):
        self.clear()
        self.body.append(_label('Choose a service', css='hive-props-title'))
        for key in providers.CURATED:
            self.body.append(_button(providers.PROVIDERS[key]['title'], lambda k=key: self._form(k)))
        self.body.append(_label('Anything else rclone supports can be added as an existing rclone remote (advanced).', css='hive-props-key'))
        self.body.append(_button('Advanced: use an existing rclone remote', lambda: self._form('custom')))
        env = EnvironmentBox()
        self.body.append(env)

    def _form(self, provider):
        self.clear()
        spec = providers.PROVIDERS[provider]
        self._provider = provider
        self.body.append(_label(spec['title'], css='hive-props-title'))
        self._name = _entry(spec['default_name'])
        _line(self.body, 'Name', self._name)
        self._mount = _entry(providers.default_mount(spec['default_name']), width=34)
        _line(self.body, 'Folder', self._mount)
        self._name.connect('changed', lambda e: self._mount.set_text(providers.default_mount(e.get_text())))
        self._ro = Toggle(False)
        _line(self.body, 'Read-only (cannot change or delete files)', self._ro)
        self._engine = 'rclone'
        self._client_id = self._client_secret = self._email = self._password = self._remote = None
        self._values = {}
        auth = spec['auth']
        if auth == 'oauth':
            self.body.append(_label('Your web browser opens so you can sign in. Hive Manager never sees your password.', css='hive-props-key'))
            if spec.get('own_client'):
                known_id, known_secret = get_manager().known_google_client()
                self.body.append(_label('Use my own Google client (recommended)', css='hive-props-title'))
                self.body.append(_label(('rclone’s built-in key is shared by thousands of people. Google sometimes blocks it (“Access blocked: rate_limit_exceeded”) '
                                          'and it makes Drive slow. A personal client ID is free and fixes both. In Google Cloud Console: create a project, enable '
                                          'the Google Drive API, create an OAuth client of type “Desktop app”, and set the consent screen to “In production” '
                                          '(in “Testing” the sign-in expires after 7 days).'), css='hive-props-key'))
                self._client_id = _entry(known_id, placeholder='Client ID')
                self._client_secret = _entry(known_secret, placeholder='Client secret', secret=True)
                _line(self.body, 'Client ID', self._client_id)
                _line(self.body, 'Client secret', self._client_secret)
                self.body.append(_button('How to create one…', lambda: _open_link(GOOGLE_CLIENT_HELP)))
        elif auth == 'user_password':
            from ..prefs import Choice
            env = get_manager().env or get_manager().check_environment()
            self._engine = 'megacmd' if (not env.rclone and env.megacmd) else 'rclone'
            engine = Choice(['rclone', 'megacmd'], ['rclone (recommended)', 'MEGAcmd (two-factor sign-in, keeps its own file list)'],
                            self._engine_changed)
            engine.set(self._engine)
            _line(self.body, 'Connect with', engine.button)
            self._email = _entry(placeholder='name@example.com')
            self._password = _entry(secret=True)
            self._code = _entry(placeholder='6-digit code from your authenticator app', width=24)
            self._code_wanted = False                     # the code row appears only after MEGA asked for a second factor
            self._cred_rows = [_line(self.body, 'E-mail', self._email), _line(self.body, 'Password', self._password)]
            self._code_row = _line(self.body, 'Two-factor code', self._code)
            self._mega_note = _label('', css='hive-props-key')
            self.body.append(self._mega_note)
            self._mega_check = _button('Check MEGAcmd', self._check_megacmd)
            self.body.append(self._mega_check)
        elif auth == 'fields':
            from ..prefs import Choice
            for key, label, kind, _required, extra in spec['fields']:
                if kind == 'choice':
                    choice = Choice(list(extra), list(extra), lambda v, k=key: self._values.__setitem__(k, v))
                    choice.set(extra[0])
                    self._values[key] = extra[0]
                    _line(self.body, label, choice.button)
                else:
                    widget = _entry(str(extra or ''), secret=kind in ('secret', 'obscured'))
                    self._values[key] = widget
                    _line(self.body, label, widget)
        else:
            self._remote = _entry(placeholder='Remote name from your rclone config')
            _line(self.body, 'Remote', self._remote)
            self.body.append(_label('The remote must exist in Hive Manager’s private rclone config; sign-in is not handled here.', css='hive-props-key'))
        self._tools_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.body.append(self._tools_box)
        self._status = _label('', css='hive-props-key')
        self.body.append(self._status)
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row.set_halign(Gtk.Align.END)
        row.append(_button('Back', self._choose_provider))
        self._go = _button('Add' if auth == 'existing_remote' else 'Sign in' if auth != 'fields' else 'Connect', self._submit, suggested=True)
        row.append(self._go)
        self.body.append(row)
        if auth == 'user_password':
            self._engine_changed(self._engine)
        else:
            self._tools_hint('rclone')

    def _engine_changed(self, value):
        """rclone: e-mail + password (stored obscured in the private file); cannot do two-factor accounts. MEGAcmd: the same form plus the
        two-factor code; Hive signs MEGAcmd in itself (no terminal needed)."""
        self._engine = value
        on = value == 'megacmd'
        self._code_row.set_visible(on and self._code_wanted)
        self._mega_check.set_visible(on)
        self._mega_note.set_text(('MEGAcmd keeps your file list between sessions, so big accounts open faster. Enter your e-mail and password; '
                                   'if your account uses two-factor sign-in, Hive asks for the code after that.')
                                 if on else 'rclone logs in itself. It cannot use accounts with two-factor sign-in: choose MEGAcmd for those.')
        self._tools_hint(value)

    def _tools_hint(self, engine):
        """A missing tool for the chosen engine is named under the form, with the button that installs it (no terminal needed)."""
        holder = getattr(self, '_tools_box', None)
        if holder is None:
            return
        child = holder.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            holder.remove(child)
            child = following
        mgr = get_manager()
        env = mgr.env or mgr.check_environment()
        problems = env.problems(engine, provider=getattr(self, '_provider', ''))
        if not problems:
            return
        holder.append(_label(detect.install_hint(problems[0], env.distro), css='hive-props-key'))
        holder.append(_button('Install missing tools…', lambda: open_installer(self, engine=engine, provider=self._provider,
                                                                                   on_done=lambda: self._tools_hint(self._engine))))

    def _check_megacmd(self):
        self._say('Checking MEGAcmd…')
        get_manager().check_megacmd(_main(lambda r: self._say(r.message)))

    def _say(self, text, error=False):
        self._status.set_text(text)

    def _form_values(self):
        """{key: text} of a 'fields' provider; the root/bucket field is returned separately."""
        values = {}
        for key, widget in self._values.items():
            values[key] = widget if isinstance(widget, str) else widget.get_text().strip()
        return values

    def _submit(self):
        mgr = get_manager()
        provider = self._provider
        spec = providers.PROVIDERS[provider]
        values = self._form_values() if spec['auth'] == 'fields' else {}
        if provider == 'mega' and not (self._email.get_text().strip() and self._password.get_text()):
            self._say('Enter your e-mail and password.')
            return
        if spec['auth'] == 'oauth' and self._client_id is not None and bool(self._client_id.get_text().strip()) != bool(self._client_secret.get_text().strip()):
            self._say('Enter both the client ID and the client secret, or leave both empty.')
            return
        if spec['auth'] == 'fields':
            for key, label, kind, required, _extra in spec['fields']:
                if required and not values.get(key):
                    self._say('Please fill in: %s' % label)
                    return
        if self._account is not None and provider == 'mega' and self._account['engine'] == self._engine:
            account = self._account                     # asked for a two-factor code before: same account, try again with the code
        else:
            account, error = mgr.add(provider, self._name.get_text(), engine=self._engine, mount=self._mount.get_text().strip(),
                                     read_only=self._ro.get_active(), remote=(self._remote.get_text().strip() if self._remote else ''),
                                     root=values.pop('root', ''))
            if account is None:
                self._say(error)
                return
        self._account = account
        env = mgr.check_environment()
        problems = env.problems(account['engine'], provider=provider)
        if problems:
            self._abort(detect.install_hint(problems[0], env.distro))
            self._tools_hint(account['engine'])
            return
        self._go.set_sensitive(False)
        auth = spec['auth']
        if auth == 'oauth':
            self._say('Waiting for you to sign in in your browser…\n' + 'If the provider shows an “Access blocked / rate limit” page, cancel and use your own client ID (Google Drive).')
            self._cancel = _button('Cancel sign-in', self._cancel_signin)
            self.body.append(self._cancel)
            cid = self._client_id.get_text().strip() if self._client_id is not None else ''
            secret = self._client_secret.get_text().strip() if self._client_secret is not None else ''
            self._signin = mgr.sign_in_oauth(account, cid, secret, on_url=_main(self._show_url), on_done=_main(self._signed_in))
        elif auth == 'fields':
            self._say('Connecting…')
            mgr.sign_in_fields(account, values, on_done=_main(self._signed_in))
            for key, widget in self._values.items():
                if not isinstance(widget, str):
                    widget.set_text('')                  # secrets do not stay in the form
        elif provider == 'mega' and account['engine'] == 'rclone':
            self._say('Signing in…')
            email, password = self._email.get_text().strip(), self._password.get_text()
            self._password.set_text('')
            mgr.sign_in_mega(account, email, password, on_done=_main(self._signed_in))
        elif provider == 'mega':
            self._say('Signing in with MEGAcmd…')
            email, password, code = self._email.get_text().strip(), self._password.get_text(), self._code.get_text().strip()
            self._code.set_text('')                    # the password stays until the sign-in is done: a code may be asked for next
            mgr.sign_in_megacmd(account, email, password, code, on_done=_main(self._signed_in))
        else:
            self._signed_in(controller.Result(True))

    def _cancel_signin(self):
        if self._signin is not None and not self._signin.done:
            self._signin.cancel()
        self._abort('Sign-in cancelled.')

    def _show_url(self, url):
        self._say('Waiting for you to sign in in your browser…\n' + 'If it did not open, copy this link:' + ' ' + url + '\n' + 'If Google shows “Access blocked: rate_limit_exceeded”, cancel and use your own client ID.')
        self.body.append(_button('Copy link', lambda: _copy(url)))

    def _signed_in(self, result):
        mgr = get_manager()
        if not result.ok and result.code in ('needs_code', 'bad_code') and self._account is not None:
            self._say(result.message)                    # keep the account: the user only has to type the code and press the button again
            self._code_wanted = True
            self._code_row.set_visible(True)
            self._go.set_sensitive(True)
            self._code.grab_focus()
            return
        if self._password is not None:
            self._password.set_text('')
        if not result.ok:
            self._abort(result.message or 'Sign-in failed.')
            return
        self._say('Signed in. Connecting…')
        mgr.connect(self._account['id'], _main(self._connected))

    def _connected(self, result):
        if self._on_done:
            self._on_done()
        _changed()
        if result.ok:
            self.close()
        else:
            self._say('Signed in, but connecting failed: %s' % result.message)
            self._go.set_sensitive(True)

    def _abort(self, message):
        """Sign-in failed or was cancelled: forget the half-made account so nothing stays behind."""
        mgr = get_manager()
        if self._account is not None:
            mgr.remove(self._account['id'])
            self._account = None
        self._say(message)
        self._go.set_sensitive(True)
        if self._on_done:
            self._on_done()
        _changed()

    def do_close_request(self):
        if self._signin is not None and not self._signin.done:
            self._signin.cancel()                  # frees port 53682
        return False


class SignInDialog(_Dialog):
    """Sign in again for an existing account (expired token, changed password, switch to your own Google client)."""

    def __init__(self, parent, account):
        super().__init__(parent, 'Sign in')
        self._account = account
        self._handle = None
        self._client_id = self._client_secret = None
        spec = providers.PROVIDERS[account['provider']]
        self.body.append(_label(account['name'], css='hive-props-title'))
        self._status = _label('', css='hive-props-key')
        if account['provider'] == 'mega':
            self._email = _entry(placeholder='name@example.com')
            self._password = _entry(secret=True)
            self._code = _entry(placeholder='6-digit code from your authenticator app', width=24)
            _line(self.body, 'E-mail', self._email)
            _line(self.body, 'Password', self._password)
            self._code_row = _line(self.body, 'Two-factor code', self._code)
            self._code_row.set_visible(False)          # shown only after MEGA asked for a second factor
            self.body.append(self._status)
            self.body.append(_button('Sign in', self._mega, suggested=True))
        elif spec['auth'] == 'oauth':
            self.body.append(_label('Your browser opens to sign in.', css='hive-props-key'))
            if spec.get('own_client'):
                known_id, known_secret = get_manager().known_google_client()
                self._client_id = _entry(known_id, placeholder='Client ID (recommended)')
                self._client_secret = _entry(known_secret, placeholder='Client secret', secret=True)
                _line(self.body, 'Client ID', self._client_id)
                _line(self.body, 'Client secret', self._client_secret)
                self.body.append(_button('How to create one…', lambda: _open_link(GOOGLE_CLIENT_HELP)))
            self.body.append(self._status)
            self.body.append(_button('Open browser', self._oauth, suggested=True))
        else:
            self.body.append(_label('To change the password or keys, remove the account and add it again.', css='hive-props-key'))
        self.present()

    def _mega(self):
        email, password = self._email.get_text().strip(), self._password.get_text()
        if not (email and password):
            self._status.set_text('Enter your e-mail and password.')
            return
        self._status.set_text('Signing in…')
        if self._account['engine'] == 'megacmd':
            code = self._code.get_text().strip()
            self._code.set_text('')
            get_manager().sign_in_megacmd(self._account, email, password, code, on_done=_main(self._done))
        else:
            get_manager().sign_in_mega(self._account, email, password, on_done=_main(self._done))

    def _oauth(self):
        cid = self._client_id.get_text().strip() if self._client_id is not None else ''
        secret = self._client_secret.get_text().strip() if self._client_secret is not None else ''
        if bool(cid) != bool(secret):
            self._status.set_text('Enter both the client ID and the client secret, or leave both empty.')
            return
        self._status.set_text('Waiting for you to sign in in your browser…')
        self._handle = get_manager().sign_in_oauth(self._account, cid, secret,
                                                   on_url=_main(lambda u: self._status.set_text('If it did not open, copy this link: ' + u)),
                                                   on_done=_main(self._done))

    def _done(self, result):
        _changed()
        if not result.ok and result.code in ('needs_code', 'bad_code') and self._account['engine'] == 'megacmd':
            self._status.set_text(result.message)       # password kept: only the code is missing
            self._code_row.set_visible(True)
            self._code.grab_focus()
            return
        if self._account['provider'] == 'mega':
            self._password.set_text('')
        if result.ok:
            self.close()
        else:
            self._status.set_text(result.message)

    def do_close_request(self):
        if self._handle is not None and not self._handle.done:
            self._handle.cancel()
        return False


def open_installer(parent, engine='rclone', provider='', on_done=None, update=False):
    ToolsDialog(parent, engine, provider, on_done, update).present()


class ToolsDialog(_Dialog):
    """"Install missing tools": works out what this system lacks for the engine, shows the plan (what comes from where, which steps ask
    for the password), installs on request and reports. tools.py does the work in a worker thread."""

    def __init__(self, parent, engine='rclone', provider='', on_done=None, update=False):
        super().__init__(parent, 'Install missing tools', width=520)
        self._engine, self._provider, self._on_done, self._update = engine, provider, on_done, update
        self._installer = None
        self.body.append(_label('Install missing tools', css='hive-props-title'))
        self._list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.body.append(self._list)
        self._status = _label('Checking what this system needs…', css='hive-props-key')
        self.body.append(self._status)
        self._details = _label('', css='hive-props-key', selectable=True)
        self._expander = Gtk.Expander(label='Details')
        self._expander.set_child(self._details)
        self._expander.set_visible(False)
        self.body.append(self._expander)
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row.set_halign(Gtk.Align.END)
        self._close = _button('Close', self.close)
        row.append(self._close)
        self._go = _button('Install', self._install, suggested=True)
        self._go.set_sensitive(False)
        self._go.set_visible(False)                         # appears only when there is something to install
        row.append(self._go)
        self.body.append(row)
        self._steps = []
        self._plan()

    def _plan(self, keep_status=False):
        from . import tools
        engine, provider, update = self._engine, self._provider, self._update

        def job():
            env = get_manager().check_environment()
            wanted = tools.needed_tools(env, engine, provider, want_megacmd=True)
            uptodate = None
            if update and 'rclone' not in wanted and engine == 'rclone':
                # "Update rclone": only when rclone.org has a newer version than the one in use (it used to offer the same install again
                # and again, which looked like a loop)
                latest = tools.latest_rclone_version()
                if latest is None or env.rclone_version is None or latest > tuple(env.rclone_version):
                    wanted.insert(0, 'rclone')
                else:
                    uptodate = '.'.join(str(n) for n in latest)
            source = tools.resolve_megacmd(env) if 'megacmd' in wanted else None
            steps = tools.plan(env, wanted, source, mega_sources=tools.existing_mega_sources(env) if 'megacmd' in wanted else None)
            for step in steps:
                if step.tool == 'megacmd' and step.method in ('package', 'local'):
                    step.chosen = engine == 'megacmd'          # optional unless the MEGAcmd engine was chosen
            GLib.idle_add(lambda: (self._show(env, steps, keep_status, uptodate), False)[1])
        import threading
        threading.Thread(target=job, daemon=True).start()

    def _show(self, env, steps, keep_status=False, uptodate=None):
        child = self._list.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self._list.remove(child)
            child = following
        self._steps = steps
        installable = [s for s in steps if s.method in ('official', 'package', 'local', 'clean')]
        self._go.set_visible(bool(installable))
        if not installable:
            # nothing (more) to do: say what IS installed, hide Install and make Close the main button
            rows = [('rclone', ('version %s' % '.'.join(str(n) for n in (env.rclone_version or ())) if env.rclone_version else '')
                     + (' · ' + ('Hive Manager’s own copy' if env.own_rclone else env.rclone) if env.rclone else ''), bool(env.rclone)),
                    ('FUSE 3', env.fusermount or '', bool(env.fusermount and env.dev_fuse)),
                    ('MEGAcmd (optional)', env.megacmd or '', bool(env.megacmd))]
            for title, detail, present in rows:
                card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                card.add_css_class('hive-card')
                card.append(_label(('✓ ' if present else '– ') + title + ('' if present else ' — not installed'), css='hive-props-value'))
                if present and detail:
                    card.append(_label(detail, css='hive-props-key'))
                self._list.append(card)
            for step in steps:                                # unavailable / manual steps still explain themselves
                card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                card.add_css_class('hive-card')
                card.append(_label(step.title, css='hive-props-value'))
                card.append(_label(step.detail, css='hive-props-key'))
                self._list.append(card)
            if uptodate:
                self._status.set_text('rclone %s is the latest version: nothing to update.' % uptodate)
            elif not keep_status:
                self._status.set_text('Everything that Hive Manager needs is installed.')
            self._close.add_css_class('suggested')
            return
        self._close.remove_css_class('suggested')
        for step in steps:
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            card.add_css_class('hive-card')
            if step.method in ('official', 'package', 'local', 'clean'):
                toggle = Toggle(step.chosen, on_change=lambda t, s=step: (setattr(s, 'chosen', t.get_active()), self._update_go()))
                _line(card, step.title, toggle)
            else:
                card.append(_label(step.title, css='hive-props-value'))
            card.append(_label(step.detail, css='hive-props-key'))
            self._list.append(card)
        self._status.set_text('Choose what to install. Steps that change the system ask for your password once.')
        self._update_go()

    def _update_go(self):
        self._go.set_sensitive(self._installer is None and any(s.chosen and s.method in ('official', 'package', 'local', 'clean') for s in self._steps))

    def _install(self):
        from . import tools
        env = get_manager().env or get_manager().check_environment()
        self._installer = tools.Installer(env, self._steps)
        self._go.set_sensitive(False)
        self._status.set_text('Installing…')
        self._installer.start(lambda text: GLib.idle_add(lambda: (self._status.set_text(text), False)[1]),
                              lambda ok, message, details: GLib.idle_add(lambda: (self._finished(ok, message, details), False)[1]))

    def _finished(self, ok, message, details):
        self._installer = None
        self._update = False                            # what was asked for is done: do not offer the same step again
        get_manager().tools_changed()
        self._status.set_text(('✓ ' + (message or 'Done.')) if ok else (message or 'Installing failed.'))
        self._details.set_text(details or '')
        self._expander.set_visible(bool(details))
        if self._on_done:
            self._on_done()
        _changed()
        if ok:
            self._plan(keep_status=True)                  # show what is installed / still missing, keep the result line above
        else:
            self._update_go()                             # let the person try again

    def do_close_request(self):
        if self._installer is not None:
            self._installer.cancel.set()                  # a running package manager is not interrupted; downloads stop
        return False


def open_settings(parent, account_id):
    AccountSettings(parent, account_id).present()


class AccountSettings(_Dialog):
    """Per-account options (read-only, keep connected, connect at start, cache, thumbnails, folder, remove)."""

    def __init__(self, parent, account_id):
        super().__init__(parent, 'Cloud account')
        from ..prefs import Choice
        mgr = get_manager()
        self._mgr, self._id = mgr, account_id
        account = acc.find(mgr.accounts, account_id)
        if account is None:
            self.body.append(_label('This account no longer exists.'))
            return
        busy = mgr.status(account_id)[0] in ('mounted', 'starting', 'stopping')
        self.body.append(_label(account['name'], css='hive-props-title'))
        if busy:
            self.body.append(_label('Disconnect the account to change the folder or read-only mode. Other changes apply the next time it connects.', css='hive-props-key'))
        self._ro = Toggle(account['read_only'], on_change=lambda t: self._set(read_only=t.get_active()))
        self._ro.set_sensitive(not busy)
        _line(self.body, 'Read-only', self._ro)
        _line(self.body, 'Keep connected after Hive Manager closes', Toggle(account['keep_connected'], on_change=lambda t: self._set(keep_connected=t.get_active())))
        _line(self.body, 'Connect when Hive Manager starts', Toggle(account['connect_on_start'], on_change=lambda t: self._set(connect_on_start=t.get_active())))
        cache = Choice(list(providers.CACHE_LEVELS), ['Automatic', 'Light (least disk)', 'Balanced', 'Full (fastest)'],
                       lambda v: self._set(cache=v))
        cache.set(account['cache'])
        _line(self.body, 'Local cache', cache.button)
        thumbs = Choice(['default', 'never', 'cached-only', 'always'], ['Follow the default', 'Never', 'Only cached', 'Always'],
                        lambda v: self._set(thumbnails=v))
        thumbs.set(account['thumbnails'])
        _line(self.body, 'Thumbnails', thumbs.button)
        refresh = Choice(list(providers.REFRESH_LEVELS), ['Automatic', 'Always fresh (1 minute)', 'Fast (24 hours, may miss changes made elsewhere)'],
                         lambda v: self._set(refresh=v))
        refresh.set(account['refresh'])
        _line(self.body, 'Reuse folder listings for', refresh.button)
        if account['provider'] in ('gdrive', 'onedrive', 'dropbox', 'box'):
            prefetch = Choice(list(providers.PREFETCH_LEVELS), ['Automatic', 'On: load the folder tree after connecting', 'Off'],
                              lambda v: self._set(prefetch=v))
            prefetch.set(account['prefetch'])
            _line(self.body, 'Pre-load folders in the background', prefetch.button)
        if account['provider'] == 'mega':
            engine = Choice(['rclone', 'megacmd'], ['rclone', 'MEGAcmd'], lambda v: self._set(engine=v))
            engine.set(account['engine'])
            engine.button.set_sensitive(not busy)
            _line(self.body, 'Connect with', engine.button)
        folder = _entry(account['mount'], width=34)
        folder.set_sensitive(not busy)
        folder.connect('changed', lambda e: self._pending_mount(e.get_text()))
        _line(self.body, 'Folder', folder)
        self._status = _label('', css='hive-props-key')
        self.body.append(self._status)
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row.append(_button('Test connection', self._test))
        if providers.PROVIDERS[account['provider']]['auth'] in ('oauth', 'user_password'):
            row.append(_button('Sign in again…', lambda: SignInDialog(self, account)))
        row.append(_button('Remove account', self._remove))
        self.body.append(row)

    def _set(self, **changes):
        self._mgr.update(self._id, **changes)
        if 'thumbnails' in changes or 'read_only' in changes:
            from . import policy
            policy.set_overrides({a['mount']: a['thumbnails'] for a in self._mgr.accounts})
        _changed()

    def _pending_mount(self, text):
        check = acc.check_mount_dir(text, other_mounts=[a['mount'] for a in self._mgr.accounts if a['id'] != self._id])
        self._status.set_text('' if check else check.message)
        if check:
            self._set(mount=os.path.abspath(os.path.expanduser(text)))

    def _test(self):
        self._status.set_text('Testing…')
        self._mgr.test_connection(self._id, _main(lambda r: self._status.set_text(r.message or 'The connection works.')))

    def _remove(self):
        self._status.set_text('Removing…')

        def done(result):
            _changed()
            if result.ok:
                self.close()
            else:
                self._status.set_text(result.message)
        if not self._mgr.remove(self._id, _main(done)):
            self._status.set_text('Busy, try again in a moment.')
