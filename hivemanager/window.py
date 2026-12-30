# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The main window: a compact toolbar (navigation, tabs, search, view / main menus), tabs that each hold one or two Panes (split
# view), the inspector sidebar, and the footer (hints, selection summary, operation progress). The Pane does the browsing; this
# class owns what is shared between panes: the operations queue, thumbnails, tags, the clipboard and the look settings.

import os
import time

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Gdk', '4.0')
gi.require_version('Pango', '1.0')
from gi.repository import Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

from . import fs, useractions  # noqa: E402
from .dialogs import HelpWindow, conflict  # noqa: E402
from .filetypes import KIND_LABELS  # noqa: E402
from . import menuconfig, perflog, resources, runtime  # noqa: E402
from .log import log_warn  # noqa: E402
from .perflog import perf  # noqa: E402
from .foldertools import format_size  # noqa: E402
from .menu import ActionMenuButton  # noqa: E402
from . import accessibility, fallbackicons  # noqa: E402
from .ops import OpsManager  # noqa: E402
from .pane import Pane  # noqa: E402
from .placesbar import PlacesBar  # noqa: E402
from . import admin as admin_tools  # noqa: E402
from .places import PLACES_LOCATION, RECENT_LOCATION, TRASH_LOCATION  # noqa: E402
from . import animations as anim
from .widgets import ClickBox, install_window_controls  # noqa: E402
from .presets import apply_preset  # noqa: E402
from .sidebar import Inspector  # noqa: E402
from .tags import TagStore  # noqa: E402
from .thumbs import ThumbLoader  # noqa: E402
from . import responsive
from .plugins import extensions  # noqa: E402

FLASH_MS = 3200


def default_hint():
    return 'Double-click to open  ·  ' + 'Backspace: up' + '  ·  ' + 'Ctrl+L: path' + '  ·  ' + 'Type to search' + '  ·  F1: ' + 'help'


class Tab:
    """One tab: a horizontal Paned with one or two panes."""

    def __init__(self, window, location):
        self.window = window
        self.paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        self.paned.set_wide_handle(False)
        self.paned.set_resize_start_child(True)
        self.paned.set_resize_end_child(True)
        self.paned.set_shrink_start_child(False)
        self.paned.set_shrink_end_child(False)
        first = Pane(window, location)
        self.panes = [first]
        self.paned.set_start_child(first)
        self.active_index = 0
        self.widget = None      # the tab-strip button, set by the window
        self.label = None

    @property
    def active(self):
        return self.panes[self.active_index]

    def split(self, location=None):
        if len(self.panes) == 2:
            return
        second = Pane(self.window, location or self.active.current_dir() or fs.home_dir())
        self.panes.append(second)
        self.paned.set_end_child(second)
        GLib.idle_add(lambda: (self.paned.set_position(max(200, self.paned.get_width() // 2)), GLib.SOURCE_REMOVE)[1])

    def unsplit(self):
        if len(self.panes) < 2:
            return
        gone = self.panes.pop()
        self.paned.set_end_child(None)
        gone.close()
        self.active_index = 0

    def close(self):
        for pane in self.panes:
            pane.close()


MIN_SIDEBAR = 150          # narrowest inspector the user can drag to (below COLLAPSE_BELOW it collapses instead)
COLLAPSE_BELOW = 110
MENU_ONLY = {'show_in_folder_service', 'tree_gitignore', 'thumb_external', 'thumb_exif', 'thumb_workers', 'thumb_low_priority', 'resource_profile', 'thumb_decoder', 'folder_stats', 'menu_style', 'menu_hidden', 'main_menu_hidden', 'menu_icons', 'menu_accels', 'menu_title', 'open_with_count', 'confirm_trash',
             'new_folder_name', 'new_file_name', 'rename_select', 'startup_folder'}
FIXED_SIDEBAR = 350        # the inspector's width while 'Fixed inspector width' is on (the default)


class HiveWindow(Gtk.ApplicationWindow):
    def __init__(self, app, start_location, settings, chooser=None):
        super().__init__(application=app)
        self.app = app
        self.chooser = chooser            # a chooser.ChooserSession when another application asked for a file (portal.py)
        self.settings = settings
        self.options = settings.options
        runtime.options = self.options       # formatters and menu builders read the live options from here
        self._collapsing = False
        self._save_timer = 0
        self._placing = False            # True while we move the divider ourselves (ignore the resulting notify)
        self._sidebar_anim = False       # True while the inspector slides: the "dragged shut -> collapse" rule must stay quiet
        self.tag_store = TagStore()
        self.clip = None
        self.tabs = []
        self._current = None
        self._flash_timer = 0
        self._flash_text = ''
        self._activities = {}                          # key -> text: what is going on right now (status bar), e.g. cloud connecting
        self._flash_error = False
        self._meter_text = ''
        self._inspect_timer = 0
        self._look_pending = False
        self._closed_tabs = []

        self.set_title('Hive Manager')
        width, height = settings.window or (1180, 740)
        self.set_default_size(width, height)
        self.set_size_request(*responsive.WINDOW_MIN)
        self._layout_key = None              # (width, panes) the sides were last arranged for
        self._inspector_limit = None         # inspector width forced by a narrow window
        self._reflow_source = 0
        self.connect('realize', lambda w: w.get_surface().connect('layout', lambda _s, width, _h: w._queue_reflow(width)))
        self.add_css_class('hive-window')

        self.thumbs = ThumbLoader(self._thumb_ready)
        self._release_source = 0
        self.connect('notify::is-active', self._on_activity_changed)
        from . import clicks, memory
        clicks.apply(self.options)
        memory.start_trim_watch(lambda: self.options.get('memory_auto_release', True))
        perf.add_probe(self.thumbs.gauges)
        perf.add_probe(self._texture_gauges)
        self.ops = OpsManager(self._ask_conflict, self._on_ops_change, self._on_ops_finished)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        root.add_css_class('hive-root')
        self.set_child(root)

        # ---- toolbar: places toggle, navigation, (spacer), search, view switch, tools, menus
        # The toolbar IS the title bar (Gtk.HeaderBar with the window buttons): one compact row instead of the theme's tall
        # title bar plus a second toolbar underneath.
        top = Gtk.HeaderBar()
        top.add_css_class('hive-topbar')
        install_window_controls(self, top)        # compact window buttons of our own, placed by the user's button layout
        self.topbar = top
        clip = Gtk.ScrolledWindow()          # lets the window get narrower than the full toolbar, which then drops items to fit
        clip.set_policy(Gtk.PolicyType.EXTERNAL, Gtk.PolicyType.NEVER)
        clip.set_propagate_natural_height(True)
        clip.set_child(top)
        self.set_titlebar(clip)
        self.places_button = self._icon_button('sidebar-show-symbolic', 'Places sidebar (Ctrl+B)', self.toggle_places, 'hive-tool')
        top.pack_start(self.places_button)
        group = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        group.add_css_class('hive-navgroup')
        group.set_valign(Gtk.Align.CENTER)
        self.back_button = self._icon_button('go-previous-symbolic', 'Back (Alt+Left)', lambda: self.active.go_back(), 'hive-nav')
        self.forward_button = self._icon_button('go-next-symbolic', 'Forward (Alt+Right)', lambda: self.active.go_forward(), 'hive-nav')
        self.up_button = self._icon_button('go-up-symbolic', 'Go up (Backspace)', lambda: self.active.go_up(), 'hive-nav')
        self.reload_button = self._icon_button('view-refresh-symbolic', 'Reload (F5)', lambda: self.active.reload(), 'hive-nav')
        for button in (self.back_button, self.forward_button, self.up_button, self.reload_button):
            group.append(button)
        top.pack_start(group)

        self.search_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        self.search_box.add_css_class('hive-search')
        self.search_box.add_css_class('placeholder')
        self.search_box.set_valign(Gtk.Align.CENTER)
        self.search_box.append(fallbackicons.icon('system-search-symbolic', 16))
        self.search_label = Gtk.Label(label='Type to search…')
        self.search_label.set_ellipsize(Pango.EllipsizeMode.START)
        self.search_label.set_xalign(0.0)
        self.search_label.set_hexpand(True)
        self.search_box.append(self.search_label)
        self.search_box.set_cursor_from_name('text')
        click = Gtk.GestureClick.new()                      # clicking the box starts a search (it used to react to typing only)
        click.set_button(1)
        click.connect('released', lambda *_a: self.active.open_search(focus=True))
        self.search_box.add_controller(click)
        top.set_title_widget(self.search_box)

        self.view_switch = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        self.view_switch.add_css_class('hive-segment')
        self.view_switch.set_valign(Gtk.Align.CENTER)
        self.list_button = self._icon_button('view-list-symbolic', 'List view (Alt+1)', lambda: self.set_view_mode('list'), 'hive-seg')
        self.grid_button = self._icon_button('view-grid-symbolic', 'Grid view (Alt+2)', lambda: self.set_view_mode('grid'), 'hive-seg')
        self.columns_button = self._icon_button('view-columns-symbolic', 'Columns view (Alt+3)', lambda: self.set_view_mode('columns'), 'hive-seg')
        self.hive_button = self._icon_button('view-honeycomb-symbolic', 'Honeycomb view (Alt+4)', lambda: self.set_view_mode('hive'), 'hive-seg')
        for button in (self.list_button, self.grid_button, self.columns_button, self.hive_button):
            self.view_switch.append(button)

        self.split_button = self._icon_button('view-dual-symbolic', 'Split view (F3)', self.toggle_split, 'hive-tool')
        self.info_button = self._icon_button('dialog-information-symbolic', 'Inspector (F9)', self.toggle_sidebar, 'hive-tool')
        self.view_menu = ActionMenuButton('View', self._view_actions, 'Sort, filter and hidden files')
        self.main_menu = ActionMenuButton('', self._main_actions, 'Menu', icon='open-menu-symbolic')
        for widget in (self.main_menu.button, self.info_button, self.view_menu.button, self.split_button):   # pack_end: right to left
            widget.set_valign(Gtk.Align.CENTER)
            top.pack_end(widget)
        top.pack_end(self.view_switch)

        # ---- tab bar (only while there is more than one tab)
        self.tabbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        self.tabbar.add_css_class('hive-tabbar')
        self.tab_strip = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        self.tab_strip.add_css_class('hive-tabs')
        self.tab_strip.set_hexpand(True)
        tabs_scroll = Gtk.ScrolledWindow()                   # many tabs scroll; they do not widen the window
        tabs_scroll.set_policy(Gtk.PolicyType.EXTERNAL, Gtk.PolicyType.NEVER)
        tabs_scroll.set_propagate_natural_height(True)
        tabs_scroll.set_hexpand(True)
        tabs_scroll.set_child(self.tab_strip)
        self.tabbar.append(tabs_scroll)
        self.tabbar.set_visible(False)
        root.append(self.tabbar)

        # ---- body: places | tabs | inspector
        self.stack = Gtk.Stack()
        self.stack.set_hexpand(True)
        self.stack.set_vexpand(True)
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE if anim.enabled(self.options, 'anim_tabs') else Gtk.StackTransitionType.NONE)
        self.stack.set_transition_duration(anim.duration(self.options, 140))
        self.inspector = Inspector(self)
        self.body = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        self.body.set_start_child(self.stack)
        self.body.set_end_child(self.inspector)
        self.body.set_resize_start_child(True)
        self.body.set_resize_end_child(False)
        self.body.set_shrink_start_child(False)
        self.body.set_shrink_end_child(True)
        self.body.set_hexpand(True)
        self.body.set_vexpand(True)
        self.places = PlacesBar(self)
        # The places sidebar lives in a Revealer so it can slide open / shut (a plain set_visible would pop).
        self.places_reveal = Gtk.Revealer()
        self.places_reveal.set_transition_type(Gtk.RevealerTransitionType.SLIDE_RIGHT)
        self.places_reveal.set_child(self.places)
        self.places_reveal.set_reveal_child(bool(self.options.get('places_open', True)))
        self.places_reveal.set_transition_duration(anim.duration(self.options, 220) if anim.enabled(self.options, 'anim_sidebar') else 0)
        shell = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        shell.set_vexpand(True)
        shell.append(self.places_reveal)
        shell.append(self.body)
        root.append(shell)
        self.inspector.set_visible(bool(self.options['sidebar_open']))
        self.body.connect('notify::position', lambda *_a: self._on_body_position())
        self.connect('map', lambda _w: GLib.idle_add(self._place_sidebar))
        self._first_map = self.connect('map', self._on_first_map)

        # ---- footer
        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self.footer = footer
        footer.add_css_class('hive-statusbar')
        self.hint = Gtk.Label(label=default_hint())
        self.hint.add_css_class('hive-hint')
        self.hint.set_xalign(0.0)
        self.hint.set_hexpand(True)
        self.hint.set_ellipsize(Pango.EllipsizeMode.END)
        footer.append(self.hint)
        self.ops_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.ops_box.add_css_class('hive-ops')
        self.ops_label = Gtk.Label(label='')
        self.ops_progress = Gtk.ProgressBar()
        self.ops_progress.set_valign(Gtk.Align.CENTER)
        self.ops_cancel = Gtk.Button(label='Cancel')
        self.ops_cancel.set_has_frame(False)
        self.ops_cancel.set_focusable(False)
        self.ops_cancel.connect('clicked', lambda _b: [op.cancel() for op in self.ops.active])
        for widget in (self.ops_label, self.ops_progress, self.ops_cancel):
            self.ops_box.append(widget)
        self.ops_box.set_visible(False)
        footer.append(self.ops_box)
        self.chooser_bar = None
        if self.chooser is not None:
            from .chooser import ChooserBar
            self.chooser_bar = ChooserBar(self.chooser)
            root.append(self.chooser_bar)
        self.fbar = self._build_fkey_bar()
        root.append(self.fbar)
        root.append(footer)
        footer.set_visible(bool(self.options.get('show_statusbar', True)))
        self._apply_toolbar()

        keys = Gtk.EventControllerKey.new()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect('key-pressed', self._on_key_pressed)
        self.add_controller(keys)
        buttons = Gtk.GestureClick.new()
        buttons.set_button(0)
        buttons.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        buttons.connect('pressed', self._on_mouse_button)
        self.add_controller(buttons)
        self.connect('close-request', self._on_close)
        if self.chooser is not None:
            self.chooser.bind(self)
            GLib.idle_add(lambda: (self.inspector.set_visible(False), GLib.SOURCE_REMOVE)[1])

        self._volume_monitor = Gio.VolumeMonitor.get()
        for signal in ('mount-added', 'mount-removed', 'volume-added', 'volume-removed'):
            self._volume_monitor.connect(signal, lambda *_a: (self.refresh_places(), self.places.refresh()))
        self.refresh_look(initial=True)
        self.add_tab(start_location or fs.home_dir())
        self._sync_view_buttons()
        if admin_tools.is_root():
            self.add_css_class('admin')
            self.flash('Administrator window: changes here can affect the whole system')

    def set_entry_filter(self, function):
        """File-chooser mode: show only files that pass `function` (folders always stay)."""
        for pane in self.all_panes():
            pane.entry_filter = function
            pane.apply_entries(True)

    # ------------------------------------------------------------------ F-key bar (option fkey_bar; off by default)
    FKEYS = (('F2', 'Rename', lambda w: w.active.rename_selection()), ('F3', 'Split', lambda w: w.toggle_split()),
             ('F4', 'Terminal', lambda w: w.active.open_terminal()), ('F5', 'Refresh', lambda w: w.active.reload()),
             ('F7', 'Copy to other pane', lambda w: w.active.transfer_to_other(w.active.selection, False)),
             ('F8', 'Move to other pane', lambda w: w.active.transfer_to_other(w.active.selection, True)),
             ('Del', 'Trash', lambda w: w.active.trash_selection()), ('F9', 'Inspector', lambda w: w.toggle_sidebar()))

    def _build_fkey_bar(self):
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        bar.add_css_class('hive-fbar')
        for key, label, action in self.FKEYS:
            item = ClickBox()
            item.add_css_class('hive-fkey')
            number = Gtk.Label(label=key)
            number.add_css_class('hive-fkey-num')
            text = Gtk.Label(label=label)
            item.append(number)
            item.append(text)
            item.set_hexpand(True)
            item.on_click = lambda _b, a=action: a(self)
            accessibility.describe(item, f'{label} ({key})')
            bar.append(item)
        bar.set_visible(bool(self.options.get('fkey_bar', False)))
        return bar

    # ------------------------------------------------------------------ small builders
    def _icon_button(self, icon_name, tooltip, callback, css):
        button = fallbackicons.icon_button(icon_name)
        button.set_has_frame(False)
        button.add_css_class(css)
        button.set_tooltip_text(tooltip)
        accessibility.describe(button, tooltip)
        button.set_focusable(False)
        button.set_focus_on_click(False)
        button.connect('clicked', lambda _b: callback())
        return button

    def sidebar_target_width(self):
        width = FIXED_SIDEBAR if self.options.get('sidebar_fixed', True) else int(self.options['sidebar_width'])
        return min(width, self._inspector_limit or width)

    # ------------------------------------------------------------------ narrow windows
    def _queue_reflow(self, width=None):
        width = width or self.get_width()
        if width > 0:
            self._reflow_width = width
            if not self._reflow_source:
                self._reflow_source = GLib.idle_add(self._reflow)

    def _fit_toolbar(self, width):
        """Hide the least needed toolbar items until the bar fits (each has a shortcut or a menu entry)."""
        self._apply_toolbar()
        extra = (self.reload_button, self.forward_button, self.up_button)
        for widget in extra + (self.search_box,):
            widget.set_visible(True)
        top = self.topbar
        for widget in (self.reload_button, self.view_menu.button, self.info_button, self.forward_button, self.up_button,
                       self.split_button, self.view_switch, self.search_box):
            need = top.measure(Gtk.Orientation.HORIZONTAL, -1)
            if not need or need[0] <= width:
                break
            widget.set_visible(False)

    def _reflow(self):
        """Arrange for the current width. Nothing here is saved: a wider window gets everything back."""
        self._reflow_source = 0
        width = self._reflow_width
        self._fit_toolbar(width)
        panes = len(self._current.panes) if self._current else 1
        if (width, panes) == self._layout_key:
            return GLib.SOURCE_REMOVE                        # keep what the user opened or closed by hand
        self._layout_key = (width, panes)
        wanted = FIXED_SIDEBAR if self.options.get('sidebar_fixed', True) else int(self.options['sidebar_width'])
        natural = self.places.measure(Gtk.Orientation.HORIZONTAL, -1)
        places_width = natural[1] if natural else 210
        places, inspector = responsive.plan_sides(width, panes, places_width, wanted)
        self.set_places_visible(places and self.options.get('places_open', True))
        if not self.options.get('places_open', True):
            inspector = responsive.plan_sides(width, panes, 0, wanted)[1]
        self._inspector_limit = inspector if 0 < inspector < wanted else None
        if self.chooser is None and self.options.get('sidebar_open', True):
            show = inspector > 0
            if show != self.inspector.get_visible():
                self.inspector.set_visible(show)
                if show:
                    self.inspector.set_opacity(1.0)
                    self.inspector.update(self.active, now=True)
            if show:
                GLib.idle_add(self._place_sidebar)
        return GLib.SOURCE_REMOVE

    def _place_sidebar(self):
        width = self.body.get_width() or (self.get_width() - (self.places.get_width() if self.places_visible() else 0))
        if width > 0:
            self._placing = True
            try:
                self.body.set_position(max(260, width - self.sidebar_target_width()))
            finally:
                self._placing = False
        return GLib.SOURCE_REMOVE

    # ------------------------------------------------------------------ panes / tabs
    @property
    def active_tab(self):
        return self._current

    @property
    def active(self):
        return self._current.active

    @property
    def canvas(self):
        return self.active.canvas

    @property
    def location(self):
        return self.active.location

    @property
    def kind(self):
        return self.active.kind

    def navigate(self, location, select_paths=None, push=True):
        self.active.navigate(location, select_paths, push)

    def all_panes(self):
        return [pane for tab in self.tabs for pane in tab.panes]

    def other_pane(self, pane):
        for tab in self.tabs:
            if pane in tab.panes and len(tab.panes) == 2:
                return tab.panes[1 - tab.panes.index(pane)]
        return None

    def add_tab(self, location, select=True):
        tab = Tab(self, location)
        self.tabs.append(tab)
        self.stack.add_child(tab.paned)
        self._build_tab_button(tab)
        if select:
            self.select_tab(tab)
        self._sync_tab_strip()
        return tab

    def open_tab(self, path):
        self.add_tab(path)

    def _build_tab_button(self, tab):
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        box.add_css_class('hive-tab')
        tab.label = Gtk.Label(label=tab.active.title if tab.active.location else '…')
        tab.label.set_ellipsize(Pango.EllipsizeMode.END)
        tab.label.set_max_width_chars(18)
        box.append(tab.label)
        close = Gtk.Button(label='\u2715')
        close.set_has_frame(False)
        close.add_css_class('hive-tab-close')
        close.set_focusable(False)
        close.connect('clicked', lambda _b, t=tab: self.close_tab(t, True))
        box.append(close)
        select = Gtk.GestureClick.new()
        select.set_button(0)
        select.connect('pressed', lambda g, n, x, y, t=tab: self.close_tab(t, True) if g.get_current_button() == 2 else self.select_tab(t))
        box.add_controller(select)
        tab.widget = box
        self.tab_strip.append(box)
        if anim.enabled(self.options, 'anim_feedback') and len(self.tabs) > 1:     # a new tab grows in
            box.add_css_class('hive-tab-in')
            GLib.timeout_add(anim.duration(self.options, 230) + 250, lambda b=box: (b.remove_css_class('hive-tab-in'), GLib.SOURCE_REMOVE)[1])

    def _sync_tab_strip(self):
        show = len(self.tabs) > 1 or self.options.get('tab_bar', 'auto') == 'always'
        self.tabbar.set_visible(show)
        for tab in self.tabs:
            tab.widget.set_visible(show)
            if tab is self._current:
                tab.widget.add_css_class('active')
            else:
                tab.widget.remove_css_class('active')

    def select_tab(self, tab):
        if tab not in self.tabs:
            return
        self._current = tab
        self.stack.set_visible_child(tab.paned)
        self._sync_tab_strip()
        self._sync_panes()
        self._pane_view_changed()
        self._queue_reflow()

    def close_tab(self, tab, animate=False):
        if tab not in self.tabs:
            return
        if len(self.tabs) == 1:
            self.close()
            return
        if animate and anim.enabled(self.options, 'anim_feedback') and not getattr(tab, '_closing', False) and tab.widget is not None:
            tab._closing = True                                      # the tab fades out first, then really closes
            total = anim.duration(self.options, 150)
            anim.run(tab.widget, total, lambda p: tab.widget.set_opacity(1.0 - p), lambda: self.close_tab(tab))
            GLib.timeout_add(total + 400, lambda: (self.close_tab(tab) if tab in self.tabs else None, GLib.SOURCE_REMOVE)[1])
            return
        if tab.active.location:
            self._closed_tabs = (self._closed_tabs + [tab.active.location])[-10:]
        index = self.tabs.index(tab)
        self.tabs.remove(tab)
        self.tab_strip.remove(tab.widget)
        self.stack.remove(tab.paned)
        tab.close()
        if self._current is tab:
            self.select_tab(self.tabs[max(0, index - 1)])
        else:
            self._sync_tab_strip()

    def cycle_tab(self, step):
        if len(self.tabs) > 1:
            self.select_tab(self.tabs[(self.tabs.index(self._current) + step) % len(self.tabs)])

    def toggle_split(self):
        tab = self._current
        if len(tab.panes) == 2:
            tab.unsplit()
        else:
            tab.split()
        self._sync_panes()
        self._queue_reflow()
        self.flash('Split view on: F6 switches pane, F7 copies and F8 moves to the other pane' if len(tab.panes) == 2 else 'Split view off')

    def switch_pane(self):
        tab = self._current
        if len(tab.panes) == 2:
            tab.active_index = 1 - tab.active_index
            self._sync_panes()
            self._pane_view_changed()

    def _sync_panes(self):
        for tab in self.tabs:
            for index, pane in enumerate(tab.panes):
                pane.set_active(tab is self._current and index == tab.active_index, len(tab.panes) > 1)
        if len(self._current.panes) == 1:
            self.split_button.remove_css_class('on')
        else:
            self.split_button.add_css_class('on')

    def _on_body_position(self):
        """Dragging the inspector's edge nearly shut collapses it (drag it back from the right edge, or press F9)."""
        if not self.inspector.get_visible() or self._collapsing or self._sidebar_anim or self._placing:
            return
        width, position = self.body.get_width(), self.body.get_position()
        if self.options.get('sidebar_fixed', True):             # fixed width: the divider springs back (resize, drag, anything)
            if width > 400 and abs((width - position) - self.sidebar_target_width()) > 1 and not getattr(self, '_replace_pending', False):
                self._replace_pending = True
                GLib.idle_add(self._replace_sidebar)
            return
        if width > 400 and position > 0 and width - position < COLLAPSE_BELOW:
            self._collapsing = True
            GLib.idle_add(self._collapse_inspector)

    def _replace_sidebar(self):
        self._replace_pending = False
        if self.inspector.get_visible() and not self._sidebar_anim:
            self._place_sidebar()
        return GLib.SOURCE_REMOVE

    def _collapse_inspector(self):
        self._collapsing = False
        if self.inspector.get_visible():
            self.toggle_sidebar()
        return GLib.SOURCE_REMOVE

    def _end_sidebar_anim(self, hide=False):
        self._sidebar_anim = False
        if hide:
            self.inspector.set_visible(False)
            self.inspector.set_opacity(1.0)

    def toggle_sidebar(self):
        visible = not self.inspector.get_visible()
        self.options['sidebar_open'] = visible
        width = self.body.get_width()
        animate = width > 300 and anim.enabled(self.options, 'anim_sidebar')
        anim.cancel(self.body)                                       # a half-finished slide must not fight this one
        self._sidebar_anim = animate                                 # set BEFORE anything can emit notify::position
        if visible:
            self.inspector.set_visible(True)
            self.inspector.update(self.active, now=True)
            if animate:                                              # slide the divider in from the right edge
                target = max(260, width - self.sidebar_target_width())
                anim.tween_value(self.body, self.options, 'anim_sidebar', width, target,
                                 lambda v: self.body.set_position(int(v)), done=self._end_sidebar_anim)
                anim.fade_in(self.inspector, self.options, 'anim_sidebar', 260, 0.0)
                GLib.timeout_add(anim.duration(self.options, 220) + 400, self._sidebar_watchdog)
            else:
                self._place_sidebar()
        elif animate:
            anim.tween_value(self.body, self.options, 'anim_sidebar', self.body.get_position(), width,
                             lambda v: self.body.set_position(int(v)), done=lambda: self._end_sidebar_anim(hide=True))
            GLib.timeout_add(anim.duration(self.options, 220) + 400, self._sidebar_watchdog)
        else:
            self.inspector.set_visible(False)
        self.save_config()

    def _sidebar_watchdog(self):
        """Safety net: if a frame clock hiccup swallowed the end of the slide, put the inspector in its final state."""
        if self._sidebar_anim:
            self._sidebar_anim = False
            if not self.options.get('sidebar_open', True):
                self.inspector.set_visible(False)
            else:
                self.inspector.set_opacity(1.0)
                self._place_sidebar()
        return GLib.SOURCE_REMOVE

    def open_admin(self, path):
        """Start an administrator window (pkexec) at `path`."""
        if not admin_tools.available():
            self.flash_error('Administrator windows need pkexec (polkit) and are not available here')
            return
        self.flash('Starting an administrator window… enter your password when asked')

        def done(ok, message):
            if not ok:
                self.flash_error(message if message else 'Could not start an administrator window')
        admin_tools.launch(path or '/', done)

    def zoom(self, direction):
        """Ctrl + / Ctrl - / Ctrl 0: bigger or smaller rows (list) or tiles (honeycomb)."""
        if self.active.view_mode == 'grid':
            view = self.active.canvas
            view.zoom_by(direction) if direction else view.set_zoom('medium')
            return
        if self.active.view_mode in ('list', 'columns'):
            from .themes import DEFAULT_OPTIONS, DENSITIES
            order = DENSITIES
            home = order.index(DEFAULT_OPTIONS['ui_density'])
            index = order.index(self.options['ui_density']) if self.options['ui_density'] in order else home
            index = home if direction == 0 else max(0, min(len(order) - 1, index + direction))
            self.options['ui_density'] = order[index]
        else:
            size = 1.0 if direction == 0 else self.options['tile_size'] + 0.1 * direction
            self.options['tile_size'] = round(max(0.6, min(1.5, size)), 2)
        self.apply_look()

    def edit_bookmarks(self):
        from .dialogs import BookmarksDialog

        def changed():
            self.refresh_places()
            self.places.refresh()
        BookmarksDialog(self, changed).present()

    def open_window(self, path):
        opener = getattr(self.app, 'open_window', None)
        if opener is not None:
            opener(path)

    def places_visible(self):
        return self.places_reveal.get_reveal_child()

    def set_places_visible(self, visible):
        self.places_reveal.set_transition_duration(anim.duration(self.options, 220) if anim.enabled(self.options, 'anim_sidebar') else 0)
        self.places_reveal.set_reveal_child(bool(visible))

    def toggle_places(self):
        visible = not self.places_visible()
        self.set_places_visible(visible)
        self.options['places_open'] = visible
        if visible:
            self.places.refresh()
            self.places.set_location(self.active.location)
        self.save_config()

    def set_view_mode(self, mode, remember=True):
        """Choose the view. By default (`remember_folder_view` off) the choice is THE view of every folder and every pane. With the memory
        on, inside a real folder it is remembered for THAT folder only (and changes only the active pane)."""
        pane = self.active
        if remember and pane.kind == 'dir' and pane.location and self.options.get('remember_folder_view', False):
            self.settings.folder_prefs.set_view(pane.location, mode)
            pane.set_view_mode(mode, track=False)
        else:
            for each in self.all_panes():
                each.set_view_mode(mode)
            self.options['view_mode'] = self.active.view_mode
        self._sync_view_buttons()
        self._update_hint()
        self.save_config()

    def _sync_view_buttons(self):
        mode = self._current.active.view_mode if self._current is not None else self.options.get('view_mode', 'list')
        for button, name in ((self.list_button, 'list'), (self.grid_button, 'grid'), (self.columns_button, 'columns'), (self.hive_button, 'hive')):
            if mode == name:
                button.add_css_class('on')
            else:
                button.remove_css_class('on')

    def sort_by(self, key):
        """A column header was clicked: sort by it, or flip the direction when it already is the sort key."""
        current, descending = self.active.sort_spec()
        if current == key:
            self.set_sort(desc=not descending)
        else:
            self.set_sort(key=key, desc=False)

    def set_sort(self, key=None, desc=None):
        """Change the order of the active folder (remembered per folder) or, in virtual places / when per-folder memory is
        off, the global default."""
        pane = self.active
        cur_key, cur_desc = pane.sort_spec()
        key = cur_key if key is None else key
        desc = cur_desc if desc is None else desc
        if pane.kind == 'dir' and pane.location and self.options.get('remember_folder_sort', True):
            self.settings.folder_prefs.set_sort(pane.location, key, desc)
        else:
            self.options['sort_key'], self.options['sort_desc'] = key, desc
        for each in self.all_panes():
            each.apply_entries(True)
        self.save_config()

    def columns_changed(self):
        """A list column was resized: the widths are shared options, so every list view re-applies them."""
        for pane in self.all_panes():
            for view in pane._views.values():
                if hasattr(view, 'apply_col_widths'):
                    view.apply_col_widths()
        self.save_config()

    def forget_folder_sort(self):
        pane = self.active
        if pane.location and self.settings.folder_prefs.forget(pane.location):
            pane.apply_entries(True)
            self.save_config()
            self.flash('This folder now uses the default view and sort order')

    # ------------------------------------------------------------------ pane host interface
    def pane_activated(self, pane):
        for tab in self.tabs:
            if pane in tab.panes:
                changed = tab.active_index != tab.panes.index(pane) or tab is not self._current
                tab.active_index = tab.panes.index(pane)
                if tab is not self._current:
                    self.select_tab(tab)
                elif changed:
                    self._sync_panes()
                    self._pane_view_changed()
                return

    def pane_changed(self, pane, what):
        for tab in self.tabs:
            if pane in tab.panes and tab.label is not None and tab.active is pane:
                tab.label.set_text(pane.title)
                if tab.widget is not None:
                    tab.widget.set_tooltip_text(pane.location if pane.location and '://' not in pane.location else pane.title)
        if self._current is None or pane is not self.active:
            return
        if self.chooser_bar is not None and what in ('selection', 'location', 'entries'):
            self.chooser_bar.refresh()
        if what == 'location' and self.chooser is not None:
            self.places.set_location(pane.location)
            self._update_nav()
            return
        if what == 'location':
            self.set_title(f'{pane.title} — Hive Manager' + (' (Administrator' + ')' if admin_tools.is_root() else ''))
            self.places.set_location(pane.location)
            self._update_nav()
        if what == 'view':
            self._sync_view_buttons()
        if what == 'query':
            self._update_search()
        if what in ('hover', 'selection', 'entries', 'location'):
            self._update_hint()
        if what in ('selection', 'entries', 'location'):
            self._schedule_inspector()

    def _pane_view_changed(self):
        pane = self.active
        if self.chooser is None:                  # a chooser window keeps the title the other application asked for
            self.set_title(f'{pane.title} — Hive Manager' if pane.location else 'Hive Manager')
        self.places.set_location(pane.location)
        self._sync_view_buttons()
        self._update_nav()
        self._update_search()
        self._update_hint()
        self._schedule_inspector()

    def _update_nav(self):
        pane = self.active
        self.back_button.set_sensitive(pane.history.can_back())
        self.forward_button.set_sensitive(pane.history.can_forward())
        self.up_button.set_sensitive(pane.kind != 'places')

    def _update_search(self):
        pane = self.active
        text = pane.query
        prefix = '> ' if self.options.get('search_prompt') == 'chevron' else ''
        placeholder = 'Search subfolders…' if pane.deep else 'Type to search…'
        self.search_label.set_text(prefix + (text if text else placeholder))
        if text:
            self.search_box.add_css_class('active')
            self.search_box.remove_css_class('placeholder')
        else:
            self.search_box.remove_css_class('active')
            self.search_box.add_css_class('placeholder')
        if pane.deep:
            self.search_box.add_css_class('deep')
        else:
            self.search_box.remove_css_class('deep')

    def _schedule_inspector(self):
        if not self.inspector.get_visible():
            return
        self.inspector.update(self.active)

    def refresh_places(self):
        for pane in self.all_panes():
            pane.refresh_if(PLACES_LOCATION)

    def set_clip(self, action, paths):
        self.clip = (action, paths) if action else None

    def copy_text(self, text, what=''):
        board = self.get_clipboard()
        try:
            board.set_text(text)
        except AttributeError:
            board.set_content(Gdk.ContentProvider.new_for_value(text))
        self.flash('Copied' + (f' {what}' if what else ''))

    def tags_changed(self, paths):
        for pane in self.all_panes():
            pane.reload_tags(paths)

    def release_memory(self, light=False):
        """Preferences > Performance > Release memory now (also runs by itself after the window was in the background for a while).
        Drops, in this order: the thumbnail cache, the sprite caches, every honeycomb tile's pictures (visible ones too: they are
        rebuilt from the disk cache), every list/grid/columns view's texture cache; then collects garbage and hands freed heap pages
        back to the system. -> a sentence for the user with the numbers before and after."""
        from . import memory
        cache_before = self.thumbs.usage()[0]

        def drop():
            self.thumbs.clear()
            for pane in self.all_panes():
                renderer = getattr(pane.canvas, '_renderer', None)
                sprites = getattr(renderer, 'sprites', None)
                if sprites is not None:
                    sprites.clear()
                for view in pane._views.values():
                    for method in ('release_all_pixels', 'release_textures'):
                        action = getattr(view, method, None)
                        if action is not None:
                            try:
                                action()
                            except Exception as exc:
                                log_warn(f'release memory ({method}): {exc!r}')
                    view.queue_draw()
        # light (the automatic release after the window was in the background): keep every picture of the folder that is open, so coming
        # back shows it as it was instead of redrawing all thumbnails; only garbage and free heap pages go back to the system.
        before, after = memory.release((lambda: None) if light else drop)
        cache_after = self.thumbs.usage()[0]
        text = 'Thumbnail cache: %(a).1f MB before, %(b).1f MB after.' % {'a': cache_before, 'b': cache_after}
        if before and after:
            text = 'Memory in use: %(before)d MB before, %(after)d MB after.' % {'before': before, 'after': after} + ' ' + text
        return text

    def memory_report(self):
        """One line: the process size, the thumbnail cache against its limit, the resource profile (Preferences > Performance)."""
        from . import memory
        held, count, limit = self.thumbs.usage()
        rss = memory.rss_mb()
        plan = resources.plan(self.options)
        head = 'Memory in use: %d MB. ' % rss if rss else ''
        last = getattr(self, '_auto_release', None)
        if last:
            minutes = max(0, int((time.time() - last[0]) // 60))
            head += 'Last automatic release %(m)d min ago: %(a)d → %(b)d MB. ' % {'m': minutes, 'a': last[1], 'b': last[2]}
        elif self.options.get('memory_auto_release', True):
            head += 'No automatic release yet (it runs 20 s after the window goes to the background). '
        return head + 'Thumbnail cache: %(held).1f of %(limit).1f MB (%(n)d pictures), profile %(profile)s.' % {
            'held': held, 'limit': limit, 'n': count, 'profile': plan['profile']}

    def memory_full_report(self):
        """The text of Preferences > Performance > Memory report (also written to ~/.local/state/hive-manager/memory-report.txt)."""
        from . import memory
        lines = []
        held, count, limit = self.thumbs.usage()
        lines.append(f'thumbnail cache: {held:.1f} of {limit:.1f} MB, {count} pictures')
        gauges = self._texture_gauges()
        lines.append(f"honeycomb cells: {gauges['cells']}, thumbnail textures: {gauges['thumb_tex']}, caption textures: {gauges['label_tex']}")
        try:
            from . import sprites
            lines.append(f'sprite cache: {sprites.size_mb():.1f} MB' if hasattr(sprites, 'size_mb') else 'sprite cache: n/a')
        except Exception:
            pass
        try:
            from .cloud import filecache, metacache
            size, files = filecache.cache.usage()
            lines.append(f'cloud file cache on disk: {size / 1048576:.1f} MB in {files} files (disk, not memory)')
            size, folders = metacache.cache.usage()
            lines.append(f'cloud listing cache on disk: {size / 1048576:.1f} MB for {folders} folders (disk, not memory)')
        except Exception:
            pass
        lines.append(f'windows: {len(getattr(self.get_application(), "windows", []))}, tabs/panes: {len(list(self.all_panes()))}, '
                     f'resource profile: {resources.plan(self.options)["profile"]}')
        import threading
        lines.append(f'threads: {threading.active_count()}')
        try:
            total, kinds = memory.widget_census(self)
            lines.append(f'widgets alive in this window: {total:,}; most numerous: ' + ', '.join(f'{name} {n:,}' for n, name in kinds))
            lines.append('GObject wrappers alive in Python: ' + ', '.join(f'{name} {n:,}' for n, name in memory.wrapper_census()))
        except Exception as exc:
            lines.append(f'widget census: not available ({exc!r})')
        lines.append(f"diagnostics: memory_trace={bool(self.options.get('memory_trace'))}, perf_log={bool(self.options.get('perf_log'))}")
        text = memory.build_report(lines)
        try:
            folder = os.path.join(os.environ.get('XDG_STATE_HOME') or os.path.join(os.path.expanduser('~'), '.local', 'state'), 'hive-manager')
            os.makedirs(folder, exist_ok=True)
            with open(os.path.join(folder, 'memory-report.txt'), 'w', encoding='utf-8') as handle:
                handle.write(text + '\n')
        except OSError:
            pass
        return text

    def _on_activity_changed(self, *_args):
        """Background for a while -> give caches back (option memory_auto_release); coming back cancels it."""
        if getattr(self, '_release_source', 0):
            GLib.source_remove(self._release_source)
            self._release_source = 0
        if self.is_active() or not self.options.get('memory_auto_release', True):
            return

        def run():
            self._release_source = 0
            if not self.is_active():
                from . import memory
                before = memory.rss_mb()
                self.release_memory(light=True)
                self._auto_release = (time.time(), before, memory.rss_mb())      # shown in Preferences > Performance
            return GLib.SOURCE_REMOVE
        self._release_source = GLib.timeout_add_seconds(20, run)

    def _texture_gauges(self):
        """Memory suspects for the performance log: honeycomb cells that hold a GPU texture or a caption texture."""
        thumb = label = cells = 0
        for pane in self.all_panes():
            for cell in getattr(pane.canvas, '_cells', ()):
                cells += 1
                thumb += cell.thumb_tex is not None
                label += cell.label_tex is not None
        return {'cells': cells, 'thumb_tex': thumb, 'label_tex': label}

    def _thumb_ready(self, path, mtime, surface):
        for pane in self.all_panes():
            pane.canvas.thumb_ready(path, mtime, surface)
            if surface is not None:
                pane.note_thumb()

    # ------------------------------------------------------------------ look / behaviour (also the Preferences host interface)
    @property
    def preset_id(self):
        return self.settings.preset_id

    @preset_id.setter
    def preset_id(self, value):
        self.settings.preset_id = value

    @property
    def custom_presets(self):
        return self.settings.custom_presets

    def refresh_look(self, initial=False):
        """Called (for every window) after the look options changed and S.configure() ran."""
        if self.options['search_style'] == 'square':
            self.add_css_class('style-square')
        else:
            self.remove_css_class('style-square')
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE if anim.enabled(self.options, 'anim_tabs') else Gtk.StackTransitionType.NONE)
        self.places_reveal.set_transition_duration(anim.duration(self.options, 220) if anim.enabled(self.options, 'anim_sidebar') else 0)
        if initial:
            return
        for pane in self.all_panes():
            pane.canvas.reset_caches()
            pane.apply_entries(True)
        self.inspector.refresh_look()
        self.places.refresh()
        self._update_search()

    def apply_look(self):
        self.app.request_look()
        self.save_config()

    def apply_preset(self, preset_id):
        try:
            self.options.update(apply_preset(self.options, preset_id, self.settings.custom_presets))
        except KeyError:
            self.flash_error('That preset no longer exists')
            return
        self.settings.preset_id = preset_id
        self.apply_look()

    def apply_behaviour(self, key):
        if key == 'click_tolerance':
            from . import clicks
            clicks.apply(self.options)
            return
        if key == 'single_click':
            for pane in self.all_panes():
                pane.canvas.set_single_click(self.options['single_click'])
        elif key == 'renderer':
            for pane in self.all_panes():
                pane.canvas.set_renderer(self.options['renderer'])
        elif key in ('follow_system', 'theme_dark', 'theme_light') or key.startswith('anim_') or key.startswith('surface_') or key in ('menu_opacity', 'bars_opacity', 'window_border', 'folder_peek', 'click_feedback'):
            self.app.request_look()
            return
        elif key == 'view_mode':
            self.set_view_mode(self.options['view_mode'], remember=False)
            return
        elif key == 'sidebar_open':
            if bool(self.options['sidebar_open']) != self.inspector.get_visible():
                self.toggle_sidebar()
            return
        elif key in ('sidebar_width', 'sidebar_fixed'):
            self.inspector.set_visible(bool(self.options['sidebar_open']))
            self._place_sidebar()
        elif key == 'remember_folder_view':
            for pane in self.all_panes():
                if pane.kind == 'dir' and pane.location:
                    pane._apply_remembered_view(pane.location)
            self._sync_view_buttons()
            return
        elif key == 'memory_trace':
            import tracemalloc
            if self.options.get('memory_trace') and not tracemalloc.is_tracing():
                tracemalloc.start(6)
            elif not self.options.get('memory_trace') and tracemalloc.is_tracing():
                tracemalloc.stop()
        elif key == 'cloud_file_cache':
            from .cloud import fileopen, filecache
            filecache.cache.set_limit(fileopen.limit_bytes())
        elif key == 'cloud_meta_cache':
            from .cloud import listings, metacache
            metacache.cache.set_limit(listings.limit_bytes())
        elif key in ('thumbnails', 'thumb_ram', 'thumb_disk', 'cloud_thumbnails'):
            self.thumbs.clear()
            self.thumbs.enforce_budget()
            for pane in self.all_panes():
                for view in pane._views.values():
                    view.reset_caches()
                pane.apply_entries(True)
            return
        elif key in ('grid_zoom', 'miller_width', 'grid_caption', 'list_icon_size', 'grid_spacing', 'grid_name_lines', 'grid_thumbnails',
                     'miller_folder_column', 'miller_chevrons'):
            for pane in self.all_panes():
                for view in pane._views.values():
                    view.apply_col_widths()
                    if key in ('list_icon_size', 'grid_thumbnails', 'miller_chevrons', 'miller_folder_column'):
                        view.reset_caches()
            return
        elif key == 'file_icons':
            for pane in self.all_panes():
                for view in pane._views.values():
                    view.reset_caches()
            self.places.refresh()
        elif key == 'icon_fallback':
            fallbackicons.refresh_all()                    # toolbar buttons; menus and sidebar rows are built fresh
            for pane in self.all_panes():
                pane.canvas.reset_caches()
                pane.apply_entries(True)
            self.places.refresh()
        elif key == 'perf_log':
            self.app.set_perf_log(bool(self.options['perf_log']))
        elif key in MENU_ONLY:
            pass                                          # read the next time a menu opens / an item is created
        elif key == 'fkey_bar':
            self.fbar.set_visible(bool(self.options['fkey_bar']))
        elif key == 'show_statusbar':
            self.footer.set_visible(bool(self.options['show_statusbar']))
        elif key == 'tab_bar':
            self._sync_tab_strip()
        elif key == 'toolbar_hidden':
            self._apply_toolbar()
            self._layout_key = None
            self._queue_reflow()
        elif key.startswith('col_') or key in ('size_units', 'date_style'):
            for pane in self.all_panes():
                pane.canvas.reset_caches()
                pane.apply_entries(True)
        elif key == 'places_open':
            self.set_places_visible(bool(self.options['places_open']))
            if self.options['places_open']:
                self.places.refresh()
        else:
            for pane in self.all_panes():
                pane.apply_entries(True)
        self.save_config()

    def _on_first_map(self, _window):
        self.disconnect(self._first_map)
        if not getattr(self.app, '_startup_recorded', False):
            self.app._startup_recorded = True
            perf.record('startup_to_first_map', (time.perf_counter() - perflog.IMPORTED) * 1000.0)
            perflog.end_startup_profile()

    def _apply_toolbar(self):
        hidden = menuconfig.parse(self.options.get('toolbar_hidden', ''))
        for item_id, widget in (('view_switch', self.view_switch), ('split', self.split_button), ('inspector', self.info_button),
                                ('view_menu', self.view_menu.button)):
            widget.set_visible(item_id not in hidden)

    def save_config(self):
        """Ask for the settings to be written. Coalesced: sliders, toggles and navigation call this many times a second and
        every call used to snapshot the session and rewrite the JSON file on the main loop."""
        if self._save_timer:
            return
        self._save_timer = GLib.timeout_add(400, self._save_timer_fired)

    def _save_timer_fired(self):
        self._save_timer = 0
        self._save_now()
        return GLib.SOURCE_REMOVE

    def _save_now(self):
        if self._save_timer:
            GLib.source_remove(self._save_timer)
            self._save_timer = 0
        with perf.span('save_config'):
            self._save_config_inner()

    def _save_config_inner(self):
        if self.chooser is not None:
            return                        # a chooser window never rewrites the user's settings or session
        width, height = self.get_width(), self.get_height()
        if width > 0 and height > 0:
            self.settings.window = [max(400, width), max(300, height)]
            body_width = self.body.get_width() or width
            if self.inspector.get_visible() and self.body.get_position() > 0 and not self.options.get('sidebar_fixed', True) and not self._inspector_limit:
                self.options['sidebar_width'] = int(max(MIN_SIDEBAR, min(900, body_width - self.body.get_position())))
        windows = getattr(self.app, 'windows', None)
        if windows and windows[0] is self and not admin_tools.is_root():
            self.settings.session = self.session_snapshot()
        self.settings.save()

    def session_snapshot(self):
        tabs = [tab.active.location for tab in self.tabs if tab.active.location]
        index = self.tabs.index(self._current) if self._current in self.tabs else 0
        return {'tabs': tabs, 'active': min(index, max(0, len(tabs) - 1))}

    def restore_session(self, session):
        """Open the tabs of the last session (only folders that still exist) next to the first tab."""
        tabs = [t for t in session.get('tabs', []) if '://' in t or fs.quick_isdir(t)]
        if len(tabs) < 2:
            return
        first = self.tabs[0]
        first.active.navigate(tabs[0])
        for location in tabs[1:]:
            self.add_tab(location, select=False)
        self.select_tab(self.tabs[min(session.get('active', 0), len(self.tabs) - 1)])

    def reopen_closed_tab(self):
        while self._closed_tabs:
            location = self._closed_tabs.pop()
            if '://' in location or fs.quick_isdir(location):
                self.add_tab(location)
                return
        self.flash('No closed tab to reopen')

    def toggle_hidden(self):
        self.options['show_hidden'] = not self.options['show_hidden']
        for pane in self.all_panes():
            pane.apply_entries(True)
        self.save_config()
        self.flash('Showing hidden files' if self.options['show_hidden'] else 'Hiding hidden files')

    def show_preferences(self, page=None):
        existing = getattr(self, '_prefs_window', None)
        if existing is not None:
            try:
                existing.present()                 # never stack a second Preferences window on top of the first
                if page:
                    existing.show_page(page)
                return
            except Exception:
                self._prefs_window = None
        from .prefs import PreferencesWindow                 # loaded on first use: ~1,000 lines the idle app never needs
        with perf.span('prefs_open'):
            self._prefs_window = PreferencesWindow(self, self)
        self._prefs_window.connect('close-request', lambda *_a: setattr(self, '_prefs_window', None) or False)
        if page:
            self._prefs_window.show_page(page)
        self._prefs_window.present()

    def toggle_meter(self):
        on = not self.active.canvas.meter_on
        for pane in self.all_panes():
            pane.canvas.meter_on = on
        if not on:
            self._meter_text = ''
            self._update_hint()
        else:
            self.flash('Frame meter on: numbers appear in the footer while things move')

    def on_meter(self, text):
        self._meter_text = text
        self._update_hint()

    # ------------------------------------------------------------------ operations feedback
    def undo(self):
        if not self.ops.can_undo():
            self.flash('Nothing to undo')
            return
        self.ops.undo()

    def redo(self):
        if not self.ops.can_redo():
            self.flash('Nothing to redo')
            return
        self.ops.redo()

    def _ask_conflict(self, src, dst, is_dir, respond):
        conflict(self, src, dst, is_dir, respond)

    def _on_ops_change(self, op):
        active = self.ops.active
        if not active:
            self.ops_box.set_visible(False)
            return
        first = active[0]
        self.ops_box.set_visible(True)
        extra = f'  (+{len(active) - 1} ' + 'queued' + ')' if len(active) > 1 else ''
        self.ops_label.set_text(first.label + extra)
        self.ops_progress.set_fraction(first.fraction)

    def _on_ops_finished(self, op):
        if op.state == 'cancelled':
            self.flash('Cancelled')
        elif op.errors:
            more = f' (+{len(op.errors) - 1} ' + 'more' + ')' if len(op.errors) > 1 else ''
            self.flash_error(f'{op.label.split(" ")[0]} ' + 'failed' + f': {op.errors[0]}{more}')
        else:
            done = {'copy': 'Copied', 'move': 'Moved', 'trash': 'Moved to the Trash', 'delete': 'Deleted',
                    'restore': 'Restored', 'mkdir': 'Folder created', 'mkfile': 'File created', 'undo': 'Undone',
                    'redo': 'Redone', 'compress': 'Archive created', 'extract': 'Extracted', 'batchrename': 'Renamed',
                    'link': 'Link created', 'download': 'Downloaded'}.get(op.kind, 'Done')
            self.flash(done)
        for pane in self.all_panes():
            select = [p for p in op.results if pane.location and os.path.dirname(p.rstrip('/')) == pane.location.rstrip('/')]
            then = None
            if pane is self.active and op.kind in ('mkdir', 'mkfile') and op.results:
                created = op.results[0]
                then = lambda p=pane, c=created: p.begin_rename(fs.entry_from_path(c))  # noqa: E731
            if pane.kind in ('dir', 'trash') and not pane.deep:
                pane.refresh(select_paths=(select if pane is self.active else None) or None, then=then)

    # ------------------------------------------------------------------ menus
    def _view_actions(self):
        o = self.options
        pane = self.active
        mark = lambda on: '\u25cf ' if on else '\u25cb '   # noqa: E731
        actions = []                                   # the four view buttons and the kind filters live in the toolbar / filter pop-over, not here
        sort_key, sort_desc = pane.sort_spec()
        for key, label in (('name', 'Name'), ('size', 'Size'), ('date', 'Modified'), ('type', 'Type')):
            actions.append((mark(sort_key == key) + 'Sort by' + ' ' + label, lambda k=key: self.set_sort(key=k), ''))
        actions += [('', None, 'sep'),
                    (mark(sort_desc) + 'Descending', lambda: self.set_sort(desc=not sort_desc), ''),
                    (mark(o['folders_first']) + 'Folders first', lambda: self._set_option('folders_first', not o['folders_first']), ''),
                    (mark(o['show_hidden']) + 'Show hidden files', self.toggle_hidden, ''), ('', None, 'sep')]
        if pane.kind == 'dir' and pane.location in self.settings.folder_prefs:
            actions.insert(len(actions) - 1, ('Use Default View and Sort for This Folder', self.forget_folder_sort, ''))
        tags = pane.all_tags()
        if tags:
            actions.append((mark(pane.tag_filter is None) + 'Any tag', lambda: pane.set_tag_filter(None), ''))
            for tag in tags[:8]:
                actions.append((mark((pane.tag_filter or '').lower() == tag.lower()) + 'Tagged' + f' “{tag}”', lambda t=tag: pane.set_tag_filter(t), ''))
        while actions and actions[-1][2] == 'sep':
            actions.pop()
        return actions

    def _set_option(self, key, value):
        self.options[key] = value
        for pane in self.all_panes():
            pane.apply_entries(True)
        self.save_config()

    def _main_actions(self):
        return menuconfig.apply(self._main_actions_all(), self.options, 'main')[0]

    def _main_actions_all(self):
        pane = self.active
        can_here = pane.current_dir() is not None
        undo = 'Undo: ' + self.ops.undo_label() if self.ops.can_undo() else 'Undo'
        split = 'Close Split View' if len(self._current.panes) == 2 else 'Split View'
        return [('New Tab', lambda: self.add_tab(pane.current_dir() or fs.home_dir()), ''),
                ('New Window', lambda: self.open_window(pane.current_dir() or fs.home_dir()), ''), (split, self.toggle_split, ''),
                ('Hide Inspector' if self.inspector.get_visible() else 'Show Inspector', self.toggle_sidebar, ''),
                ('Hide Places Sidebar' if self.places_visible() else 'Show Places Sidebar', self.toggle_places, ''),
                *([] if self.view_switch.get_visible() else
                  [(f'{label} View', lambda m=mode: self.set_view_mode(m), '') for mode, label in
                   (('list', 'List'), ('grid', 'Grid'), ('columns', 'Columns'), ('hive', 'Honeycomb'))]),
                ('', None, 'sep'),
                ('New Folder', (lambda: pane.new_item(True)) if can_here else None, ''),
                ('New File', (lambda: pane.new_item(False)) if can_here else None, ''),
                ('Paste', pane.paste if can_here else None, ''),
                (undo, self.undo if self.ops.can_undo() else None, ''), ('Redo', self.redo if self.ops.can_redo() else None, ''),
                ('', None, 'sep'),
                ('Select All', pane.canvas.select_all, ''), ('Open With…', self.open_with_chooser, ''), ('Select by Pattern…', pane.select_pattern, ''),
                ('Search Subfolders', pane.toggle_deep, ''),
                ('Open Terminal Here', pane.open_terminal if can_here else None, ''),
                ('Bookmark This Folder', pane.toggle_bookmark if can_here else None, ''),
                ('', None, 'sep'),
                ('Edit Bookmarks…', self.edit_bookmarks, ''), ('Recent', lambda: pane.navigate(RECENT_LOCATION), ''), ('Trash', lambda: pane.navigate(TRASH_LOCATION), ''),
                ('Places', lambda: pane.navigate(PLACES_LOCATION), ''),
                ('Connect to Server…', pane.connect_server, ''),
                ('', None, 'sep'),
                ('Custom Actions…', self.edit_actions, ''), ('Preferences…', self.show_preferences, ''),
                ('Plugins…', lambda: self.show_preferences('plugins'), ''),
                ('Keyboard Shortcuts', lambda: HelpWindow(self).present(), ''), ('Frame-Time Meter', self.toggle_meter, ''),
                *extensions.main_actions(self)]

    def open_with_chooser(self):
        pane = self.active
        files = [e for e in pane.targets() if not e.special]
        if not files:
            self.flash('Select a file first')
            return
        pane.choose_app(files)

    def edit_actions(self):
        path = useractions.ensure_example()
        ok, error = fs.open_path(path)
        self.flash('Editing' + f' {path}' if ok else error, not ok)

    # ------------------------------------------------------------------ footer
    def flash(self, text, error=False):
        self._flash_text = text
        self._flash_error = error
        if self._flash_timer:
            GLib.source_remove(self._flash_timer)
        self._flash_timer = GLib.timeout_add(FLASH_MS, self._end_flash)
        self._update_hint()

    def flash_error(self, text):
        low = str(text).lower()
        if ('permission denied' in low or 'not permitted' in low or 'not authorized' in low) and admin_tools.available():
            text = f'{text}  ·  ' + 'Tip: right-click a folder › Open as Administrator'
        self.flash(text, True)

    def set_activity(self, key, text):
        """Show (or, with text None/'', remove) a 'busy' message in the status bar: 'Connecting to Google Drive…', 'Loading folder…'.
        Notices (flash) take priority while they are visible."""
        if text:
            if self._activities.get(key) == text:
                return
            self._activities.pop(key, None)
            self._activities[key] = text
        elif self._activities.pop(key, None) is None:
            return
        self._update_hint()

    def _end_flash(self):
        self._flash_timer = 0
        self._flash_text = ''
        self._update_hint()
        return GLib.SOURCE_REMOVE

    def _update_hint(self):
        self.hint.remove_css_class('flash')
        self.hint.remove_css_class('error')
        if self._flash_text and anim.enabled(self.options, 'anim_feedback'):
            self.hint.remove_css_class('hive-flash-in')
            self.hint.add_css_class('hive-flash-in')                                 # notices slide up into the status bar
        else:
            self.hint.remove_css_class('hive-flash-in')
        if self._flash_text:
            self.hint.set_text(self._flash_text)
            self.hint.add_css_class('error' if self._flash_error else 'flash')
            return
        if self._activities:
            self.hint.set_text(list(self._activities.values())[-1])
            self.hint.add_css_class('flash')
            return
        if self._meter_text:
            self.hint.set_text(self._meter_text)
            return
        if self._current is None:
            return
        pane = self.active
        entry = pane.hover_entry
        selection = pane.selection
        if entry is not None and not (len(selection) > 1 and entry in selection):
            parts = [entry.name, KIND_LABELS.get(entry.kind, 'File')]
            if not entry.is_dir and not entry.special:
                parts.append(format_size(entry.size))
            if entry.subtitle:
                parts.append(entry.subtitle)
            self.hint.set_text('  ·  '.join(parts))
            return
        if selection:
            folders = sum(1 for e in selection if e.is_dir)
            files = len(selection) - folders
            total = sum(e.size for e in selection if not e.is_dir and not e.special)
            parts = [f'{len(selection)} ' + 'selected']
            if folders and files:
                parts.append(f'{folders} ' + ('folder' if folders == 1 else 'folders') + f', {files} ' + ('file' if files == 1 else 'files'))
            if total:
                parts.append(format_size(total))
            self.hint.set_text('  ·  '.join(parts))
            return
        count = pane.canvas.count()
        parts = [f'{count} ' + ('item' if count == 1 else 'items')]
        space = fs.free_space(pane.location) if pane.kind == 'dir' and pane.location else None
        if space:
            parts.append(f'{format_size(space[0])} ' + 'free')
        parts.append(default_hint())
        self.hint.set_text('  ·  '.join(parts))

    # ------------------------------------------------------------------ keyboard / mouse buttons
    def _on_mouse_button(self, gesture, n_press, x, y):
        button = gesture.get_current_button()
        if button == 8:
            self.active.go_back()
        elif button == 9:
            self.active.go_forward()

    def _on_key_pressed(self, controller, keyval, keycode, state):
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
        shift = bool(state & Gdk.ModifierType.SHIFT_MASK)
        lower = Gdk.keyval_to_lower(keyval)
        pane = self.active
        if ctrl and lower == Gdk.KEY_l:
            pane.pathbar.focus_entry()
            return True
        if ctrl and lower == Gdk.KEY_f and not shift:
            pane.open_search()                         # also while the search field already has the focus: select its text again
            return True
        if pane.text_input_active():
            return False
        if ctrl:
            if lower == Gdk.KEY_t and not shift:
                self.add_tab(pane.current_dir() or fs.home_dir())
                return True
            if lower == Gdk.KEY_t and shift:
                self.reopen_closed_tab()
                return True
            if lower == Gdk.KEY_w:
                self.close_tab(self._current)
                return True
            if keyval in (Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab, Gdk.KEY_Page_Down, Gdk.KEY_Page_Up):
                backwards = keyval in (Gdk.KEY_ISO_Left_Tab, Gdk.KEY_Page_Up) or (keyval == Gdk.KEY_Tab and shift)
                self.cycle_tab(-1 if backwards else 1)
                return True
            if Gdk.KEY_1 <= keyval <= Gdk.KEY_9:
                index = keyval - Gdk.KEY_1
                if index < len(self.tabs):
                    self.select_tab(self.tabs[index])
                return True
            if keyval == Gdk.KEY_comma:
                self.show_preferences()
                return True
            if lower == Gdk.KEY_f and shift:
                self.toggle_meter()
                return True
            if lower == Gdk.KEY_o and not shift:
                self.open_with_chooser()
                return True
            if lower == Gdk.KEY_b and not shift:
                self.toggle_places()
                return True
            if keyval in (Gdk.KEY_plus, Gdk.KEY_equal, Gdk.KEY_KP_Add):
                self.zoom(1)
                return True
            if keyval in (Gdk.KEY_minus, Gdk.KEY_KP_Subtract, Gdk.KEY_underscore):
                self.zoom(-1)
                return True
            if keyval in (Gdk.KEY_0, Gdk.KEY_KP_0):
                self.zoom(0)
                return True
            if lower == Gdk.KEY_n and not shift:
                self.open_window(pane.current_dir() or fs.home_dir())
                return True
            if lower == Gdk.KEY_s and not shift:
                pane.select_pattern()
                return True
        if bool(state & Gdk.ModifierType.ALT_MASK) and keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            pane.show_properties()
            return True
        if bool(state & Gdk.ModifierType.ALT_MASK) and keyval in (Gdk.KEY_1, Gdk.KEY_2, Gdk.KEY_3, Gdk.KEY_4):
            self.set_view_mode({Gdk.KEY_1: 'list', Gdk.KEY_2: 'grid', Gdk.KEY_3: 'columns', Gdk.KEY_4: 'hive'}[keyval])
            return True
        if keyval == Gdk.KEY_F9:
            self.toggle_sidebar()
            return True
        if keyval == Gdk.KEY_F3:
            self.toggle_split()
            return True
        if keyval == Gdk.KEY_F6:
            self.switch_pane()
            return True
        if keyval == Gdk.KEY_F1:
            HelpWindow(self).present()
            return True
        return pane.handle_key(keyval, state)

    def _on_close(self, window):
        if self.chooser is not None:
            self.chooser.window_closed()
        self._save_now()
        for op in self.ops.active:
            op.cancel()
        for tab in list(self.tabs):
            tab.close()
        self.app.forget(self)
        return False
