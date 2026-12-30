# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Application object, settings shared by all windows, the stylesheet manager and the command line. The window lives in window.py,
# the browsing logic in pane.py.

import json
import os
import string
import sys

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Gdk', '4.0')
from gi.repository import Gdk, Gio, GLib, GObject, Gtk  # noqa: E402

from . import single, APP_ID, __version__, config, fs  # noqa: E402
from . import shapes as S  # noqa: E402
from .log import log_error, log_info  # noqa: E402
from . import surfaces  # noqa: E402
from .perflog import perf  # noqa: E402
from .presets import apply_preset  # noqa: E402
from .themes import DENSITY, PADDING  # noqa: E402

DANGER = [0.97, 0.45, 0.45]


# ============================================================================ styling
_TEMPLATE = {}


def _load_css_template():
    """The stylesheet template, read once (every look change used to re-read and re-parse the file)."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'style.css')
    stamp = os.path.getmtime(path)
    if _TEMPLATE.get('stamp') != stamp:
        with open(path, encoding='utf-8') as handle:
            _TEMPLATE['template'] = string.Template(handle.read())
        _TEMPLATE['stamp'] = stamp
    return _TEMPLATE['template']


def padding_vars(options):
    """$p1 … $p40 = that many pixels times the Padding choice (ui_padding), rounded; style.css uses them for the inner spacing of
    bars, rows, menus, cards and dialogs (not for tiny icon buttons, whose size is fixed)."""
    factor = PADDING.get((options or {}).get('ui_padding', 'normal'), 1.0)
    return {f'p{n}': f'{max(0, int(round(n * factor)))}px' for n in range(1, 41)}


def build_css(palette, options=None):
    """Theme colours + interface options -> a CSS string for the chrome (the canvas draws its own colours)."""
    options = options or {}
    radius = int(max(0, min(20, options.get('ui_radius', 10))))
    row_h, _icon = DENSITY.get(options.get('ui_density', 'comfortable'), DENSITY['comfortable'])
    bg = palette['backdrop']
    fg = palette['fg']
    accent = palette['accent']
    surface = palette['surface']
    rgba = S.css_rgba
    al = surfaces.alphas(options)
    values = {
        'bg': rgba(bg, al['window']), 'bg_in': rgba(bg, al['inner']), 'fg': rgba(fg), 'accent': rgba(accent), 'accent_fg': rgba(palette['accent_fg']),
        'surface': rgba(surface, al['panel']), 'surface_a93': rgba(surface, al['panel']), 'surface_a60': rgba(S.mix(surface, bg, 0.4), al['panel']),
        'menu_shadow': 'rgba(0, 0, 0, 0.45)' if palette['dark'] else 'rgba(20, 30, 60, 0.20)',
        'fg_a05': rgba(fg, 0.05), 'fg_a08': rgba(fg, 0.08), 'fg_a12': rgba(fg, 0.12), 'fg_a25': rgba(fg, 0.25),
        'fg_a45': rgba(fg, 0.45), 'fg_a65': rgba(fg, 0.65),
        'accent_a18': rgba(accent, 0.18), 'accent_a35': rgba(accent, 0.35),
        'danger': rgba(DANGER), 'danger_a22': rgba(DANGER, 0.22),
        'fg_a03': rgba(fg, 0.03), 'accent_a10': rgba(accent, 0.10), 'accent_a25': rgba(accent, 0.25),
        'side_bg': rgba(S.mix(surface, bg, 0.55), al['side']), 'bar_bg': rgba(S.mix(surface, bg, 0.7), al['side']),
        'r': f'{radius}px', 'r_s': f'{max(0, radius - 2)}px', 'r_l': f'{radius + 2}px',
        'font_px': f"{int(max(11, min(17, options.get('ui_font_size', 13))))}px",
        'font_sm': f"{int(max(10, min(17, options.get('ui_font_size', 13))) - 1)}px",
        'row_h': f'{row_h}px', 'ctl_h': f'{row_h - 4}px', 'seg_h': f'{row_h - 8}px', 'place_h': f'{row_h - 2}px', 'tree_h': f'{row_h - 6}px',
        'pad_s': f'{max(4, row_h // 6)}px', 'pad_m': f'{max(8, row_h // 3)}px', 'pad_l': f'{max(12, row_h // 2)}px',
        # control heights follow the row height (were fixed 30-36 px): Spacing changes every bar, button and tab together
        'btn_h': f'{row_h}px', 'tab_h': f'{max(22, row_h - 2)}px', 'choice_h': f'{max(22, row_h - 2)}px', 'head_h': f'{max(20, row_h - 4)}px',
        'mini_h': f'{max(20, row_h - 6)}px', 'prow_h': f'{max(36, row_h + 16)}px',
    }
    values.update(padding_vars(options))
    from . import animations as A
    values.update(A.css_vars(options))
    from . import uicolors
    values.update(uicolors.derive(palette, options, al))
    values['surface_css'] = surfaces.gradient_css(palette, options)
    values['guard_css'] = surfaces.guard_css(options)
    step = int(values['row_step'])
    values['row_delays'] = '\n'.join(f'.hive-row-d{i} {{ animation-delay: {i * step}ms; }}' for i in range(A.ROW_MAX))
    return _load_css_template().safe_substitute(values)


class StyleManager:
    """One CssProvider for the whole app. The colour scheme is only touched when it really changes, and with the modern
    GtkSettings:gtk-interface-color-scheme where it exists: the old gtk-application-prefer-dark-theme property warns on every
    write and makes GTK reload the whole theme, which froze the UI when switching presets."""

    def __init__(self):
        self._provider = None
        self._dark = None
        self._css = None
        self._priority = None

    def apply(self, palette, options=None):
        with perf.span('build_css'):
            css = build_css(palette, options)
        self._set_scheme(bool(palette['dark']))
        wanted = surfaces.priority(options)
        if css == self._css and self._provider is not None and wanted == self._priority:
            return
        first = self._provider is None
        if first:
            self._provider = Gtk.CssProvider()
        try:
            if hasattr(self._provider, 'load_from_string'):
                self._provider.load_from_string(css)
            else:
                try:
                    self._provider.load_from_data(css.encode('utf-8'))
                except TypeError:
                    self._provider.load_from_data(css, -1)
        except GLib.Error as error:
            log_error(f'stylesheet error: {error.message}')
            return
        self._css = css
        if first or wanted != self._priority:
            display = Gdk.Display.get_default()
            if not first:
                Gtk.StyleContext.remove_provider_for_display(display, self._provider)
            Gtk.StyleContext.add_provider_for_display(display, self._provider, wanted)
            self._priority = wanted

    def _set_scheme(self, dark):
        if dark == self._dark:
            return
        self._dark = dark
        settings = Gtk.Settings.get_default()
        if settings is None:
            return
        spec = settings.find_property('gtk-interface-color-scheme')
        try:
            if spec is not None:
                if spec.flags & GObject.ParamFlags.WRITABLE and hasattr(Gtk, 'InterfaceColorScheme'):
                    settings.set_property('gtk-interface-color-scheme', Gtk.InterfaceColorScheme.DARK if dark else Gtk.InterfaceColorScheme.LIGHT)
                # read-only on this GTK: widgets that our CSS does not cover simply follow the system scheme
            else:
                settings.set_property('gtk-application-prefer-dark-theme', dark)   # GTK < 4.20
        except Exception as exc:
            log_info(f'colour scheme not changed: {exc!r}')


# ============================================================================ settings shared by all windows
class Settings:
    def __init__(self, options, preset_id='honey', custom_presets=None, window=None, last_folder=None, folder_prefs=None, session=None):
        from .folderprefs import FolderPrefs, clean_session
        self.folder_prefs = folder_prefs if isinstance(folder_prefs, FolderPrefs) else FolderPrefs(folder_prefs)
        self.session = clean_session(session)
        self.options = options
        self.preset_id = preset_id
        self.custom_presets = custom_presets or {}
        self.window = window
        self.last_folder = last_folder

    def save(self):
        return config.save(self.options, self.preset_id, self.custom_presets, self.window, self.last_folder,
                           self.folder_prefs.to_dict(), self.session)


# ============================================================================ application
def admin_is_root():
    return os.geteuid() == 0


class HiveManagerApp(Gtk.Application):
    def __init__(self, settings, start_location=None, bench_seconds=None, selftest=False, chooser_request=None, startup_calls=None):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.NON_UNIQUE | Gio.ApplicationFlags.HANDLES_OPEN)
        self.settings = settings
        self.chooser_request = chooser_request    # a portal.ChooserRequest: this process is only the dialog of another program's Open / Save (services.py)
        self.startup_calls = list(startup_calls or [])      # [(method, [paths])] from "Show in folder" (--show-items ...)
        self.start_location = start_location
        self.bench_seconds = bench_seconds
        self.selftest = selftest
        self.styles = StyleManager()
        self.windows = []
        self._dbus = None
        self._single = None
        self._look_source = 0
        self.no_restore = False                   # --no-restore
        self.window_state = ''                    # --maximized / --fullscreen

    def do_startup(self):
        from . import workers
        workers.warm()                                    # before anything keeps the GIL busy: see workers.py
        if self.settings.options.get('perf_log') or os.environ.get('HIVE_MANAGER_PERF'):
            self.set_perf_log(True)                       # on before anything else, so start-up is measured too
        with perf.span('startup_gtk_startup'):
            Gtk.Application.do_startup(self)
        with perf.span('startup_first_style'):
            self.styles.apply(S.cfg.palette, self.settings.options)
        self.connect('window-added', self._on_window_added)
        import signal
        for number in (signal.SIGTERM, signal.SIGHUP):       # logout / session end: keep the last settings change
            GLib.unix_signal_add(GLib.PRIORITY_HIGH, number, self._on_terminate)
        self._register_icon()
        try:
            from . import systemtheme
            self._scheme_watch = systemtheme.watch(self.request_look)
        except Exception as exc:
            log_error(f'system theme watch: {exc!r}')
        try:
            from . import admin
            if admin.is_root() or self.chooser_request is not None or not self.settings.options.get('show_in_folder_service', False):
                return
            from . import dbus                    # opt-in (Preferences, Advanced): other apps' \"Show in folder\" opens Hive Manager only while it runs
            self._dbus = dbus.register(self)
        except Exception as exc:  # the "Show in folder" service is a bonus, never a reason to fail
            log_error(f'dbus service: {exc!r}')

    def _flush_settings(self):
        """Write a settings change that is still waiting for its 400 ms timer (a logout or SIGTERM must not lose it)."""
        for window in list(self.windows):
            try:
                if getattr(window, '_save_timer', 0):
                    window._save_now()
            except Exception as exc:
                log_error(f'saving settings on exit: {exc!r}')

    def _on_terminate(self):
        self._flush_settings()
        self.quit()
        return GLib.SOURCE_REMOVE

    def do_shutdown(self):
        self._flush_settings()
        if getattr(self, '_cloud', None) is not None:
            from .cloud import ui as cloud_ui
            cloud_ui.shutdown(self)                          # unmount cloud folders (except accounts that stay connected)
        Gtk.Application.do_shutdown(self)

    def _register_icon(self):
        """The application icon for windows and task switchers even when no launcher was installed: the copy shipped in data/icons is
        added to the icon theme's search path. (The dock itself takes its icon from the .desktop file; install.sh --doctor.)"""
        try:
            from gi.repository import Gdk
            display = Gdk.Display.get_default()
            if display is None:
                return
            here = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'data', 'icons')
            theme = Gtk.IconTheme.get_for_display(display)
            if os.path.isdir(here) and here not in theme.get_search_path():
                theme.add_search_path(here)
            Gtk.Window.set_default_icon_name(APP_ID)
        except Exception as exc:
            log_error(f'application icon: {exc!r}')

    def set_perf_log(self, on):
        """Turn the performance log on / off (Preferences > Advanced). Probes (stall detector, sampler) start once."""
        from . import perflog
        extra = {'version': __version__, 'GTK': self._gtk_version()}
        try:
            from . import thumbs
            extra.update(thumbs.pixbuf_facts())          # which GdkPixbuf / loaders decode our thumbnails (glycin = out of process)
        except Exception as exc:
            extra['gdk_pixbuf'] = f'unknown ({exc!r})'
        info = perflog.system_info(self.settings.options, extra)
        info['icon_fallback'] = self.settings.options.get('icon_fallback', 'auto')
        perf.set_enabled(on, info)
        if on:
            perflog.start_runtime_probes(GLib)          # (re)installs the timers
        else:
            perflog.stop_runtime_probes(GLib)

    @staticmethod
    def _gtk_version():
        try:
            return f'{Gtk.get_major_version()}.{Gtk.get_minor_version()}.{Gtk.get_micro_version()}'
        except Exception:
            return '?'

    def do_activate(self):
        if self.chooser_request is not None:
            self._run_chooser_dialog()
            return
        if self.startup_calls:
            self._run_startup_calls()
            self._serve_single_window()
            return
        startup = str(self.settings.options.get('startup_folder', '') or '').strip()
        startup = os.path.expanduser(startup) if startup else ''
        custom_start = startup if startup and os.path.isdir(startup) and not self.start_location else None
        if not (self.bench_seconds or self.selftest or admin_is_root()):
            try:
                from .plugins import extensions
                extensions.start()                       # in-process plugins; a broken one switches itself off
            except Exception as exc:
                log_error(f'plugins: {exc!r}')
        window = self.open_window(self.start_location or custom_start or fs.home_dir())
        if self.window_state == 'fullscreen':
            window.fullscreen()
        elif self.window_state == 'maximized':
            window.maximize()
        if not (self.bench_seconds or self.selftest or admin_is_root()):
            self._serve_single_window()
            try:
                from .cloud import ui as cloud_ui
                self._cloud = cloud_ui.install(self)         # adopts / auto-connects cloud mounts; unmounted again on quit
            except Exception as exc:
                log_error(f'cloud: {exc!r}')
        if (not self.start_location and not custom_start and not self.bench_seconds and not self.selftest and not self.no_restore
                and self.settings.options.get('restore_tabs', True) and len(self.windows) == 1):
            try:
                window.restore_session(self.settings.session)
            except Exception as exc:     # a bad session must never stop the app from opening
                log_error(f'session restore: {exc!r}')
        if self.bench_seconds or self.selftest:
            GLib.timeout_add(1500, lambda: (self._run_diagnostics(window), GLib.SOURCE_REMOVE)[1])

    def _run_chooser_dialog(self):
        """`hive-manager.py --chooser-request`: show the request read from stdin as a window and print ONE JSON line when it is answered.
        The portal backend that started us (services.ChildChooser) is a small GTK-free process and reads that line."""
        import json
        single.serve(self._on_forwarded, name=single.chooser_name(os.getpid()))      # "bring yourself forward" (asked twice)

        def finish(response, results=None):
            sys.stdout.write(json.dumps({'response': int(response), 'results': results or {}}) + '\n')
            sys.stdout.flush()
        self.open_chooser(self.chooser_request, finish)

    def _run_startup_calls(self):
        """`--show-items / --show-folders / --show-properties PATH...` (what the GTK-free FileManager1 service passes on)."""
        for method, paths in self.startup_calls:
            try:
                getattr(self, method)(paths)
            except Exception as exc:
                log_error(f'{method}: {exc!r}')
        if not self.windows:                         # nothing valid was asked for: do not leave an invisible process behind
            self.open_window(fs.home_dir())

    def open_chooser(self, request, finish):
        """Show a Hive Manager window as the file chooser for `request`; finish(response, results) answers the application."""
        from .chooser import ChooserSession
        session = ChooserSession(request, finish)
        window = self.open_window(request.start_folder(fs.home_dir()), chooser=session)
        window.set_default_size(1000, 680)
        return session

    def do_open(self, files, hint):
        for gfile in files:
            path = gfile.get_path()
            if path:
                self.show_items([path]) if os.path.isfile(path) else self.open_window(path)

    def _run_diagnostics(self, window):
        from . import bench
        if self.selftest:
            bench.run_selftest(self, window)
        else:
            bench.run_bench(self, window, self.bench_seconds)

    def open_window(self, location, chooser=None):
        from .window import HiveWindow
        with perf.span('window_init', location=location):
            window = HiveWindow(self, location, self.settings, chooser=chooser)
        self.windows.append(window)
        with perf.span('window_present'):
            window.present()
        return window

    def forget(self, window):
        if window in self.windows:
            self.windows.remove(window)

    # ---- the look: requests are coalesced so several changes in one main-loop turn cost a single re-style
    def _on_window_added(self, _app, window):
        """Fade the window's CONTENT in when it first appears. (Fading the toplevel itself made the whole surface
        translucent for the compositor and could leave it that way; the content box is safe and has a watchdog.)"""
        from . import animations
        state = {}

        def first_map(win):
            handler = state.pop('handler', None)
            if handler is not None:
                try:
                    win.disconnect(handler)
                except Exception:
                    pass
            try:
                animations.fade_in(win.get_child(), self.settings.options, 'anim_windows', 160, 0.0)
            except Exception as exc:
                log_error(f'window fade: {exc!r}')
        try:
            window.set_opacity(1.0)
            state['handler'] = window.connect('map', first_map)
        except Exception as exc:
            log_error(f'window fade: {exc!r}')

    def request_look(self):
        if not self._look_source:
            self._look_source = GLib.idle_add(self._apply_look_now)

    def _apply_look_now(self):
        self._look_source = 0
        self.apply_look_all()
        return GLib.SOURCE_REMOVE

    def apply_look_all(self):
        import time
        began = time.perf_counter()
        with perf.span('apply_look'):
            with perf.span('configure'):
                S.configure(self.settings.options)
            with perf.span('restyle'):
                self.styles.apply(S.cfg.palette, self.settings.options)
            with perf.span('refresh_windows'):
                for window in list(self.windows):
                    window.refresh_look()
        log_info(f'look applied in {(time.perf_counter() - began) * 1000:.0f} ms')

    # ---- used by the FileManager1 D-Bus service
    def _serve_single_window(self):
        """Own the single-window name (the first running window does; later ones take over when it quits)."""
        if self._single is None and not admin_is_root() and self.chooser_request is None:
            self._single = single.serve(self._on_forwarded)

    def _on_forwarded(self, method, paths, token):
        """Another process asks us to show something. True = handled here; False = let it open its own window."""
        if method == 'ping':                       # hive-manager --is-running
            return True
        if method == 'quit':                       # hive-manager --quit
            GLib.idle_add(lambda: (self.quit(), GLib.SOURCE_REMOVE)[1])
            return True
        if method == 'present':
            if not self.windows:
                return False
            self._present(self.windows[-1], token)
            return True
        if not self.settings.options.get('reuse_window', True) or not self.windows:
            return False
        if not [p for p in paths if os.path.exists(p)]:
            return False
        action = {'show_folders': self.show_folders, 'show_items': self.show_items, 'show_properties': self.show_properties}[method]
        GLib.idle_add(lambda: (action(paths, token), GLib.SOURCE_REMOVE)[1])
        return True

    def _present(self, window, token=''):
        if token:
            window.set_startup_id(token)          # Wayland: the activation token is what allows taking the focus
            window.present()
        else:
            if self.chooser_request is not None:  # no token from the portal: mapping the window again puts it in front
                window.set_visible(False)
            window.present()

    def show_location(self, folder, items=(), token=''):
        """Show `folder` with `items` selected, in the window that is already open when "one window" is on: the tab that shows the
        folder, else a new tab. -> the window."""
        items = list(items)
        windows = [w for w in self.windows if w.chooser is None] if self.settings.options.get('reuse_window', True) else []
        for window in reversed(windows):
            for tab in window.tabs:
                for pane in tab.panes:
                    if pane.kind == 'dir' and pane.location == folder:
                        window.select_tab(tab)
                        window.pane_activated(pane)
                        if items:
                            pane.refresh(select_paths=items)      # the file may be brand new (a finished download)
                        self._present(window, token)
                        return window
        if windows:
            window = windows[-1]
            pane = window.add_tab(folder).active
        else:
            window = self.open_window(folder)
            pane = window.active
        if items:
            pane.navigate(folder, select_paths=items, push=False)
        self._present(window, token)
        return window

    # ---- used by the FileManager1 D-Bus service
    def show_folders(self, paths, token=''):
        for path in paths:
            if os.path.isdir(path):
                self.show_location(path, (), token)

    def show_items(self, paths, token=''):
        folders = {}
        for path in paths:
            if os.path.exists(path):
                folders.setdefault(os.path.dirname(path) or '/', []).append(path)
        for folder, items in folders.items():
            self.show_location(folder, items, token)

    def show_properties(self, paths, token=''):
        from .menu import PropertiesWindow
        entries = [fs.entry_from_path(p) for p in paths if os.path.exists(p)]
        if entries:
            window = self.windows[0] if self.windows else self.open_window(os.path.dirname(entries[0].path) or '/')
            if token:
                self._present(window, token)
            PropertiesWindow(window, entries).present()


# ============================================================================ command line
def parse_args(argv):
    from . import cli
    return cli.parse_args(argv)


def build_settings(args, loaded):
    options = dict(loaded['options'])
    preset_id = loaded['preset']
    if args.preset:
        options = apply_preset(options, args.preset, loaded['custom_presets'])
        preset_id = args.preset
    for key in ('theme', 'shape', 'layout', 'tile_style', 'hover_effect', 'border_style', 'border_mode', 'pattern', 'open_anim',
                'renderer', 'tile_size', 'min_scale', 'show_hidden', 'view_mode', 'sort_key', 'sort_desc'):
        value = getattr(args, key, None)
        if value is not None:
            options[key] = value
    if getattr(args, 'option', None):                     # -o KEY=VALUE (this run only; already checked by main())
        from . import cli
        values, _errors = cli.parse_pairs(args.option)
        options.update(values)
    return Settings(options, preset_id, loaded['custom_presets'], loaded['window'], loaded['last_folder'], loaded.get('folder_prefs'), loaded.get('session'))


def main(argv):
    args = parse_args(argv[1:])
    if args.no_plugins:
        os.environ['HIVE_NO_PLUGINS'] = '1'
    from . import cli
    code = cli.run_tools(args)                    # terminal commands (hive-manager.py normally ran them before GTK was imported)
    if code is not None:
        return code
    if args.option:
        _values, problems = cli.parse_pairs(args.option)
        if problems:
            for message in problems:
                sys.stderr.write(f'hive-manager: {message}\n')
            return 2
    if args.portal_backend or args.file_manager_service:            # normally handled before GTK is imported (hive-manager.py)
        from . import services
        return services.run('portal' if args.portal_backend else 'files')
    chooser_request = None
    if args.chooser_request:
        from . import portal
        try:
            chooser_request = portal.ChooserRequest.from_dict(json.loads(sys.stdin.read() or '{}'))
        except ValueError as exc:
            sys.stderr.write(f'hive-manager: unreadable chooser request: {exc}\n')
            return 2
    startup_calls = [(method, [os.path.abspath(p) for p in paths]) for method, paths in
                     (('show_folders', args.show_folders), ('show_items', args.show_items), ('show_properties', args.show_properties)) if paths]
    from . import memory
    from . import perflog
    perflog.begin_startup_profile()
    memory.tune()                       # cap glibc malloc arenas (RSS went 190 -> 583 MB while browsing photo folders)
    loaded = config.load()
    if not (args.no_save or args.bench or args.selftest or chooser_request is not None):
        config.backup_daily()          # a good copy per day (7 kept): the way back if the settings file is ever replaced by a wrong one
    if (loaded.get('saved_options') or {}).get('gpu_skip_software', True) and os.environ.get('GSK_RENDERER', '').lower() not in ('cairo', 'gl', 'ngl'):
        for key, value in memory.vulkan_env().items():
            os.environ.setdefault(key, value)        # before GTK loads the Vulkan loader
    graphics = (loaded.get('saved_options') or {}).get('gsk_renderer', 'auto')
    if graphics in ('gl', 'software') and not os.environ.get('GSK_RENDERER'):
        os.environ['GSK_RENDERER'] = {'gl': 'ngl', 'software': 'cairo'}[graphics]    # Preferences > Performance > Window graphics (needs a restart)
    settings = build_settings(args, loaded)
    from . import resources
    chosen_profile = resources.first_run_profile(loaded.get('saved_options'))
    if chosen_profile and not (args.no_save or args.bench or args.selftest or chooser_request is not None):
        # first start (no settings file yet, or an installer did not set one): store the profile that suits THIS machine ONCE; afterwards the
        # stored value is the user's and never touched again, so it cannot change from launch to launch
        settings.options['resource_profile'] = chosen_profile
        settings.save()
    start = None
    if args.path:
        start = os.path.abspath(os.path.expanduser(args.path))
        if not os.path.isdir(start):
            sys.stderr.write(f'hive-manager: {start} is not a folder, opening your home folder instead\n')
            start = None
    if (start and not (args.no_save or args.bench or args.selftest or args.new_window or chooser_request is not None or startup_calls)
            and settings.options.get('reuse_window', True) and not admin_is_root()):
        token = os.environ.get('XDG_ACTIVATION_TOKEN') or os.environ.get('DESKTOP_STARTUP_ID') or ''
        if single.forward('show_folders', [start], token):
            return 0
    if startup_calls and not (args.no_save or args.bench or args.selftest or args.new_window or chooser_request is not None or admin_is_root()):
        # --select / --show-items / --show-folders / --show-properties: an open Hive Manager window does it (and comes to the front)
        token = os.environ.get('XDG_ACTIVATION_TOKEN') or os.environ.get('DESKTOP_STARTUP_ID') or ''
        startup_calls = [(method, paths) for method, paths in startup_calls if not single.forward(method, paths, token)]
        if not startup_calls:
            return 0
    if args.no_save or args.bench or args.selftest or chooser_request is not None:
        settings.save = lambda: True   # diagnostics and chooser dialogs must never change the user's config
    S.configure(settings.options)
    app = HiveManagerApp(settings, start, args.seconds if args.bench else None, args.selftest, chooser_request, startup_calls)
    app.no_restore = bool(args.no_restore)
    app.window_state = 'fullscreen' if args.fullscreen else 'maximized' if args.maximized else ''
    return app.run([argv[0]])
