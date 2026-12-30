# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# A Pane is one browsable location: a breadcrumb header and a Hive canvas, plus everything that belongs to that location:
# navigation and history, the sorted / filtered entry pipeline, selection, deep search, drives and network places, tags, and all the
# file actions (clipboard, trash, rename, archives, links, custom actions ...). The window hosts one or two panes per tab and
# provides the shared parts (operations queue, thumbnails, tag store, footer, inspector) through the `host` interface:
#   host.options, host.ops, host.thumbs, host.tag_store, host.flash(text, error), host.pane_activated(pane),
#   host.pane_changed(pane, what), host.open_tab(path), host.other_pane(pane), host.tags_changed(paths)

import os
import time

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Gdk', '4.0')
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from . import admin as admin_tools, clipboard, fs, openwith, places, tags as tag_tools, trashbin, useractions, workers  # noqa: E402
from .archive import already_compressed, detect as detect_archive, is_plain_archive  # noqa: E402
from .canvas import HiveCanvas  # noqa: E402
from .dialogs import (AppChooser, BatchRenameDialog, CompressDialog, ConnectDialog, PreviewWindow, PromptDialog, choose_folder,  # noqa: E402
                      confirm)
from .filetypes import KIND_LABELS, PLACE_SPECIALS, can_be_program  # noqa: E402
from .history import History  # noqa: E402
from .perflog import perf  # noqa: E402
from .gridview import GridBrowser  # noqa: E402
from .listview import ListBrowser  # noqa: E402
from .millerview import MillerBrowser  # noqa: E402
from .themes import VIEW_MODES  # noqa: E402
from .widgets import ClickBox  # noqa: E402
from . import accessibility, fallbackicons  # noqa: E402
from . import scripts as script_tools  # noqa: E402
from .plugins import extensions, registry as plugin_registry  # noqa: E402
from . import menuconfig  # noqa: E402
from .log import log_error, log_warn  # noqa: E402
from .menu import ContextMenu, PropertiesWindow, RenamePopover  # noqa: E402
from .pathbar import PathBar  # noqa: E402
from .places import PLACES_LOCATION, RECENT_LOCATION, TRASH_LOCATION  # noqa: E402
from .search import DeepSearch, SearchSpec, kind_matches, stat_matches  # noqa: E402
from .searchbar import SearchBar  # noqa: E402
from .sorting import filter_kind, sort_entries  # noqa: E402


LOADING_DELAY_MS = 180          # a folder that lists faster than this is shown directly, without a flash of "Loading"

class Pane(Gtk.Box):
    def __init__(self, host, location=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.host = host
        self.options = host.options
        self.location = None
        self.kind = 'dir'                # 'dir' | 'places' | 'trash'
        self.selection = []
        self.hover_entry = None
        self.kind_filter = 'all'
        self.tag_filter = None
        self._raw = []
        self._tags_map = {}
        self._tag_token = 0
        self._tags_key = None
        self._after_refresh = None
        self._deep = False              # the search scope is 'all subfolders'
        self._deep_active = False       # ... and there IS something to search for (words or a filter): the view shows results
        self.search_opts = {'contents': False, 'match_case': False, 'kind': 'any', 'modified': 'any', 'size': 'any'}
        self._deep_results = []
        self._deep_shown = False
        self._deep_timer = 0
        self._last_count = 0
        self.entry_filter = None        # callable(entry) -> bool: file-chooser mode hides files that do not match the chosen filter
        self._deep_show_timer = 0
        self._deep_note = ''
        self._lister = fs.DirLister()
        self._monitor = fs.DirMonitor()
        self._search = DeepSearch()
        self.history = History()
        self.add_css_class('hive-pane')
        self.set_hexpand(True)
        self.set_vexpand(True)

        head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        head.add_css_class('hive-pane-head')
        self.pathbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        self.pathbox.add_css_class('hive-pathbox')
        self.pathbar = PathBar(self.navigate, self.host.flash_error)
        self.pathbar.on_drop = self._on_drop_paths
        self.pathbar.set_valign(Gtk.Align.CENTER)
        self.pathbox.append(self.pathbar)
        self.pathbox.set_hexpand(True)
        self.path_tools = []
        for icon, tip, handler in (('view-refresh-symbolic', 'Reload (F5)', lambda: self.reload()),
                                   ('edit-copy-symbolic', 'Copy path (Ctrl+Shift+C)', lambda: self.copy_path()),
                                   ('utilities-terminal-symbolic', 'Open a terminal here (F4)', lambda: self.open_terminal())):
            tool = fallbackicons.icon_button(icon)
            tool.set_has_frame(False)
            tool.set_focusable(False)
            tool.set_focus_on_click(False)
            tool.set_valign(Gtk.Align.CENTER)
            tool.add_css_class('hive-pathtool')
            tool.set_tooltip_text(tip)
            accessibility.describe(tool, tip)
            tool.connect('clicked', lambda _b, h=handler: h())
            self.pathbox.append(tool)
            if icon != 'view-refresh-symbolic':       # reloading works in Trash / Recent / Places too
                self.path_tools.append(tool)
            else:
                self.path_reload = tool
        head.append(self.pathbox)
        self.append(head)
        self.search_bar = SearchBar(self)
        self.append(self.search_bar)

        # the two ways to show a folder share one stack; only the one on screen is fed with entries
        self._views = {}
        self._view = None
        self._mode = None
        self.view_stack = Gtk.Stack()
        self.view_stack.set_hexpand(True)
        self.view_stack.set_vexpand(True)
        self.view_stack.set_transition_type(Gtk.StackTransitionType.NONE)
        self.append(self.view_stack)
        self.set_view_mode(self.options.get('view_mode', 'list'), initial=True)

        self.menu = ContextMenu(self.view_stack)
        self.rename_popover = RenamePopover(self.view_stack)
        click = Gtk.GestureClick.new()
        click.set_button(0)
        click.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        click.connect('pressed', lambda *_a: host.pane_activated(self))
        self.add_controller(click)
        self.navigate(location or fs.home_dir())

    # ------------------------------------------------------------------ the two views (list / honeycomb)
    @property
    def canvas(self):
        """The view on screen. Named `canvas` because the honeycomb came first; the list view has the same interface."""
        return self._view

    @property
    def view_mode(self):
        return self._mode

    def _make_view(self, mode):
        view = {'list': ListBrowser, 'grid': GridBrowser, 'columns': MillerBrowser}.get(mode, HiveCanvas)(self.options)
        view.thumbs = self.host.thumbs
        view.sort_provider = self.sort_spec
        view.on_columns = getattr(self.host, 'columns_changed', None) or (lambda: None)
        view.on_activate = self._on_activate
        view.on_activate_many = self._on_activate_many
        view.on_context = self._on_context
        view.on_hover = self._on_hover
        view.on_selection = self._on_selection
        view.on_query = self._on_query
        view.on_up = self.go_up
        view.on_drop = self._on_canvas_drop
        view.on_meter = self.host.on_meter
        view.on_middle_click = self._on_middle_click
        view.on_navigate = self._on_view_navigate
        if mode == 'list':
            view.on_sort = self.host.sort_by
        self.view_stack.add_named(view, mode)
        return view

    def set_view_mode(self, mode, initial=False, track=True):
        """Show the folder as a list ('list'), an icon grid ('grid'), Miller columns ('columns') or the honeycomb ('hive'). A view that
        cannot be built falls back to the list (or, for the list itself, the honeycomb)."""
        if mode not in VIEW_MODES:
            mode = 'list'
        if mode == self._mode and not initial:
            return
        view = self._views.get(mode)
        if view is None:
            try:
                view = self._views[mode] = self._make_view(mode)
            except Exception as exc:
                log_error(f'cannot build the {mode} view: {exc!r}')
                self.host.flash_error('Could not build that view' + f': {exc}')
                other = 'list' if mode != 'list' else 'hive'
                if other in self._views and not initial:
                    return
                mode = other
                view = self._views.get(other) or self._views.setdefault(other, self._make_view(other))
        self._mode = mode
        self._view = view
        if track:
            self.options['view_mode'] = mode
        self.view_stack.set_visible_child_name(mode)
        self._release_hidden_views()
        if not initial:
            keep = [e.path for e in self.selection if e.path]
            view.sync_options()
            view.reset_caches()
            self._apply_entries(False, keep or None)
            self._notify('view')

    def _release_hidden_views(self):
        """A view that is not on screen keeps no pictures (each built view had its own cache of up to 400 textures); they come back
        from the thumbnail cache when it is shown again."""
        for view in self._views.values():
            if view is self._view:
                continue
            for method in ('release_all_pixels', 'release_textures'):
                action = getattr(view, method, None)
                if action is not None:
                    try:
                        action()
                    except Exception as exc:
                        log_warn(f'release hidden view ({method}): {exc!r}')

    # ------------------------------------------------------------------ state helpers
    def set_active(self, active, split):
        if active:
            self.add_css_class('active')
        else:
            self.remove_css_class('active')
        if split:
            self.pathbox.add_css_class('multi')
        else:
            self.pathbox.remove_css_class('multi')

    def raw_entries(self):
        return self._raw

    @property
    def title(self):
        return {PLACES_LOCATION: 'Places', TRASH_LOCATION: 'Trash', RECENT_LOCATION: 'Recent'}.get(self.location) or (os.path.basename((self.location or '/').rstrip('/')) or '/')

    @property
    def query(self):
        return self.canvas.query

    @property
    def deep(self):
        return self._deep

    def text_input_active(self):
        focus = self.get_root().get_focus() if self.get_root() is not None else None
        return isinstance(focus, Gtk.Editable) or self.menu.is_open() or self.rename_popover.is_open()

    def _notify(self, what):
        self.host.pane_changed(self, what)

    def close(self):
        self._lister.cancel()
        self._monitor.stop()
        self._search.cancel()
        for timer in (self._deep_timer, self._deep_show_timer):
            if timer:
                GLib.source_remove(timer)
        self.menu.destroy()
        self.rename_popover.destroy()

    # ------------------------------------------------------------------ navigation
    def navigate(self, location, select_paths=None, push=True):
        """Show a folder, Places (places://) or the Trash (trash://)."""
        self._end_search()
        if isinstance(select_paths, str):
            select_paths = [select_paths]
        if location in (PLACES_LOCATION, TRASH_LOCATION, RECENT_LOCATION):
            self._show_virtual(location, push)
            return
        path = os.path.normpath(location) or '/'
        self._nav_serial = serial = self.__dict__.get('_nav_serial', 0) + 1
        self._nav_began = time.perf_counter()          # what the user feels: time until the first tile, until the thumbnails arrive
        self._nav_tile_noted = False
        cached = self._cached_listing(path)
        busy_key = 'listing:' + str(id(self))
        cloud_name = self._cloud_name(path)
        if cloud_name:
            self._busy(busy_key, ('Updating %(folder)s from %(cloud)s…' if cached is not None else 'Loading %(folder)s from %(cloud)s…')
                                   % {'folder': os.path.basename(path.rstrip('/')) or path, 'cloud': cloud_name})
        else:
            self._busy(busy_key, None)
        if cached is not None:
            # A cloud folder seen before: show it from the permanent listing cache NOW, then fetch the real listing in the background
            # and replace it (only when something changed). Opening such a folder no longer waits for the network.
            self._on_listed(path, cached, select_paths, False, push)
            self._lister.list(path, lambda entries: (self._busy(busy_key, None), self._on_cloud_listed(path, entries, None, True, False)),
                              lambda message: (self._busy(busy_key, None), self.host.flash_error(message)))
            return
        # A slow folder (a cloud one, or a very large one): after a moment switch to it and say "Loading", so the window never looks
        # stuck on the old folder. The files fill in when they arrive.
        previous = self.location
        state = {'done': False, 'shown': False}

        def show_loading():
            if not state['done'] and self._nav_serial == serial:
                state['shown'] = True
                self._loading = True
                try:
                    self._on_listed(path, [], None, False, push)
                finally:
                    self._loading = False
            return GLib.SOURCE_REMOVE

        def arrived(entries):
            state['done'] = True
            self._busy(busy_key, None)
            shown = state['shown'] and self.location == path
            self._on_cloud_listed(path, entries, select_paths, shown, push and not state['shown'])

        def failed(message):
            state['done'] = True
            self._busy(busy_key, None)
            if state['shown'] and self.location == path and previous:
                self.navigate(previous, push=False)
            self._on_list_error(path, message, False)

        self._lister.list(path, arrived, failed)
        GLib.timeout_add(LOADING_DELAY_MS, show_loading)

    def reload(self):
        """Reload asked for by the person (F5 / the button). In a cloud folder this first drops the engine's cached listing, so what
        comes back is what the provider has now, not what it had when the folder was first opened."""
        path = self.location if self.kind == 'dir' else None
        forgot = False
        if path:
            try:
                from .cloud import manager as cloud_manager
                forgot = cloud_manager.manager is not None and cloud_manager.manager.forget_listings(path)
            except Exception as exc:
                log_warn(f'cloud reload: {exc!r}')
        if not forgot:
            self.refresh()
            return
        self.host.flash('Asking the cloud for a fresh list…')
        arrived = lambda: self.host.flash('The folder is up to date')     # says when it is really there: a slow cloud takes seconds
        GLib.timeout_add(250, lambda: (self.location == path and self.refresh(then=arrived), False)[1])      # let the signal arrive first

    def refresh(self, select_paths=None, then=None):
        self._after_refresh = then
        if self.location is None:
            return
        if self.kind in ('places', 'trash', 'recent'):
            self._load_virtual(select_paths, keep_view=True)
            return
        path = self.location
        self._lister.list(
            path,
            lambda entries: self._on_cloud_listed(path, entries, select_paths, True, False),
            lambda message: self._on_list_error(path, message, True))

    def _busy(self, key, text):
        action = getattr(self.host, 'set_activity', None)
        if action is not None:
            action(key, text)

    def _cloud_name(self, path):
        """Display name of the connected cloud account that holds `path`, or ''."""
        try:
            from .cloud import manager as cloud_manager
            account = cloud_manager.manager.account_for_path(path) if cloud_manager.manager is not None else None
        except Exception:
            return ''
        return account['name'] if account else ''

    def _cached_listing(self, path):
        """Entries from the permanent cloud listing cache, or None (ordinary folders never come from it)."""
        try:
            from .cloud import listings
            entries = listings.cached_entries(path)
        except Exception as exc:
            log_warn(f'listing cache: {exc!r}')
            return None
        if entries is not None:
            perf.count('cloud_listing_cache_hit')
            from .cloud import cloudtypes
            cloudtypes.learn(entries)
        return entries

    def _on_cloud_listed(self, path, entries, select_paths, keep_view, push):
        """The lister's real result. For a connected cloud folder: remember it, and skip the redraw when it equals what is shown."""
        untyped = []
        try:
            from .cloud import cloudtypes
            if self._cloud_name(path) and cloudtypes.apply(entries):
                untyped = [e.path for e in entries if not e.is_dir and e.content_type in cloudtypes._UNKNOWN]
        except Exception as exc:
            log_warn(f'cloud types: {exc!r}')
        if untyped:
            self._ask_cloud_types(path, untyped)
        try:
            from .cloud import listings
            same = keep_view and listings.same_as_cached(path, entries)
            workers.submit(listings.store, path, list(entries))      # compress + write: not on the interface thread
        except Exception as exc:
            log_warn(f'listing cache: {exc!r}')
            same = False
        if same and self.location == path and self.kind == 'dir':
            self._run_after_refresh()
            return
        self._on_listed(path, entries, select_paths, keep_view, push)

    def _ask_cloud_types(self, path, untyped):
        """Files whose name says nothing: ask the provider on a worker thread, then redraw with the right types and icons."""
        from .cloud import cloudtypes, listings

        def show():
            if self.location == path and self.kind == 'dir':
                cloudtypes.apply(self._raw)
                self._apply_entries(True)
                workers.submit(listings.store, path, list(self._raw))
            return GLib.SOURCE_REMOVE

        def ask():
            if cloudtypes.fetch(path, untyped):
                GLib.idle_add(show)

        workers.submit(ask)

    def refresh_if(self, location):
        if self.location == location:
            self.refresh()

    def go_up(self):
        if self._deep or self.search_bar.is_open():
            self.close_search()
            return
        if self.location is None:
            return
        if self.kind == 'places':
            self.host.flash('Already at Places')
            return
        if self.kind in ('trash', 'recent'):
            self.navigate(PLACES_LOCATION)
            return
        parent = os.path.dirname(self.location.rstrip('/')) or '/'
        if parent == self.location:
            self.navigate(PLACES_LOCATION)
            return
        self.navigate(parent, select_paths=[self.location])

    def go_back(self):
        target = self.history.back()
        if target:
            self.navigate(target, push=False)
        self._notify('location')

    def go_forward(self):
        target = self.history.forward()
        if target:
            self.navigate(target, push=False)
        self._notify('location')

    def reveal(self, path):
        """Show `path` in its folder with the item selected."""
        folder = os.path.dirname(path.rstrip('/')) or '/'
        if self.location == folder and self.kind == 'dir' and not self._deep_active:
            self.canvas.select_paths([path])
        else:
            self.navigate(folder, select_paths=[path])

    def _show_virtual(self, location, push):
        self.location = location
        self.kind = {PLACES_LOCATION: 'places', TRASH_LOCATION: 'trash', RECENT_LOCATION: 'recent'}[location]
        self._finish_navigation(location, push)
        if self.kind == 'trash':
            os.makedirs(trashbin.files_dir(), exist_ok=True)
            self._monitor.start(trashbin.files_dir(), self.refresh)
        else:
            self._monitor.stop()
        self._load_virtual(None, keep_view=False)

    def _load_virtual(self, select_paths, keep_view):
        self._raw = {'places': places.list_places, 'trash': trashbin.list_trash, 'recent': places.list_recent}[self.kind]()
        self._apply_entries(keep_view, select_paths)
        self._run_after_refresh()

    def _on_listed(self, path, entries, select_paths, keep_view, push):
        if keep_view and (self.location != path or self.kind != 'dir'):
            return  # a refresh that finished after the user moved on
        self._raw = entries
        if not keep_view:
            self.location = path
            self.kind = 'dir'
            self._monitor.start(path, self.refresh)
            self._finish_navigation(path, push)
            self.host.settings.last_folder = path
            self._apply_remembered_view(path)
            extensions.on_folder_changed(self.host, path)
        self._apply_entries(keep_view, select_paths)
        self._run_after_refresh()

    def _apply_remembered_view(self, path):
        settings = getattr(self.host, 'settings', None)
        if settings is None or not self.options.get('remember_folder_view', False):       # off (default): every folder uses the view chosen in the top bar
            return
        remembered = settings.folder_prefs.view_for(path, None)
        if remembered is None and self._mode == 'columns':
            return                  # Columns is a way of walking INTO folders: entering one must not drop back to the default view
        mode = remembered or self.options.get('view_mode', 'list')
        if mode != self._mode:
            self.set_view_mode(mode, track=False)

    def _finish_navigation(self, location, push):
        self.pathbar.set_path(location)
        for tool in self.path_tools:
            tool.set_sensitive(self.kind == 'dir')
        if push:
            self.history.push(location)
        self.kind_filter = 'all'
        self.tag_filter = None
        self._notify('location')

    def _on_list_error(self, path, message, keep_view):
        if keep_view:
            parent = os.path.dirname(path.rstrip('/')) or '/'
            if parent != path:
                self.navigate(parent)
            return
        self.host.flash_error('Can’t open' + f' “{os.path.basename(path) or path}”: {message}')
        if self.location is not None:
            self.pathbar.set_path(self.location)
            for tool in self.path_tools:
                tool.set_sensitive(self.kind == 'dir')

    def _run_after_refresh(self):
        callback, self._after_refresh = self._after_refresh, None
        if callback:
            GLib.timeout_add(260, lambda: (callback(), GLib.SOURCE_REMOVE)[1])

    # ------------------------------------------------------------------ entries pipeline
    def _view_entries(self):
        if self._deep_active:
            key, desc = self.sort_spec()
            return sort_entries(self._deep_results, key, desc, False)
        if self.kind in ('places', 'recent'):
            return list(self._raw)
        entries = self._raw
        if self.kind == 'dir' and not self.options['show_hidden']:
            entries = [e for e in entries if not e.hidden]
        entries = filter_kind(entries, self.kind_filter)
        if self.entry_filter is not None:
            entries = [e for e in entries if e.is_dir or self.entry_filter(e)]
        spec = self.current_spec()
        if spec.has_filters() and self.kind == 'dir':                   # Filters work in the folder too, not only in subfolders
            entries = [e for e in entries if kind_matches(spec, e.name, e.is_dir) and stat_matches(spec, e.is_dir, e.size, e.mtime)]
        if self.tag_filter:
            wanted = self.tag_filter.lower()
            entries = [e for e in entries if any(t.lower() == wanted for t in self._tags_map.get(e.path, ()))]
        key, desc = self.sort_spec()
        return sort_entries(entries, key, desc, self.options['folders_first'])

    def sort_spec(self):
        """(sort key, descending) for what is shown now: the folder's remembered order, else the global default."""
        default = (self.options['sort_key'], self.options['sort_desc'])
        settings = getattr(self.host, 'settings', None)
        if self.kind == 'dir' and self.location and settings is not None and self.options.get('remember_folder_sort', True):
            return settings.folder_prefs.sort_for(self.location, default)
        return default

    def apply_entries(self, keep_view=True, select_paths=None):
        self._apply_entries(keep_view, select_paths)

    def _apply_entries(self, keep_view, select_paths=None):
        if self.location is None:
            return
        with perf.span('apply_entries', n=len(self._raw)):
            entries = self._view_entries()
        title = 'Search' if self._deep_active else self.title
        can_up = self._deep_active or self.kind in ('trash', 'dir', 'recent')
        self.canvas.extra_message = ('The Trash is empty' if (self.kind == 'trash' and not self._raw)
                                    else 'No recent files yet' if (self.kind == 'recent' and not self._raw) else self._deep_note)
        if self.__dict__.get('_loading'):
            self.canvas.extra_message = 'Loading…'
        self.canvas.context = (self.location, 'search' if self._deep_active else self.kind)       # the Columns view needs to know where it is
        with perf.span('view_set_entries', n=len(entries), view=self.view_mode):
            self.canvas.set_entries(entries, title, can_up, keep_view, select_paths, keep_query=self._deep)
        if not keep_view:
            self._drop_stale_thumbs()
            if self._last_count > 300:                  # the previous folder's tiles and thumbnails are garbage now: return them to the system
                from . import memory, resources
                memory.schedule_trim(resources.plan(self.options)['trim_ms'])
            self._last_count = len(entries)
            if perf.enabled and getattr(self, '_nav_began', None) and not getattr(self, '_nav_tile_noted', True):
                self._nav_tile_noted = True
                perf.record('open_folder_first_tile', (time.perf_counter() - self._nav_began) * 1000.0, {'n': len(entries)})
        self.canvas.set_tags(self._tags_map)      # known tags show immediately; the thread below refreshes them
        self._load_tags(entries)
        self._notify('entries')

    def note_thumb(self):
        """A thumbnail arrived: record how long after opening the folder (the maximum of this is 'all visible thumbnails are there')."""
        if perf.enabled and getattr(self, '_nav_began', None) and time.perf_counter() - self._nav_began < 30:
            perf.metric('open_folder_thumb_at', (time.perf_counter() - self._nav_began) * 1000.0)     # a metric: no 'slow' line per thumbnail

    def _drop_stale_thumbs(self):
        """After opening a folder, thumbnails still queued for the folder we left are pointless (only when every visible pane
        shows a plain folder, so a search / recent / split pane never loses its own)."""
        loader = self.canvas.thumbs
        try:
            panes = list(self.host.all_panes())
            if loader is not None and panes and all(p.kind == 'dir' and p.current_dir() for p in panes):
                loader.drop_pending({p.current_dir() for p in panes})
        except Exception as exc:
            log_warn(f'thumb queue pruning: {exc!r}')

    # ------------------------------------------------------------------ tags
    def _load_tags(self, entries, force=False):
        paths = [e.path for e in entries if e.path and e.special not in PLACE_SPECIALS]
        key = (self.location, len(paths), hash(frozenset(paths)))
        if not force and key == self._tags_key:
            perf.count('tag_loads_skipped')                          # only the order / filter changed: tags can not have
            return
        self._tags_key = key
        self._tag_token += 1
        token = self._tag_token
        store = self.host.tag_store

        def work():
            began = time.perf_counter()
            result = store.load_many(paths)
            perf.record('tags_load', (time.perf_counter() - began) * 1000.0, {'n': len(paths)})
            GLib.idle_add(lambda: (self._tags_loaded(token, result), GLib.SOURCE_REMOVE)[1])
        if paths and len(paths) <= 20000:
            workers.submit(work)

    def _tags_loaded(self, token, result):
        if token != self._tag_token:
            return
        changed = set(result) != set(self._tags_map)
        self._tags_map.update(result)
        raw_paths = {e.path for e in self._raw}                     # built ONCE (it used to be rebuilt for every tagged file)
        for path in [p for p in self._tags_map if p not in result and p in raw_paths]:
            del self._tags_map[path]
        self.canvas.set_tags(self._tags_map)
        if self.tag_filter and changed:
            self._apply_entries(True)

    def reload_tags(self, paths=None):
        self._load_tags(self._view_entries(), force=True)

    def set_tag_filter(self, tag):
        self.tag_filter = tag
        self._apply_entries(False)

    def all_tags(self):
        names = {}
        for tags in self._tags_map.values():
            for tag in tags:
                names[tag.lower()] = tag
        return sorted(names.values(), key=str.lower)

    # ------------------------------------------------------------------ canvas callbacks
    def _on_view_navigate(self, path, select_paths):
        """The Columns view: an item was clicked in a column that is not the current one -> open that column's folder with the item selected."""
        if self.kind != 'dir' or not path:
            return
        if path == self.location and not self._deep_active:
            self.canvas.select_paths(list(select_paths or []))
        else:
            self.navigate(path, select_paths=list(select_paths or []))

    def _on_activate(self, entry):
        """Double-click / Enter. entry is None for the centre tile (go up)."""
        chooser = getattr(self.host, 'chooser', None)
        if chooser is not None and entry is not None and not entry.is_dir and not entry.special and entry.path:
            chooser.pick([entry])              # opened for another application: a file is answered, not launched
            return
        if entry is None:
            self.go_up()
        elif entry.special == 'connect':
            self.connect_server()
        elif entry.special == 'netbookmark':
            self._connect_uri(entry.ref, False, entry.name)
        elif entry.special == 'admin':
            self.host.open_admin('/')
        elif entry.special == 'drive':
            self._activate_drive(entry)
        elif entry.special == 'cloud':
            from .cloud import ui as cloud_ui
            cloud_ui.open_account(self, entry)
        elif entry.path == TRASH_LOCATION:
            self.navigate(TRASH_LOCATION)
        elif entry.is_dir:
            self.navigate(entry.path)
        elif not self._open_by_plugin(entry):
            self.open_entry(entry)

    def _open_by_plugin(self, entry):
        """An extension, or a plugin the user chose for double-click, takes over opening this file."""
        if not entry.path or entry.special or self.kind == 'trash':
            return False
        if extensions.on_activate(self.host, entry.path):
            return True
        plugin = plugin_registry.double_click_opener(entry.path)
        if plugin is None:
            return False
        self.run_plugin(plugin, [entry.path])
        return True

    def run_plugin(self, plugin, paths):
        from .plugins import depsui
        depsui.offer(self.host, plugin, self.host.flash, lambda: self._launch_plugin(plugin, paths))

    def _launch_plugin(self, plugin, paths):
        def failed(message):
            GLib.idle_add(lambda: self.host.flash_error(message) and False)
        folder = self.current_dir() or os.path.dirname(paths[0])
        ok, message = plugin_registry.launch(plugin, paths, folder, failed)
        if ok:
            self.host.flash(f'Opening in {plugin["name"]}…')
        else:
            self.host.flash_error(message)

    def _plugin_actions(self, targets):
        paths = [e.path for e in targets if e.path and not e.special and not e.is_dir]
        out = []
        if paths and self.kind != 'trash':
            out = [(f'Open in {p["name"]}', lambda p=p: self.run_plugin(p, paths), '')
                   for p in plugin_registry.openers(paths[0])[:6]]
        chosen = [e.path for e in targets if e.path and not e.special]
        return out + extensions.context_actions(self.host, chosen, self.current_dir())

    def _on_activate_many(self, entries):
        files = [e for e in entries if not e.is_dir]
        chooser = getattr(self.host, 'chooser', None)
        if chooser is not None and files:
            chooser.pick(files)
            return
        if not files:
            self.host.flash('Select a single folder to open it')
            return
        for entry in files[:20]:
            self.open_entry(entry, quiet=True)
        self.host.flash('Opening' + f' {len(files)} ' + 'files' + '…')

    def activate_entry(self, entry):
        """Open an entry as a double-click would (used by the places sidebar)."""
        self._on_activate(entry)

    def drop_paths(self, paths, destination, copy):
        self._on_drop_paths(paths, destination, copy)

    def _on_middle_click(self, entry):
        if entry is not None and entry.is_dir and entry.path and entry.special not in ('connect', 'netbookmark'):
            self.host.open_tab(entry.path)

    def _on_hover(self, entry):
        self.hover_entry = entry
        self._notify('hover')

    def _on_selection(self, entries):
        self.selection = entries
        self._notify('selection')

    def _on_query(self, text):
        self.search_bar.mirror(text)                      # typing into the view (type-to-search) shows up in the open search bar
        if self._deep:
            self._schedule_deep()
        self._notify('query')

    # ------------------------------------------------------------------ drives / network
    def _activate_drive(self, entry):
        if entry.path:
            self.navigate(entry.path)
            return
        self.host.flash('Mounting' + f' {entry.name}…')

        def done(ok, error):
            if ok:
                self.refresh()
                self.host.flash(f'{entry.name} ' + 'mounted')
            else:
                self.host.flash_error('Couldn’t mount' + f' {entry.name}: {error}')
        places.mount_volume(entry.ref, done)

    def _unmount(self, entry, eject):
        def done(ok, error):
            self.host.flash((f'{entry.name} ' + ('ejected' if eject else 'unmounted')) if ok else 'Couldn’t unmount' + f': {error}', not ok)
            self.host.refresh_places()
        places.unmount(entry.ref, done, eject)

    def connect_server(self):
        ConnectDialog(self.get_root(), lambda uri, remember: self._connect_uri(uri, remember)).present()

    def _connect_uri(self, uri, remember, label=None):
        self.host.flash('Connecting to' + f' {uri}…')

        def done(ok, result):
            if not ok:
                self.host.flash_error(result)
                return
            if remember:
                places.add_network_bookmark(uri, label)
                self.host.refresh_places()
            self.navigate(result)
        try:
            places.connect_uri(uri, Gtk.MountOperation.new(self.get_root()), done)
        except Exception as exc:
            self.host.flash_error('Could not connect' + f': {exc}')

    def forget_network(self, entry):
        places.remove_network_bookmark(entry.ref)
        self.refresh_if(PLACES_LOCATION)

    # ------------------------------------------------------------------ selection helpers
    def targets(self, entry=None):
        """The entries an action applies to: the selection (if it contains `entry`), else `entry`, else the focused tile."""
        chosen = list(self.selection)
        if entry is not None and entry not in chosen:
            chosen = [entry]
        if not chosen:
            focused = self.canvas.focused_entry()
            chosen = [focused] if focused else []
        return chosen

    @staticmethod
    def real_paths(entries):
        return [e.path for e in entries if e.path and e.special not in PLACE_SPECIALS and fs.quick_lexists(e.path)]

    def current_dir(self):
        return self.location if self.kind == 'dir' and not self._deep_active else None

    # ------------------------------------------------------------------ opening
    def _open_via_cache(self, entry, app=None):
        """Cloud files you look at (pictures, sound, video, PDF; see Preferences > Cloud) open from Hive's own file cache: the first time
        a download with a progress bar you can cancel, afterwards at once and without the network. -> True when this took over."""
        try:
            from .cloud import fileopen, filecache
            mode, info = fileopen.plan(entry.path, entry.kind, entry.content_type, entry.size, entry.mtime)
        except Exception as exc:
            log_warn(f'file cache: {exc!r}')
            return False

        def launch(path):
            if app is not None:
                ok, error = openwith.launch(app, [path], self.get_display().get_app_launch_context())
            else:
                ok, error = fs.open_path(path)
            if not ok:
                self.host.flash_error(error)
        if mode == 'cached':
            perf.count('cloud_file_cache_hit')
            launch(info)
            return True
        if mode != 'download':
            return False
        account, rel = info
        source, size = entry.path, entry.size

        def fetch(progress, cancelled):
            return filecache.cache.fetch(account, rel, source, progress, cancelled)

        def finished(op):
            if op.state == 'done' and op.results:
                launch(op.results[0])
        self.host.ops.download('Downloading' + f' “{entry.name}”', size, fetch, finished)
        return True

    def open_entry(self, entry, quiet=False):
        if entry.path and not entry.is_dir and self._open_archive(entry):
            return
        if entry.path and not entry.is_dir and self._open_via_cache(entry):
            return
        ok, error = fs.open_path(entry.path, entry.content_type)
        if ok:
            if not quiet:
                self.host.flash('Opening' + f' “{entry.name}”…')
        else:
            self.host.flash_error(error)

    def _open_archive(self, entry):
        """Double-click / Open on an archive. 'auto': a real archive manager that is the default keeps the file; when the default is a
        file manager (GNOME: Nautilus) or nothing, Hive unpacks it itself, next to the archive. -> True when handled here."""
        mode = self.options.get('archive_open', 'auto')
        if mode == 'app' or not is_plain_archive(entry.path):
            return False
        if mode == 'auto':
            default, _others = openwith.apps_for(entry.content_type)
            if default is not None and not openwith.is_file_manager(default):
                return False
        busy = any(o.kind == 'extract' and o.state in ('queued', 'running') and entry.name in o.label for o in self.host.ops.ops)
        if not busy:                                             # a double double-click must not unpack it twice
            self.extract(entry)
        return True

    def open_path(self, path):
        ok, error = fs.open_path(path)
        if not ok:
            self.host.flash_error(error)

    def open_with(self, entries, app):
        if len(entries) == 1 and entries[0].path and not entries[0].is_dir and self._open_via_cache(entries[0], app):
            return
        ok, error = openwith.launch(app, self.real_paths(entries), self.get_display().get_app_launch_context())
        if not ok:
            self.host.flash_error(error)

    def choose_app(self, entries):
        entry = entries[0]
        AppChooser(self.get_root(), openwith.all_apps(), entry.content_type,
                   lambda app, make_default: self._app_chosen(entries, app, make_default)).present()

    def _app_chosen(self, entries, app, make_default):
        if make_default and entries[0].content_type:
            try:
                app.set_as_default_for_type(entries[0].content_type)
            except GLib.Error as error:
                self.host.flash_error(error.message)
        self.open_with(entries, app)

    # ------------------------------------------------------------------ clipboard / delete / create
    def copy_selection(self, cut=False, entries=None):
        paths = self.real_paths(entries or self.targets())
        if not paths:
            self.host.flash('Select something first')
            return
        action = 'cut' if cut else 'copy'
        self.host.set_clip(action, paths)
        try:
            clipboard.set_files(self.get_clipboard(), action, paths)
        except Exception as exc:
            log_error(f'clipboard: {exc!r}')
        self.host.flash(('Cut' if cut else 'Copied') + f' {len(paths)} ' + ('item' if len(paths) == 1 else 'items'))

    def paste(self, destination=None):
        destination = destination or self.current_dir()
        if not destination:
            self.host.flash('Open a folder to paste into')
            return
        try:
            clipboard.read_files(self.get_clipboard(), lambda action, paths: self._do_paste(action, paths, destination))
        except Exception as exc:
            log_error(f'paste: {exc!r}')
            self._do_paste('copy', [], destination)

    def open_clipboard_path(self):
        """Ctrl+Shift+V / "Open Path from Clipboard": a folder path that was COPIED AS TEXT (from a terminal, a document, a chat) is opened here;
        for a file path its folder opens with the file selected."""
        def got(text):
            path = clipboard.path_from_text(text)
            if not path:
                self.host.flash('The clipboard does not hold a path that exists')
            elif fs.quick_isdir(path, known=False):
                self.navigate(path)
            else:
                self.navigate(os.path.dirname(path) or '/', select_paths=[path])
        try:
            clipboard.read_text(self.get_clipboard(), got)
        except Exception as exc:
            log_error(f'clipboard path: {exc!r}')

    def _do_paste(self, action, paths, destination):
        if not paths and self.host.clip:
            action, paths = self.host.clip
        paths = [p for p in paths if os.path.lexists(p)]
        if not paths:
            self.open_clipboard_path()                   # no files on the clipboard: maybe a path as text (then open it instead of "nothing")
            return
        if action == 'cut':
            self.host.ops.move(paths, destination)
            self.host.set_clip(None, [])
        else:
            self.host.ops.copy(paths, destination)

    def transfer_to_other(self, entries, move):
        other = self.host.other_pane(self)
        paths = self.real_paths(entries or self.targets())
        destination = other.current_dir() if other is not None else None
        if not paths or not destination:
            self.host.flash('Open the second pane on a folder first (F3)')
            return
        (self.host.ops.move if move else self.host.ops.copy)(paths, destination)

    def trash_selection(self, entries=None):
        entries = entries or self.targets()
        if self.kind == 'trash':
            self.delete_selection(entries)
            return
        self.trash_paths(self.real_paths(entries))

    def trash_paths(self, paths):
        """Move to the Trash - or, for cloud files, delete (the provider's own bin takes them where there is one). Asks first as the
        options say; a delete that cannot be taken back is always asked."""
        if not paths:
            return
        what = f'“{os.path.basename(paths[0])}”' if len(paths) == 1 else f'{len(paths)} ' + 'items'
        run = lambda: self.host.ops.trash(paths)
        ask = self.options.get('confirm_trash', False)
        if any(fs.is_remote(p) for p in paths):
            place = self._recycle_bin(paths)
            if place:
                if ask or self.options.get('confirm_delete', True):
                    confirm(self.get_root(), 'Delete from the cloud?', '%s goes to %s. You can restore it on the provider’s website.' % (what, place), 'Delete', run)
                    return
            else:
                confirm(self.get_root(), 'Delete permanently?', f'{what} ' + 'will be deleted for good. This cannot be undone.', 'Delete', run)
                return
        elif ask:
            confirm(self.get_root(), 'Move to Trash?', f'{what} ' + 'will be moved to the Trash.', 'Move to Trash', run)
            return
        run()

    @staticmethod
    def _recycle_bin(paths):
        """The bin ALL of the cloud `paths` go to, or '' if any of them is gone for good."""
        try:
            from .cloud import manager as cloud_manager
            found = {cloud_manager.recycle_bin(p) for p in paths if fs.is_remote(p)}
        except Exception as exc:
            log_warn(f'recycle bin: {exc!r}')
            return ''
        return found.pop() if len(found) == 1 else ''

    def delete_selection(self, entries=None):
        entries = entries or self.targets()
        paths = self.real_paths(entries)
        if not paths:
            return
        if any(fs.is_remote(p) for p in paths) and self.kind != 'trash':
            self.trash_paths(paths)                   # on a cloud mount there is only one kind of delete: say what it really does
            return
        what = f'“{os.path.basename(paths[0])}”' if len(paths) == 1 else f'{len(paths)} ' + 'items'
        in_trash = self.kind == 'trash'

        def go():
            self.host.ops.delete(paths)
            if in_trash:
                for path in paths:
                    try:
                        os.remove(os.path.join(trashbin.info_dir(), os.path.basename(path) + '.trashinfo'))
                    except OSError:
                        pass

        if self.options['confirm_delete'] or in_trash:
            confirm(self.get_root(), 'Delete permanently?', f'{what} ' + 'will be deleted for good. This cannot be undone.', 'Delete', go)
        else:
            go()

    def restore_selection(self, entries=None):
        names = [os.path.basename(e.path) for e in (entries or self.targets()) if e.special == 'trashed']
        if names:
            self.host.ops.restore(names)

    def empty_trash(self):
        if not self._raw:
            self.host.flash('The Trash is already empty')
            return

        def go():
            def work():
                count, errors = trashbin.empty()
                GLib.idle_add(lambda: (self._after_empty(count, errors), GLib.SOURCE_REMOVE)[1])
            workers.submit(work)
            self.host.flash('Emptying the Trash…')
        confirm(self.get_root(), 'Empty the Trash?', 'All items in the Trash will be deleted for good.', 'Empty Trash', go)

    def _after_empty(self, count, errors):
        self.host.flash('Deleted' + f' {count} ' + ('item' if count == 1 else 'items') + (f' ({len(errors)} ' + 'failed' + ')' if errors else ''), bool(errors))
        self.refresh()

    def new_item(self, folder=True):
        directory = self.current_dir()
        if not directory:
            self.host.flash('Open a folder first')
            return
        (self.host.ops.new_folder if folder else self.host.ops.new_file)(directory)

    def begin_rename(self, entry):
        if entry.special:
            return
        anchor = self.canvas.anchor_for(entry.path) or self.canvas.focus_anchor()
        if anchor is None:
            return
        x, y, radius = anchor
        self.rename_popover.show(entry, x, y, radius, lambda name, set_error: self._commit_rename(entry, name, set_error))

    def _commit_rename(self, entry, new_name, set_error):
        def done(ok, result):
            if ok:
                self.rename_popover.close()
                if result != entry.path:
                    self.host.ops.rename(entry.path, result)
                    self.host.tag_store.rename(entry.path, result)
                self.refresh(select_paths=[result])
            else:
                set_error(result)
        fs.rename(entry.path, new_name, done)

    def rename_selection(self):
        entries = [e for e in self.targets() if not e.special]
        if len(entries) > 1:
            self.batch_rename(entries)
        elif entries:
            self.begin_rename(entries[0])

    def batch_rename(self, entries):
        entries = [e for e in entries if not e.special and self.current_dir()]
        if len(entries) < 2:
            self.host.flash('Select two or more items in a folder to batch rename')
            return
        BatchRenameDialog(self.get_root(), self.current_dir(), entries, lambda moves: self.host.ops.batch_rename(moves)).present()

    def compress(self, entries):
        paths = self.real_paths(entries)
        if not paths:
            return
        CompressDialog(self.get_root(), paths, lambda destination, key: self.host.ops.compress(paths, destination, key)).present()

    def extract(self, entry):
        if entry is None or not detect_archive(entry.path):
            self.host.flash('This is not an archive I can open')
            return
        self.host.ops.extract(entry.path)

    def link(self, entries):
        paths = self.real_paths(entries)
        if paths:
            self.host.ops.link(paths)

    def show_properties(self, entries=None):
        entries = entries or self.targets()
        if not entries and self.current_dir():
            entries = [fs.entry_from_path(self.current_dir())]
        entries = [e for e in entries if e.path and fs.quick_exists(e.path)]
        if entries:
            PropertiesWindow(self.get_root(), entries).present()

    def toggle_bookmark(self, entry=None):
        target = entry.path if isinstance(entry, fs.FileEntry) else self.current_dir()
        if not target or not fs.quick_isdir(target):
            return
        label = os.path.basename(target) or target
        if places.is_bookmarked(target):
            places.remove_bookmark(target)
            self.host.flash('Removed bookmark' + f' “{label}”')
        else:
            places.add_bookmark(target)
            self.host.flash('Bookmarked' + f' “{label}” (' + 'see Places' + ')')
        self.host.refresh_places()

    def open_terminal(self, entry=None):
        directory = entry.path if isinstance(entry, fs.FileEntry) and entry.is_dir else self.current_dir()
        if not directory:
            return
        ok, error = openwith.open_terminal(directory, self.options.get('terminal_command', ''), self.host.flash_error)
        if not ok:
            self.host.flash_error(error)

    def copy_path(self, entries=None):
        paths = self.real_paths(entries or self.targets()) or ([self.current_dir()] if self.current_dir() else [])
        if paths:
            self.host.copy_text('\n'.join(paths), 'path' if len(paths) == 1 else 'paths')

    def show_in_folder(self, entry):
        self.navigate(os.path.dirname(entry.path) or '/', select_paths=[entry.path])

    def preview(self):
        entry = self.canvas.focused_entry() or (self.selection[0] if self.selection else None)
        if entry is not None and not entry.special:
            PreviewWindow(self.get_root(), entry).present()

    def run_action(self, action, entries):
        paths = self.real_paths(entries)
        cwd = self.current_dir() or os.path.dirname(paths[0]) if paths else fs.home_dir()
        try:
            argv = useractions.build_argv(action, paths, cwd or fs.home_dir())
            if action.get('terminal'):
                argv = openwith.terminal_command(cwd or fs.home_dir(), command=argv)
                if argv is None:
                    raise ValueError('no terminal emulator found')
            from gi.repository import Gio
            launcher = Gio.SubprocessLauncher.new(Gio.SubprocessFlags.STDOUT_SILENCE | Gio.SubprocessFlags.STDERR_SILENCE)
            launcher.set_cwd(cwd or fs.home_dir())
            launcher.setenv('HIVE_FILES', '\n'.join(paths), True)
            proc = launcher.spawnv(argv)
            proc.wait_async(None, lambda p, r: None)
            self.host.flash(f'{action["name"]}: ' + 'started')
        except (ValueError, GLib.Error) as exc:
            self.host.flash_error(f'{action["name"]}: {getattr(exc, "message", None) or exc}')

    def open_in_new_tab(self, entry):
        if entry is not None and entry.is_dir and entry.path:
            self.host.open_tab(entry.path)

    # ------------------------------------------------------------------ drag and drop
    def _on_canvas_drop(self, paths, target_entry, copy):
        if isinstance(target_entry, str) and target_entry == 'up':
            # dropped on the centre tile: into the PARENT of the folder shown (abcd/defg -> a file dropped on "defg" goes to abcd/)
            here = (self.current_dir() or '').rstrip('/')
            parent = os.path.dirname(here) if here else ''
            if not here or parent == here or not os.path.isdir(parent):
                self.host.flash('There is no folder above this one')
                return
            self._on_drop_paths(paths, parent, copy)
            return
        destination = target_entry.path if target_entry is not None else self.current_dir()
        self._on_drop_paths(paths, destination, copy)

    def _on_drop_paths(self, paths, destination, copy):
        if not destination or not fs.quick_isdir(destination):
            self.host.flash('Drop files on a folder')
            return
        if not copy:
            paths = [p for p in paths if os.path.dirname(p.rstrip('/')) != destination.rstrip('/')]
        if not paths:
            return
        (self.host.ops.copy if copy else self.host.ops.move)(paths, destination)

    # ------------------------------------------------------------------ more file-manager actions
    def _template_actions(self):
        """'New "Letter.odt"' entries for the files in ~/Templates (a few, in the empty-space menu)."""
        if self.kind != 'dir':
            return []
        folder = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_TEMPLATES)
        if not folder or not os.path.isdir(folder) or os.path.realpath(folder) == os.path.realpath(os.path.expanduser('~')):
            return []
        try:
            names = sorted(n for n in os.listdir(folder) if not n.startswith('.') and os.path.isfile(os.path.join(folder, n)))
        except OSError:
            return []
        if not names:
            return []
        return [('', None, 'sep')] + [('New' + f' “{name}”', lambda n=name: self.new_from_template(os.path.join(folder, n)), '')
                                      for name in names[:8]]

    def new_from_template(self, source):
        destination = self.current_dir()
        if destination and os.path.isfile(source):
            self.host.ops.copy([source], destination)

    def copy_names(self, entries=None):
        names = [os.path.basename(p.rstrip('/')) for p in self.real_paths(entries or self.targets())]
        if names:
            self.host.copy_text('\n'.join(names), 'name' if len(names) == 1 else 'names')

    def set_executable(self, entries, executable):
        changed = 0
        for path in self.real_paths(entries):
            try:
                if os.path.isdir(path):
                    continue
                mode = os.stat(path).st_mode
                new = (mode | 0o111) if executable else (mode & ~0o111)
                if new != mode:
                    os.chmod(path, new)
                    changed += 1
            except OSError as exc:
                self.host.flash_error(f'{os.path.basename(path)}: {exc.strerror or exc}')
        if changed:
            self.host.flash(('Made executable' if executable else 'Removed execute permission') + f' ({changed})')
            self.refresh()

    def copy_move_to(self, entries, move):
        paths = self.real_paths(entries)
        if not paths:
            self.host.flash('Select something first')
            return
        run = self.host.ops.move if move else self.host.ops.copy
        choose_folder(self.get_root(), 'Move to…' if move else 'Copy to…', lambda dest: run(paths, dest), self.current_dir())

    def duplicate(self, entries):
        """Copy next to the original; the operations engine names the copy 'name (copy)'."""
        by_folder = {}
        for path in self.real_paths(entries):
            by_folder.setdefault(os.path.dirname(path.rstrip('/')) or '/', []).append(path)
        if not by_folder:
            self.host.flash('Select something first')
            return
        for folder, paths in by_folder.items():
            self.host.ops.copy(paths, folder)

    def select_pattern(self):
        """Select every item whose name matches a wildcard pattern such as *.png (several: *.png; *.jpg)."""
        if self.kind not in ('dir', 'recent'):
            return

        def apply(text):
            import fnmatch
            patterns = [p.strip().casefold() for p in text.replace(';', ',').split(',') if p.strip()]
            if not patterns:
                return
            hits = [e.path for e in self.canvas.shown_entries() if any(fnmatch.fnmatchcase(e.name_cf, p) for p in patterns)]
            if hits:
                self.canvas.select_paths(hits)
                self.host.flash(f'{len(hits)} ' + 'selected')
            else:
                self.host.flash('Nothing matches' + f' “{text}”')
        PromptDialog(self.get_root(), 'Select by Pattern', 'Names matching (wildcards: *.png, report-?.txt; separate several with commas)',
                     '*.', 'Select', apply).present()

    def open_in_new_window(self, entry=None):
        path = entry.path if entry is not None and entry.is_dir else self.current_dir()
        if path:
            self.host.open_window(path)

    # ------------------------------------------------------------------ search (this folder / all subfolders)
    def current_spec(self):
        return SearchSpec(self.canvas.query, show_hidden=self.options['show_hidden'], **self.search_opts)

    def open_search(self, deep=None, focus=True):
        """Show the search bar (Ctrl+F). `deep` True / False picks the scope, None keeps it (default: the `search_scope` option)."""
        if self.kind in ('places', 'trash') and deep:
            self.host.flash('Search subfolders works inside a folder')
            deep = False
        if deep is None and not self.search_bar.is_open():
            deep = self.options.get('search_scope', 'folder') == 'deep' and self.kind == 'dir'
        self.search_bar.open(focus)
        if deep is not None:
            self.set_scope(bool(deep) and self.kind == 'dir')

    def close_search(self):
        """Esc in the bar: stop, clear the words and the filters, back to the plain folder."""
        self._end_search(restore=True)
        self.canvas.set_query('')
        self._apply_entries(True)

    def _end_search(self, restore=False):
        """Leave search completely: subfolder scope, filters, the bar."""
        self.search_opts.update({'contents': False, 'match_case': False, 'kind': 'any', 'modified': 'any', 'size': 'any'})
        self._leave_deep(restore)
        if self.search_bar.is_open():
            self.search_bar.close()
        self.search_bar.set_status('', False)

    def set_scope(self, deep):
        """Search in this folder only (False) or in every subfolder too (True)."""
        deep = bool(deep) and self.kind == 'dir'
        if deep == self._deep:
            self.search_bar.sync()
            return
        if deep:
            self._deep = True
            self.canvas.local_filter = False
            self._notify('query')
            self._start_deep_now()
        else:
            self._leave_deep(restore=False)
            self.canvas.local_filter = True
            self.canvas.set_query(self.canvas.query)       # re-apply the words as the plain filter
            self._apply_entries(True)
        self.search_bar.sync()

    def toggle_deep(self):
        """Menu entry 'Search Subfolders': open the bar in subfolder scope (or leave subfolder scope)."""
        if self.kind != 'dir':
            self.host.flash('Search subfolders works inside a folder')
            return
        if self._deep:
            self.set_scope(False)
        else:
            self.open_search(deep=True)

    def set_search_option(self, **changes):
        """Filters and switches of the search bar (kind, modified, size, contents, match_case)."""
        before = dict(self.search_opts)
        self.search_opts.update(changes)
        if self.search_opts == before:
            return
        if self.search_opts['contents'] and not self._deep and self.kind == 'dir':
            self.set_scope(True)                               # file contents are only searched together with the subfolders
        if self._deep:
            self._schedule_deep()
        else:
            self._apply_entries(True)
        self.search_bar.sync()
        self._notify('query')

    def _leave_deep(self, restore):
        """Stop searching subfolders (scope back to this folder only)."""
        if not self._deep:
            return
        self._search.cancel()
        for timer in (self._deep_timer, self._deep_show_timer):
            if timer:
                GLib.source_remove(timer)
        self._deep_timer = self._deep_show_timer = 0
        self._deep = False
        self._deep_active = False
        self._deep_results = []
        self._deep_shown = False
        self._deep_note = ''
        self.canvas.local_filter = True
        self.canvas.extra_message = ''
        if restore:
            self.canvas.set_query('')
            self._apply_entries(False)
        self.search_bar.set_status('', False)
        self._notify('query')

    def _schedule_deep(self):
        if self._deep_timer:
            GLib.source_remove(self._deep_timer)
        self._deep_timer = GLib.timeout_add(280, self._start_deep)

    def _start_deep_now(self):
        if self._deep_timer:
            GLib.source_remove(self._deep_timer)
            self._deep_timer = 0
        self._start_deep()

    def _start_deep(self):
        self._deep_timer = 0
        spec = self.current_spec()
        self._search.cancel()
        self._deep_results = []
        if spec.is_empty() or not self._deep:
            self._deep_active = False
            self._deep_note = ''
            self._deep_shown = False
            self.canvas.extra_message = ''
            self.search_bar.set_status('', False)
            self._apply_entries(False)
            return GLib.SOURCE_REMOVE
        self._deep_active = True
        self._deep_note = 'Searching…'
        self._show_deep()
        self.search_bar.set_status('Searching…', True)
        self._search.start(self.location, spec, self._on_deep_batch, self._on_deep_done, self._on_deep_progress)
        return GLib.SOURCE_REMOVE

    def _on_deep_batch(self, batch):
        self._deep_results.extend(batch)
        if not self._deep_show_timer:
            self._deep_show_timer = GLib.timeout_add(400, self._flush_deep)

    def _on_deep_progress(self, folders, found):
        self.search_bar.set_status(f'{found:,} ' + ('found' if found != 1 else 'found') + f' · {folders:,} ' + 'folders searched', True)

    def _flush_deep(self):
        self._deep_show_timer = 0
        self._deep_note = '' if self._deep_results else 'Searching…'
        self._show_deep()
        return GLib.SOURCE_REMOVE

    def _on_deep_done(self, total, truncated, folders):
        if self._deep_show_timer:
            GLib.source_remove(self._deep_show_timer)
            self._deep_show_timer = 0
        self._deep_note = '' if total else 'No matches in subfolders'
        self._show_deep()
        word = 'result' if total == 1 else 'results'
        text = f'{total:,}{"+" if truncated else ""} {word} · {folders:,} ' + 'folders searched'
        if truncated:
            text += ' · showing the first results only'
        self.search_bar.set_status(text, False)

    def _show_deep(self):
        entries = self._view_entries()
        self.canvas.extra_message = self._deep_note
        self.canvas.context = (self.location, 'search')
        self.canvas.set_entries(entries, 'Search', True, self._deep_shown, None, keep_query=True)
        self._deep_shown = True
        self._notify('entries')

    # ------------------------------------------------------------------ menus
    def _on_context(self, entry, x, y):
        self.host.pane_activated(self)
        self.rename_popover.close()
        targets = self.targets(entry) if entry is not None else []
        with perf.span('context_menu_build', n=len(targets)):
            actions = self.context_actions(entry, targets)
        extra = []
        if actions and self.kind == 'dir':
            actions, extra = menuconfig.apply(actions, self.options, 'item')
        if not actions:
            return
        if entry is None:
            title = self.title
            subtitle = 'This folder' if self.kind == 'dir' else ''
        elif len(targets) > 1:
            title, subtitle = f'{len(targets)} ' + 'items', ''
        else:
            title = entry.name
            subtitle = entry.subtitle or KIND_LABELS.get(entry.kind, 'File')
        self.menu.show(title, subtitle, x, y, actions, extra=extra)

    def _tag_row(self, targets):
        paths = self.real_paths(targets)

        def build(popover):
            box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
            box.add_css_class('hive-menu-tagrow')
            label = Gtk.Label(label='Tags')
            label.add_css_class('hive-menu-sub')
            label.set_margin_end(6)
            box.append(label)
            have = {t.lower() for p in paths for t in self.host.tag_store.get(p)}
            for key, name, color in tag_tools.STANDARD:
                button = ClickBox()
                button.add_css_class('hive-tagdot')
                button.set_tooltip_text(name)
                marker = Gtk.Label()
                hexa = '#%02x%02x%02x' % tuple(int(c * 255) for c in color)
                marker.set_markup(f'<span foreground="{hexa}">{"●" if key in have else "○"}</span>')
                button.append(marker)

                def toggled(_b, k=key):
                    popover.popdown()
                    self.host.tag_store.toggle(paths, k)
                    self.host.tags_changed(paths)
                button.on_click = toggled
                box.append(button)
            return box
        return (build, None, 'widget')

    def context_actions(self, entry, targets):
        sep = ('', None, 'sep')
        if self.kind == 'places':
            if entry is None:
                return [('Connect to Server…', self.connect_server, '')]
            actions = [('Open', lambda: self._on_activate(entry), '')]
            if entry.special == 'drive' and entry.path and entry.ref is not None:
                actions += [sep, ('Unmount', lambda: self._unmount(entry, False), ''), ('Eject', lambda: self._unmount(entry, True), '')]
            if entry.special == 'bookmark':
                actions += [sep, ('Remove Bookmark', lambda: self.toggle_bookmark(entry), '')]
            if entry.special == 'netbookmark':
                actions += [sep, ('Forget This Server', lambda: self.forget_network(entry), 'danger')]
            if entry.path and entry.is_dir and entry.special != 'connect':
                actions += [sep, ('Open in New Tab', lambda: self.open_in_new_tab(entry), '')]
            return actions
        if self.kind == 'recent' and entry is None:
            return []
        if self.kind == 'trash':
            if entry is None:
                return [('Empty Trash', self.empty_trash, 'danger' if self._raw else 'disabled')]
            return [('Restore', lambda: self.restore_selection(targets), ''), ('Delete Permanently', lambda: self.delete_selection(targets), 'danger'),
                    sep, ('Properties', lambda: self.show_properties(targets), '')]
        other = self.host.other_pane(self)
        other_ok = other is not None and other.current_dir() is not None
        if entry is None and self._deep_active:  # empty space inside the search results: batch operations on ALL results
            found = [e for e in self._deep_results if e.path and not e.special]
            state = '' if found else 'disabled'
            return [('Select All Results' + f' ({len(found)})', self.canvas.select_all, state), sep,
                    ('Copy All Results to…', lambda: self.copy_move_to(list(found), False), state),
                    ('Move All Results to…', lambda: self.copy_move_to(list(found), True), state),
                    ('Compress All Results…', lambda: self.compress(list(found)), state),
                    ('Copy All Paths', lambda: self.copy_path(list(found)), state), sep,
                    ('Delete All Results…' if found and fs.is_remote(found[0].path) else 'Move All Results to Trash', lambda: self.trash_selection(list(found)), 'danger' if found else 'disabled'), sep,
                    ('Leave Search', self.close_search, '')]
        if entry is None:  # empty space inside a folder
            actions = [('New Folder', lambda: self.new_item(True), ''), ('New File', lambda: self.new_item(False), ''),
                       sep, ('Paste', self.paste, ''), ('Open Path from Clipboard', self.open_clipboard_path, ''), ('Select All', self.canvas.select_all, ''),
                       ('Select by Pattern…', self.select_pattern, ''),
                       ('Hide Hidden Files' if self.options['show_hidden'] else 'Show Hidden Files', self.host.toggle_hidden, ''),
                       sep, ('Open Terminal Here', self.open_terminal, ''), ('Bookmark This Folder', self.toggle_bookmark, ''),
                       ('Open in New Tab', lambda: self.host.open_tab(self.location), '')]
            if admin_tools.available() and not fs.is_remote(self.location):      # root cannot enter a user's FUSE mount
                actions.append(('Open This Folder as Administrator', lambda: self.host.open_admin(self.location), ''))
            if not menuconfig.is_hidden(self.options, 'templates'):
                actions += self._template_actions()
            actions += [sep, ('Properties', self.show_properties, '')]
            return actions
        many = len(targets) > 1
        actions = [('Open', lambda: self._on_activate_many(targets) if many else self._on_activate(entry), '')]
        if not many and entry.is_dir:
            actions.append(('Open in New Tab', lambda: self.open_in_new_tab(entry), ''))
            actions.append(('Open in New Window', lambda: self.open_in_new_window(entry), ''))
            if admin_tools.available() and not fs.is_remote(entry.path):
                actions.append(('Open as Administrator', lambda: self.host.open_admin(entry.path), ''))
        if not many and not entry.is_dir:
            default, others = openwith.apps_for(entry.content_type, max(0, int(self.options.get('open_with_count', 3))))
            for app in ([default] if default is not None else []) + others:
                actions.append(('Open with %s' % app.get_name(), lambda a=app: self.open_with([entry], a), ''))
            actions.append(('Open With…', lambda: self.choose_app([entry]), ''))
        actions += [sep, ('Cut', lambda: self.copy_selection(True, targets), ''), ('Copy', lambda: self.copy_selection(False, targets), '')]
        if not many and entry.is_dir:
            actions.append(('Paste Into Folder', lambda: self.paste(entry.path), ''))
        if other_ok:
            actions += [('Copy to Other Pane', lambda: self.transfer_to_other(targets, False), ''),
                        ('Move to Other Pane', lambda: self.transfer_to_other(targets, True), '')]
        actions += [('Copy to…', lambda: self.copy_move_to(targets, False), ''), ('Move to…', lambda: self.copy_move_to(targets, True), ''),
                    ('Duplicate', lambda: self.duplicate(targets), '')]
        actions.append(sep)
        actions.append(('Rename…' if not many else 'Batch Rename…', (lambda: self.begin_rename(entry)) if not many else (lambda: self.batch_rename(targets)), ''))
        remote = bool(entry.path) and fs.is_remote(entry.path)
        actions.append(('Move to Trash' if not remote else 'Delete from Cloud…', lambda: self.trash_selection(targets), 'danger'))
        actions.append(sep)
        if not many and detect_archive(entry.path) and not entry.is_dir:
            actions.append(('Extract Here', lambda: self.extract(entry), ''))
        if many or entry.is_dir or not already_compressed(entry.path):
            actions.append(('Compress…', lambda: self.compress(targets), ''))
        if not remote:                                            # cloud storage has no symbolic links
            actions.append(('Create Link', lambda: self.link(targets), ''))
        actions.append(sep)
        actions.append(self._tag_row(targets))
        custom = [a for a in useractions.load() if useractions.applicable(a, targets)] if not menuconfig.is_hidden(self.options, 'custom_actions') else []
        if custom:
            actions.append(sep)
            actions += [(a['name'], lambda a=a: self.run_action(a, targets), '') for a in custom[:8]]
        found = script_tools.list_scripts() if not menuconfig.is_hidden(self.options, 'scripts') else []
        if found and self.kind == 'dir':
            actions.append(sep)
            actions += [('Script: ' + name, lambda p=path: self.run_script(p, targets), '') for name, path in found]
        actions.append(sep)
        actions.append(('Copy Path', lambda: self.copy_path(targets), ''))
        actions.append(('Copy Name', lambda: self.copy_names(targets), ''))
        plain = [e for e in targets if not e.is_dir and not e.special and e.path]
        if plain and self.kind == 'dir':
            remote = fs.is_remote(plain[0].path)          # chmod does nothing on a cloud mount, and asking waits for it
            runnable = not remote and all(os.access(e.path, os.X_OK) for e in plain)
            if not remote and (runnable or any(can_be_program(e.name, e.content_type) for e in plain)):
                actions.append(('Remove Execute Permission' if runnable else 'Make Executable', lambda: self.set_executable(plain, not runnable), ''))
        if not many and entry.is_dir:
            actions += [('Remove Bookmark' if places.is_bookmarked(entry.path) else 'Add Bookmark', lambda: self.toggle_bookmark(entry), ''),
                        ('Open Terminal Here', lambda: self.open_terminal(entry), '')]
        if not many and (self._deep_active or self.kind == 'recent'):
            actions.append(('Show in Folder', lambda: self.show_in_folder(entry), ''))
        added = self._plugin_actions(targets)
        if added:
            actions += [sep, *added]
        actions += [sep, ('Properties', lambda: self.show_properties(targets), '')]
        return actions

    def run_script(self, path, targets):
        selected = [e.path for e in targets if e.path and not e.special]
        ok = script_tools.run_script(path, selected, self.current_dir(),
                                     lambda message: GLib.idle_add(lambda: (self.host.flash_error('Script failed: ' + message), GLib.SOURCE_REMOVE)[1]))
        if ok:
            self.host.flash('Running %s' % os.path.basename(path))

    # ------------------------------------------------------------------ keyboard (pane-level shortcuts)
    def handle_key(self, keyval, state):
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
        shift = bool(state & Gdk.ModifierType.SHIFT_MASK)
        alt = bool(state & Gdk.ModifierType.ALT_MASK)
        lower = Gdk.keyval_to_lower(keyval)
        if ctrl:
            handlers = {
                Gdk.KEY_c: (self.copy_path if shift else (lambda: self.copy_selection(False))),
                Gdk.KEY_x: lambda: self.copy_selection(True), Gdk.KEY_v: (self.open_clipboard_path if shift else self.paste), Gdk.KEY_a: self.canvas.select_all,
                Gdk.KEY_i: self.canvas.invert_selection, Gdk.KEY_h: self.host.toggle_hidden, Gdk.KEY_d: self.toggle_bookmark,
                Gdk.KEY_f: self.open_search, Gdk.KEY_z: (self.host.redo if shift else self.host.undo), Gdk.KEY_y: self.host.redo,
                Gdk.KEY_n: (lambda: self.new_item(True)) if shift else None,
            }
            action = handlers.get(lower)
            if action is not None:
                action()
                return True
        if keyval in (Gdk.KEY_Delete, Gdk.KEY_KP_Delete):
            (self.delete_selection if shift else self.trash_selection)()
            return True
        if keyval == Gdk.KEY_F2:
            self.rename_selection()
            return True
        if keyval == Gdk.KEY_F4:
            self.open_terminal()
            return True
        if keyval == Gdk.KEY_F5:
            self.reload()
            return True
        if keyval == Gdk.KEY_F7:
            self.transfer_to_other(self.targets(), False)
            return True
        if keyval == Gdk.KEY_F8:
            self.transfer_to_other(self.targets(), True)
            return True
        if keyval == Gdk.KEY_space and not self.canvas.query:
            self.preview()
            return True
        if alt:
            if keyval == Gdk.KEY_Up:
                self.go_up()
                return True
            if keyval == Gdk.KEY_Left:
                self.go_back()
                return True
            if keyval == Gdk.KEY_Right:
                self.go_forward()
                return True
            if keyval == Gdk.KEY_Home:
                self.navigate(PLACES_LOCATION)
                return True
        handled = self.canvas.on_key(keyval, state)
        if not handled and keyval == Gdk.KEY_Escape and (self._deep or self.search_bar.is_open()):
            self.close_search()
            return True
        return handled
