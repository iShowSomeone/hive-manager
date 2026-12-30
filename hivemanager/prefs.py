# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Preferences window. Four pages (Appearance, Colours, Interface, Behaviour). Every control applies immediately (live
# preview) through the window's apply_look() / apply_behaviour(); "Save current look" stores the look next to the built-in
# presets. Colours can be set per component (accent, background, text, panels, tile fill, tile border, icon tint) and each
# one can be reset to "follow the theme".

import os

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Gdk', '4.0')
from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

from . import shapes as S  # noqa: E402
from . import uicolors  # noqa: E402
from .menu import ActionMenuButton, collecting  # noqa: E402
from . import menuconfig  # noqa: E402
from .presets import export_look, export_settings, import_look, import_settings, look_of, preset_labels  # noqa: E402
from . import accessibility  # noqa: E402
from .log import log_warn  # noqa: E402
from .widgets import ClickBox, Toggle, compact_titlebar, dismantle  # noqa: E402
from .themes import DEFAULT_OPTIONS, LOOK_KEYS  # noqa: E402
from .themes import (DENSITIES, PADDINGS, HOVER_EFFECTS, KIND_COLOR_MODES, LABEL_CASES, LABEL_FONTS, LAYOUTS, OPEN_ANIMS, RENDERERS,  # noqa: E402
                     SHAPES, SORT_KEYS, THEMES, TILE_STYLES, VIEW_MODES)

LABELS = {
    'surface_gradient': 'Gradient direction', 'window_border': 'Window outline',
    'theme': 'Theme', 'shape': 'Tile shape', 'layout': 'Layout', 'tile_style': 'Tile style', 'hover_effect': 'Hover effect',
    'open_anim': 'Open animation', 'folder_peek': 'Folders open on hover', 'click_feedback': 'Click feedback', 'anim_rows': 'List rows appear', 'anim_style': 'Motion style', 'kind_colors': 'File-type colours', 'sort_key': 'Sort by', 'renderer': 'Renderer',
    'label_font': 'Caption font', 'label_case': 'Caption case', 'ui_density': 'Row density', 'ui_padding': 'Inner padding', 'gpu_skip_software': 'Skip the software Vulkan driver', 'view_mode': 'Default view', 'file_icons': 'File and folder icons', 'search_scope': 'Ctrl+F searches', 'list_icon_size': 'Icon size in lists and columns', 'grid_caption': 'Extra line under grid names', 'remember_folder_view': 'Remember the view of each folder', 'grid_spacing': 'Grid spacing', 'grid_name_lines': 'Lines per grid name', 'grid_thumbnails': 'Thumbnails in the grid', 'miller_folder_column': 'Folder contents column', 'miller_chevrons': 'Arrows after folders', 'search_max_results': 'Most search results', 'grid_zoom': 'Grid icon size', 'surface_mode': 'Window surfaces', 'icon_fallback': 'Icons when the icon theme lacks them', 'thumb_workers': 'Thumbnail workers', 'show_in_folder_service': 'Show in folder service', 'reuse_window': 'One window for other apps', 'fkey_bar': 'F-key bar', 'tree_gitignore': 'Ignored files in the folder tree', 'thumb_external': 'PDF / video thumbnails', 'resource_profile': 'Resource use', 'thumb_decoder': 'JPEG thumbnail decoder', 'folder_stats': 'Folder statistics in the inspector', 'cloud_thumbnails': 'Thumbnails on cloud folders', 'cloud_previews': 'Previews of cloud files', 'cloud_search': 'Searching cloud folders', 'cloud_meta_cache': 'Size of remembered folder listings', 'cloud_file_cache': 'Size of Hive Manager’s file cache', 'cloud_open_mode': 'Open cloud files from the file cache', 'menu_style': 'Right-click menu style', 'size_units': 'File size units', 'date_style': 'Date format',
    'archive_open': 'Double-click on an archive', 'click_tolerance': 'Double-click tolerance', 'rename_select': 'When renaming, select', 'tab_bar': 'Tab bar', 'theme_dark': 'Theme when the system is dark', 'theme_light': 'Theme when the system is light',
}
# (option, title, what it paints, (extra option, value that makes this colour count, value when reset) or None)
COLOR_ROWS = [
    ('accent_color', 'Accent', 'Selection, focus, buttons and highlights', None),
    ('backdrop_color', 'Background', 'The window and the area behind the tiles', None),
    ('text_color', 'Text', 'Labels, names and icons of the interface', None),
    ('surface_color', 'Panels', 'Sidebars, menus and cards', None),
    ('tile_color', 'Tile fill', 'Honeycomb tiles (empty = by file type)', None),
    ('border_color', 'Tile border', 'Honeycomb tile outlines', ('border_mode', 'custom', 'kind')),
    ('icon_tint_color', 'Icon tint', 'Honeycomb icons', ('icon_tint', 'custom', 'original')),
]
# one colour per part of the interface (uicolors.ELEMENTS) and the gradient's second colour
for _option, _title, _hint in uicolors.ELEMENTS:
    COLOR_ROWS.append((_option, _title, _hint, None))
COLOR_ROWS.append(('surface_gradient_color', 'Gradient end colour', 'Second colour of the Gradient window surface (empty = accent tint)', None))
PAGE_GROUPS = [
    ('', [('plugins', 'Plugins')]),             # no heading: on its own at the top
    ('Personalise', [('look', 'Appearance'), ('colors', 'Colours'), ('tiles', 'Honeycomb tiles'), ('animations', 'Animations')]),
    ('Browsing', [('layouts', 'Views'), ('files', 'Files and sorting'), ('finding', 'Search')]),
    ('Panels and menus', [('interface', 'Panels and bars'), ('menus', 'Menus and toolbar')]),
    ('System', [('behaviour', 'General'), ('performance', 'Performance and memory'), ('cloud', 'Cloud storage'),
                    ('advanced', 'Backup and advanced')]),
    ('', [('about', 'About')]),                 # no heading: a separator, at the very bottom
]
PAGES = [page for _group, pages in PAGE_GROUPS for page in pages]
PAGE_DESCRIPTIONS = {
    'look': 'Theme, window style, text size and spacing.',
    'colors': 'Pick your own colour for any part of the interface.',
    'tiles': 'How the honeycomb view looks: shape, size and captions.',
    'animations': 'How much the interface moves, and how.',
    'layouts': 'Which view opens by default and how list, grid and columns views look.',
    'files': 'Hidden files, sorting, how sizes and dates are written, icons and naming.',
    'finding': 'What Ctrl+F searches.',
    'interface': 'Which side panels and bars are shown.',
    'menus': 'Choose which entries the right-click menu, main menu and toolbar show.',
    'behaviour': 'Clicking, confirmations, startup and terminal.',
    'performance': 'Memory and processor use. Useful on small or older computers.',
    'cloud': 'Google Drive, MEGA and other cloud storage shown as folders.',
    'advanced': 'Back up or share your settings, diagnostics and reset.',
    'plugins': 'Add features such as viewers and editors, or change how Hive Manager behaves.',
    'about': 'Version, updates and links.',
}
PAGE_TITLES = dict(PAGES)
LAZY_PAGES = not os.environ.get('HIVE_EAGER_PREFS')

LABELS.update({
    'theme': 'Colour theme', 'shape': 'Tile shape', 'layout': 'Tile arrangement', 'tile_style': 'Tile style', 'hover_effect': 'Hover effect',
    'open_anim': 'Folder-open animation', 'folder_peek': 'Peek into folders on hover', 'click_feedback': 'Click feedback', 'anim_rows': 'List rows appear',
    'anim_style': 'Motion feel', 'kind_colors': 'Colour tiles by file type', 'ui_density': 'Spacing', 'view_mode': 'Default view',
    'file_icons': 'Icon style', 'search_scope': 'Ctrl+F searches', 'list_icon_size': 'Icon size in lists', 'grid_caption': 'Second line under names',
    'grid_spacing': 'Space between items', 'grid_name_lines': 'Lines per name', 'grid_thumbnails': 'Picture thumbnails',
    'miller_folder_column': 'Folder contents column', 'miller_chevrons': 'Arrows after folders', 'search_max_results': 'Most deep-search results',
    'grid_zoom': 'Icon size', 'surface_mode': 'Window style', 'icon_fallback': 'Missing icons', 'thumb_workers': 'Thumbnail workers',
    'show_in_folder_service': 'Open “Show in folder” requests', 'reuse_window': 'Reuse the open window', 'fkey_bar': 'Function-key bar', 'tree_gitignore': 'Files ignored by Git',
    'thumb_external': 'PDF and video thumbnails', 'resource_profile': 'Resource profile', 'thumb_decoder': 'Photo decoder',
    'folder_stats': 'Folder statistics', 'renderer': 'Honeycomb drawing', 'size_units': 'File sizes', 'date_style': 'Dates',
    'archive_open': 'On double-click', 'click_tolerance': 'Double-click', 'rename_select': 'When renaming, select', 'tab_bar': 'Tab bar', 'theme_dark': 'Dark theme', 'theme_light': 'Light theme',
    'thumb_ram': 'Thumbnail memory', 'thumb_disk': 'Thumbnail disk cache', 'gsk_renderer': 'Window graphics', 'sort_key': 'Sort by',
    'menu_style': 'Right-click menu', 'label_font': 'Caption font', 'label_case': 'Caption capitalisation', 'language': 'Language',
    'surface_gradient': 'Gradient direction', 'window_border': 'Window outline', 'cloud_thumbnails': 'Thumbnails', 'cloud_previews': 'Previews',
    'cloud_search': 'Searching', 'cloud_meta_cache': 'Remembered folder listings', 'cloud_file_cache': 'File cache size',
    'cloud_open_mode': 'Open files from the cache',
})
HINTS = {
    'follow_system': 'Switches between the light and dark theme below when the system does.',
    'surface_mode': 'Solid is opaque. Glass makes panels see-through. “Follow my GTK theme” lets your own gtk.css style everything.',
    'ui_density': 'Height of rows, buttons, tabs and bars (8 steps, 24-56 px). Ctrl + / Ctrl - step through them in lists and columns.',
    'ui_padding': 'Space inside bars, rows, menus, cards and dialogs, independent of the height.',
    'gpu_skip_software': 'Hides the CPU-only Vulkan driver (lavapipe) when a real graphics driver exists; saves about 30 MB of memory. Restart needed.',
    'anim_enabled': 'Master switch. It also follows the system setting for reduced motion.',
    'remember_folder_view': 'Off: every folder uses the view chosen in the top bar.',
    'grid_thumbnails': 'Off shows icons only.',
    'miller_folder_column': 'Shows what is inside the selected folder in the next column.',
    'search_scope': 'A deep search also looks inside every subfolder.',
    'size_units': 'Decimal: 1 kB = 1000 bytes. Binary: 1 KiB = 1024 bytes.',
    'file_icons': 'Hive’s own icons follow the theme and animations. The system icon theme looks more familiar.',
    'icon_fallback': 'What to do when the icon theme has no picture for a file type.',
    'tree_gitignore': 'How the folder tree treats files that a .gitignore file lists.',
    'sidebar_fixed': 'A fixed inspector is 350 px wide.',
    'fkey_bar': 'F2 Rename, F3 Split, F4 Terminal, F5 Refresh, F7 / F8 copy or move to the other pane.',
    'startup_folder': 'Leave empty to use the setting above.',
    'terminal_command': 'Leave empty to use the system default.',
    'resource_profile': 'Automatic chooses from this computer’s memory and processor.',
    'thumbnails': 'Off shows icons only: nothing is decoded or cached.',
    'thumb_ram': 'Memory used to keep thumbnails ready while you scroll back and forth.',
    'thumb_disk': 'The disk cache in ~/.cache/thumbnails is shared with other apps.',
    'thumb_decoder': 'Pillow’s scaled JPEG decoder is the fastest when it is installed.',
    'thumb_external': 'PDF needs pdftoppm (poppler-utils). Video also needs ffmpegthumbnailer or ffmpeg.',
    'thumb_exif': 'Much faster for big photos.',
    'thumb_low_priority': 'Keeps scrolling smooth while thumbnails are made.',
    'folder_stats': 'Item counts and sizes in the inspector. Full can be slow in huge folders.',
    'memory_auto_release': 'After 20 seconds in the background, Hive Manager empties its caches and returns memory to the system.',
    'gsk_renderer': 'Software drawing uses less graphics memory but is slower. Takes effect after a restart.',
    'renderer': 'Which engine draws the honeycomb view.',
    'memory_trace': 'Adds the Python allocations by source line to the memory report. It keeps a record of every allocation, which costs tens of MB of memory and some speed: switch it off afterwards.',
    'perf_log': 'Records how long loading, sorting, drawing and thumbnails take, and CPU and memory use. It costs almost nothing.',
    'show_in_folder_service': 'Lets other apps’ “Show in folder” open Hive Manager while it runs. Takes effect at the next start.',
    'reuse_window': '“Show in folder” switches to the tab with that folder, or adds one, instead of opening another window.',
    'single_click': 'Off: double-click to open.',
    'confirm_delete': 'Asks before “Delete permanently”.',
    'confirm_trash': 'Asks before moving files to the Trash.',
    'restore_tabs': 'Reopens the tabs of the last session.',
    'show_hidden': 'Files whose names start with a dot.',
    'rename_select': 'What is selected when you start renaming.',
    'click_tolerance': 'How far apart and how slow the two clicks of a double-click may be. Relaxed: 12 px / 0.5 s, very relaxed: 24 px / 0.7 s; the system values are 5 px / 0.4 s on most desktops.',
    'archive_open': 'Automatic: an archive app that is your default keeps the file; if the default is a file manager, it is extracted here.',
}


class PageBox(Gtk.Box):
    """A Preferences page. open_section() starts a titled card; everything appended afterwards goes into that card (so every existing
    builder and the Cloud page keep working with plain box.append(...))."""

    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.card = None
        self.add_css_class('hive-prefs-page')

    def append(self, child):
        if self.card is not None:
            self.card.append(child)
        else:
            Gtk.Box.append(self, child)

    def add_plain(self, child):
        Gtk.Box.append(self, child)

    def open_section(self, title, first=False):
        label = Gtk.Label(label=title)
        label.set_xalign(0.0)
        label.add_css_class('hive-prefs-section')
        if first:
            label.set_margin_top(6)
        Gtk.Box.append(self, label)
        self.card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.card.add_css_class('hive-prefs-group')
        Gtk.Box.append(self, self.card)
        return self.card


def rgb_to_hex(red, green, blue):
    """Floats 0..1 -> '#rrggbb'."""
    return '#%02x%02x%02x' % tuple(int(round(max(0.0, min(1.0, c)) * 255)) for c in (red, green, blue))


def default_color_of(option, palette):
    """The colour an option has while it is empty ('follow the theme'), as floats, for the swatch."""
    mapping = {'accent_color': 'accent', 'backdrop_color': 'backdrop', 'text_color': 'fg', 'surface_color': 'surface',
               'tile_color': 'surface', 'border_color': 'accent', 'icon_tint_color': 'fg'}
    if option in uicolors.OPTIONS:
        return uicolors.default_of(option, palette)
    if option == 'surface_gradient_color':
        return S.mix(palette['backdrop'], palette['accent'], 0.22)
    return palette[mapping[option]]


def _make_color_button():
    """Gtk.ColorDialogButton (GTK 4.10+) or the older Gtk.ColorButton. -> (button, signal name)."""
    if hasattr(Gtk, 'ColorDialogButton') and hasattr(Gtk, 'ColorDialog'):
        dialog = Gtk.ColorDialog()
        dialog.set_with_alpha(False)
        return Gtk.ColorDialogButton.new(dialog), 'notify::rgba'
    button = Gtk.ColorButton()
    button.set_use_alpha(False)
    return button, 'color-set'


class Choice:
    """A drop-down made of our own menu card (consistent with the rest of the chrome)."""

    def __init__(self, values, labels, on_pick):
        self.values = list(values)
        self.labels = list(labels)
        self._on_pick = on_pick
        self.value = self.values[0] if self.values else None
        self.menu = ActionMenuButton(self.labels[0] if self.labels else '', self._actions, css='hive-choice')
        self.button = self.menu.button

    def _actions(self):
        return [((('\u25cf ' if value == self.value else '\u25cb ') + label), (lambda v=value: self._pick(v)), '')
                for value, label in zip(self.values, self.labels)]

    def _pick(self, value):
        self.set(value)
        self._on_pick(value)

    def set(self, value):
        if value in self.values:
            self.value = value
            self.button.set_label(self.labels[self.values.index(value)])


class PreferencesWindow(Gtk.Window):
    def __init__(self, parent, host):
        """host: the HiveWindow (provides options, presets and apply_* methods)."""
        super().__init__(title='Preferences')
        self._menus = []                  # every drop-down built for this window: disposed when it closes (see widgets.dismantle)
        with collecting(self._menus):
            self._construct(parent, host)

    def _construct(self, parent, host):
        self.set_transient_for(parent)
        self.set_default_size(1000, 760)
        self.set_size_request(640, 420)
        self.add_css_class('hive-props')
        self.add_css_class('hive-prefs')
        compact_titlebar(self)       # our own slim title bar: the theme's has a huge round close button and clashed with the app
        self._look_timer = 0
        self._host = host
        self._loading = True
        self._controls = {}       # option -> (widget, kind, values)
        self._color_rows = {}     # option -> (button, status label)
        self._pages = {}
        self._page = None
        self._last_page = 'look'
        self._page_keys = {}      # page -> option keys (for 'Reset this page')
        self._search_rows = []    # (page, text, row widget) for the search box
        self._search_hints = {}   # id(row) -> the row's explanation, also searched
        self._reset_armed = False

        shell = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        nav = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        nav.add_css_class('hive-prefs-nav')
        nav.set_size_request(236, -1)
        self._tabs = {}
        self._search = Gtk.SearchEntry()
        self._search.set_placeholder_text('Search settings')
        self._search.add_css_class('hive-rename-entry')
        self._search.set_margin_bottom(8)
        self._search.connect('search-changed', self._on_search)
        nav.append(self._search)
        nav_scroll = Gtk.ScrolledWindow()
        nav_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        nav_scroll.set_vexpand(True)
        nav_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        nav_scroll.set_child(nav_list)
        for group, pages in PAGE_GROUPS:
            if group:
                heading = Gtk.Label(label=group.upper())
                heading.set_xalign(0.0)
                heading.add_css_class('hive-prefs-groupname')
                nav_list.append(heading)
            elif group != PAGE_GROUPS[0][0] or pages != PAGE_GROUPS[0][1]:
                line = Gtk.Separator(margin_top=14, margin_bottom=8, margin_start=12, margin_end=12)
                nav_list.append(line)
            for key, title in pages:
                # A plain box + label, not a Gtk.Button: theme button rules (height, frame, hover colours) overrode our styling.
                button = ClickBox(on_click=lambda _b, k=key: self.show_page(k))
                button.add_css_class('hive-prefs-tab')
                label = Gtk.Label(label=title)
                label.set_xalign(0.0)
                label.set_hexpand(True)
                button.append(label)
                nav_list.append(button)
                self._tabs[key] = button
        nav.append(nav_scroll)
        shell.append(nav)
        self._stack = Gtk.Stack()
        self._stack.set_hexpand(True)
        self._stack.set_vexpand(True)
        if self._host.options.get('anim_pages', True):
            self._stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
            self._stack.set_transition_duration(140)
        shell.append(self._stack)
        self.set_child(shell)

        # Pages are built on demand (the whole window used to take ~110 ms to open); the rest follow in idle time, and all of them
        # exist before a search runs. Tests set HIVE_EAGER_PREFS=1 to get every page at once.
        self._builders = {'look': self._build_look, 'colors': self._build_colors, 'tiles': self._build_tiles, 'animations': self._build_animations,
                          'layouts': self._build_layouts, 'files': self._build_files, 'finding': self._build_finding,
                          'interface': self._build_interface, 'menus': self._build_menus,
                          'behaviour': self._build_behaviour, 'performance': self._build_performance, 'cloud': self._build_cloud, 'advanced': self._build_advanced,
                          'plugins': self._build_plugins, 'about': self._build_about}
        self._built = set()
        self._build_search_page()
        self.show_page('look')
        if not LAZY_PAGES:
            self._ensure_all()                      # pages are otherwise built only when opened (or all at once by the first search): building
                                                    # them all in the background cost 15-30 MB that never went back to the system

        self._loading = False
        self.sync()
        keys = Gtk.EventControllerKey.new()
        keys.connect('key-pressed', self._on_key)
        self.add_controller(keys)
        self.connect('close-request', self._on_close)

    def _on_key(self, _controller, keyval, _keycode, _state):
        if keyval != Gdk.KEY_Escape:
            return False
        if self._search.get_text():
            self._search.set_text('')                 # Escape first clears the search, then closes the window
            return True
        self.close()
        return True

    def _on_close(self, *_args):
        if self._look_timer:                      # apply a pending slider change before going away
            GLib.source_remove(self._look_timer)
            self._look_timer = 0
            self._host.apply_look()
        GLib.idle_add(self._dismantle)            # after GTK and the other close handlers are done with the widgets
        return False

    def _dismantle(self):
        import gc
        from . import memory
        dismantle(self, self._menus)
        gc.collect()
        memory.schedule_trim(800)                 # the destroyed widgets' memory goes back to the system
        return GLib.SOURCE_REMOVE

    def _schedule_look(self):
        """Sliders fire dozens of changes per second; restyling the whole app for each one made the window feel stuck."""
        if self._look_timer:
            GLib.source_remove(self._look_timer)
        self._look_timer = GLib.timeout_add(90, self._flush_look)

    def _flush_look(self):
        self._look_timer = 0
        self._host.apply_look()
        return False

    # ------------------------------------------------------------------ pages
    def _ensure(self, key):
        if key in self._built or key not in self._builders:
            return
        self._built.add(key)
        saved = self._page
        with collecting(self._menus):
            self._builders[key]()
        self._page = saved
        self.sync()                                   # the new controls take the current values

    def _ensure_all(self):
        for key in self._builders:
            self._ensure(key)

    def show_page(self, key):
        self._ensure(key)
        if key != 'search':
            self._last_page = key
        self._stack.set_visible_child_name(key)
        for name, button in self._tabs.items():
            if name == key:
                button.add_css_class('on')
            else:
                button.remove_css_class('on')

    def _new_page(self, key):
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.add_css_class('hive-prefs-scroll')
        box = PageBox()
        title = Gtk.Label(label=PAGE_TITLES.get(key, key))
        title.set_xalign(0.0)
        title.add_css_class('hive-prefs-title')
        box.add_plain(title)
        if key in PAGE_DESCRIPTIONS:
            desc = Gtk.Label(label=PAGE_DESCRIPTIONS[key])
            desc.set_xalign(0.0)
            desc.set_wrap(True)
            desc.add_css_class('hive-prefs-desc')
            box.add_plain(desc)
        scroller.set_child(box)
        self._stack.add_named(scroller, key)
        self._pages[key] = box
        self._page = key
        return box

    def _build_look(self):
        box = self._new_page('look')
        self._heading(box, 'Colour theme', first=True)
        self._choice(box, 'theme', list(THEMES), lambda k: THEMES[k]['name'])
        self._switch(box, 'follow_system', 'Follow the system light / dark setting', behaviour=True)
        self._choice(box, 'theme_dark', list(THEMES), lambda k: THEMES[k]['name'], behaviour=True)
        self._choice(box, 'theme_light', list(THEMES), lambda k: THEMES[k]['name'], behaviour=True)
        self._heading(box, 'Presets')
        self._preset_ids = []
        self._preset = Choice(['-'], ['\u2014'], self._on_preset_pick)
        self._row(box, 'Look preset', self._preset.button, 'A preset sets the theme, tile style and many other look options at once.')
        save_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        save_row.set_margin_top(8)
        self._preset_name = Gtk.Entry()
        self._preset_name.set_placeholder_text('Name for a new preset')
        self._preset_name.set_hexpand(True)
        self._preset_name.add_css_class('hive-rename-entry')
        save = Gtk.Button(label='Save current look')
        save.add_css_class('hive-dialog-button')
        save.connect('clicked', self._on_save_preset)
        save_row.append(self._preset_name)
        save_row.append(save)
        box.append(save_row)
        self._button_rows(box, [('Copy look as text', self._on_export_look), ('Apply look from clipboard', self._on_import_look),
                                ('Save look to file…', self._on_export_look_file), ('Load look from file…', self._on_import_look_file)])
        self._heading(box, 'Text and spacing')
        self._choice(box, 'ui_density', DENSITIES, lambda v: {'tiny': 'Tiny (24 px)', 'compact': 'Compact (28 px)', 'snug': 'Default (32 px)',
                                                              'comfortable': 'Comfortable (36 px)', 'roomy': 'Roomy (40 px)',
                                                              'spacious': 'Spacious (44 px)', 'large': 'Large (50 px)', 'huge': 'Huge (56 px)'}[v])
        self._choice(box, 'ui_padding', PADDINGS, lambda v: {'none': 'Almost none', 'tight': 'Tight', 'snug': 'Default', 'normal': 'Normal',
                                                             'roomy': 'Roomy', 'airy': 'Airy', 'extra': 'Extra wide'}[v])
        self._spin(box, 'ui_font_size', 'Interface text size', 11, 17)
        self._scale(box, 'ui_radius', 'Corner roundness', 0, 20, 1, digits=0)
        note = Gtk.Label(label='Ctrl + / Ctrl - / Ctrl 0 change the row or tile size. Presets with a square look (Blueprint, Terminal) keep sharp corners whatever the roundness is.')
        note.set_xalign(0.0)
        note.set_wrap(True)
        note.add_css_class('hive-prefs-hint')
        note.set_margin_bottom(10)
        box.append(note)
        self._heading(box, 'Window style')
        self._choice(box, 'surface_mode', ['solid', 'glass', 'theme', 'gradient'],
                     lambda v: {'solid': 'Solid', 'glass': 'Glass (translucent)', 'theme': 'Follow my GTK theme', 'gradient': 'Gradient'}[v], behaviour=True)
        self._scale(box, 'surface_opacity', 'Glass opacity', 0.2, 1.0, 0.05, 2)
        self._choice(box, 'surface_gradient', ['vertical', 'diagonal', 'horizontal', 'radial'],
                     lambda v: {'vertical': 'Top to bottom', 'diagonal': 'Diagonal', 'horizontal': 'Left to right', 'radial': 'Glow from the top'}[v], behaviour=True)
        self._scale(box, 'bars_opacity', 'Sidebar, toolbar and status bar opacity', 0.4, 1.0, 0.05, 2)
        self._scale(box, 'menu_opacity', 'Menu opacity', 0.4, 1.0, 0.05, 2)
        self._choice(box, 'window_border', ['none', 'thin', 'accent'],
                     lambda v: {'none': 'None', 'thin': 'Thin line', 'accent': 'Accent colour'}[v], behaviour=True)
        from . import surfaces
        if surfaces.user_css_present():
            found = Gtk.Label(label='Your own GTK stylesheet (~/.config/gtk-4.0/gtk.css) is active. In Solid and Glass mode Hive Manager overrides it for its own windows; choose “Follow my GTK theme” to let it style everything.')
            found.set_xalign(0.0)
            found.set_wrap(True)
            found.add_css_class('hive-prefs-hint')
            found.set_margin_bottom(10)
            box.append(found)
        self._reset_footer(box, 'look')

    def _build_tiles(self):
        box = self._new_page('tiles')
        self._heading(box, 'Shape and size', first=True)
        self._choice(box, 'shape', SHAPES)
        self._choice(box, 'layout', LAYOUTS)
        self._scale(box, 'tile_size', 'Tile size', 0.6, 1.5, 0.05)
        self._scale(box, 'min_scale', 'Edge tile size (fisheye)', 0.2, 1.0, 0.05)
        self._heading(box, 'Style')
        self._choice(box, 'tile_style', TILE_STYLES)
        self._scale(box, 'tile_opacity', 'Tile opacity', 0.05, 1.0, 0.05)
        self._scale(box, 'border_width', 'Border width', 0, 6, 0.5)
        self._choice(box, 'kind_colors', KIND_COLOR_MODES)
        self._choice(box, 'hover_effect', HOVER_EFFECTS)
        self._heading(box, 'Captions')
        self._spin(box, 'caption_lines', 'Caption lines', 1, 3)
        self._scale(box, 'label_size', 'Caption size', 0.6, 1.6, 0.05)
        self._choice(box, 'label_font', LABEL_FONTS)
        self._choice(box, 'label_case', LABEL_CASES)
        self._reset_footer(box, 'tiles')

    def _build_colors(self):
        box = self._new_page('colors')
        self._heading(box, 'Interface colours', first=True)
        note = Gtk.Label(label='“Reset” makes a colour follow the theme again.')
        note.set_xalign(0.0)
        note.set_wrap(True)
        note.add_css_class('hive-props-key')
        box.append(note)
        for option, title, hint, _extra in COLOR_ROWS:
            line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            line.add_css_class('hive-colorrow')
            text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            text.set_hexpand(True)
            name = Gtk.Label(label=title)
            name.set_xalign(0.0)
            name.add_css_class('hive-props-value')
            sub = Gtk.Label(label=hint)
            sub.set_xalign(0.0)
            sub.add_css_class('hive-props-key')
            text.append(name)
            text.append(sub)
            line.append(text)
            status = Gtk.Label(label='')
            status.add_css_class('hive-props-key')
            line.append(status)
            button, signal = _make_color_button()
            button.connect(signal, lambda b, *_a, o=option: self._on_color(o, b))
            line.append(button)
            reset = Gtk.Button(label='Reset')
            reset.set_has_frame(False)
            reset.add_css_class('hive-link')
            reset.connect('clicked', lambda _b, o=option: self._reset_color(o))
            line.append(reset)
            box.append(line)
            self._color_rows[option] = (button, status)
            self._track(option)
        reset_all = Gtk.Button(label='Reset all colours')
        reset_all.add_css_class('hive-dialog-button')
        reset_all.set_halign(Gtk.Align.START)
        reset_all.set_margin_top(10)
        reset_all.connect('clicked', lambda _b: self._reset_all_colors())
        box.append(reset_all)

    def _build_interface(self):
        box = self._new_page('interface')
        self._heading(box, 'Side panels', first=True)
        self._switch(box, 'places_open', 'Places sidebar (left)', behaviour=True)
        self._switch(box, 'sidebar_open', 'Inspector (right)', behaviour=True)
        self._switch(box, 'sidebar_fixed', 'Fixed inspector width', behaviour=True)
        self._spin_behaviour(box, 'sidebar_width', 'Inspector width when not fixed', 150, 900, 10)
        self._heading(box, 'Bars')
        self._switch(box, 'show_statusbar', 'Status bar', behaviour=True)
        self._switch(box, 'fkey_bar', 'Function-key bar', behaviour=True)
        self._choice(box, 'tab_bar', ['auto', 'always'], lambda v: 'Only with several tabs' if v == 'auto' else 'Always', behaviour=True)
        tip = Gtk.Label(label='Tip: dragging the inspector’s edge nearly shut collapses it (when its width is not fixed).')
        tip.set_xalign(0.0)
        tip.set_wrap(True)
        tip.add_css_class('hive-prefs-hint')
        tip.set_margin_bottom(10)
        box.append(tip)
        self._reset_footer(box, 'interface')

    def _build_layouts(self):
        box = self._new_page('layouts')
        self._heading(box, 'Default view', first=True)
        self._choice(box, 'view_mode', VIEW_MODES, lambda v: {'list': 'List', 'grid': 'Grid', 'columns': 'Columns', 'hive': 'Honeycomb'}[v], behaviour=True)
        self._switch(box, 'remember_folder_view', 'Remember the view of each folder', behaviour=True)
        self._heading(box, 'List')
        self._choice(box, 'list_icon_size', ['auto', 'small', 'medium', 'large', 'huge'],
                     lambda v: {'auto': 'Follow the spacing setting', 'small': 'Small (16 px)', 'medium': 'Medium (24 px)', 'large': 'Large (32 px)', 'huge': 'Huge (48 px)'}[v], behaviour=True)
        self._heading(box, 'Grid')
        self._choice(box, 'grid_zoom', ['small', 'medium', 'large', 'huge'], lambda v: {'small': 'Small', 'medium': 'Medium', 'large': 'Large', 'huge': 'Huge'}[v], behaviour=True)
        self._choice(box, 'grid_spacing', ['tight', 'normal', 'roomy'], lambda v: {'tight': 'Tight', 'normal': 'Normal', 'roomy': 'Roomy'}[v], behaviour=True)
        self._choice(box, 'grid_name_lines', ['auto', '1', '2', '3'], lambda v: 'Automatic' if v == 'auto' else v, behaviour=True)
        self._choice(box, 'grid_caption', ['none', 'size', 'modified', 'type'], lambda v: {'none': 'Nothing', 'size': 'Size', 'modified': 'Modified date', 'type': 'Type'}[v], behaviour=True)
        self._switch(box, 'grid_thumbnails', 'Show picture thumbnails', behaviour=True)
        self._heading(box, 'Columns')
        self._spin_behaviour(box, 'miller_width', 'Column width', 160, 480, 10)
        self._switch(box, 'miller_folder_column', 'Show the selected folder’s contents', behaviour=True)
        self._switch(box, 'miller_chevrons', 'Show an arrow after folder names', behaviour=True)
        self._reset_footer(box, 'layouts')

    def _build_files(self):
        box = self._new_page('files')
        self._heading(box, 'What is shown', first=True)
        self._switch(box, 'show_hidden', 'Show hidden files', behaviour=True)
        self._switch(box, 'folders_first', 'List folders before files', behaviour=True)
        self._heading(box, 'Sorting')
        self._choice(box, 'sort_key', SORT_KEYS, behaviour=True)
        self._switch(box, 'sort_desc', 'Sort in descending order', behaviour=True)
        self._switch(box, 'remember_folder_sort', 'Remember the sort order of each folder', behaviour=True)
        self._heading(box, 'Sizes and dates')
        self._choice(box, 'size_units', ['decimal', 'binary'], lambda v: 'Decimal (kB, MB)' if v == 'decimal' else 'Binary (KiB, MiB)', behaviour=True)
        self._choice(box, 'date_style', ['friendly', 'iso', 'long'],
                     lambda v: {'friendly': 'Friendly (Today, 14:05)', 'iso': 'ISO (2026-11-29 14:05)', 'long': 'Long (29 Nov 2026, 14:05)'}[v], behaviour=True)
        self._heading(box, 'List columns')
        self._switch(box, 'col_size', 'Size', behaviour=True)
        self._switch(box, 'col_modified', 'Modified', behaviour=True)
        self._switch(box, 'col_type', 'Type', behaviour=True)
        self._switch(box, 'col_permissions', 'Permissions', behaviour=True)
        self._switch(box, 'col_owner', 'Owner', behaviour=True)
        self._heading(box, 'Icons')
        self._choice(box, 'file_icons', ['hive', 'gtk'], lambda v: 'Hive Manager’s own' if v == 'hive' else 'System icon theme', behaviour=True)
        self._choice(box, 'icon_fallback', ['auto', 'always', 'never'],
                     lambda v: {'auto': 'Draw one when the theme has none', 'always': 'Always use the drawn icons', 'never': 'Theme only (may stay blank)'}[v], behaviour=True)
        self._choice(box, 'tree_gitignore', ['dim', 'hide', 'off'],
                     lambda v: {'dim': 'Dim them', 'hide': 'Hide them', 'off': 'Show normally'}[v], behaviour=True)
        self._heading(box, 'Archives')
        self._choice(box, 'archive_open', ['auto', 'extract', 'app'],
                     lambda v: {'auto': 'Automatic', 'extract': 'Extract here', 'app': 'Open with the default app'}[v], behaviour=True)
        self._heading(box, 'Creating and renaming')
        self._text(box, 'new_folder_name', 'Name of a new folder', 'New Folder')
        self._text(box, 'new_file_name', 'Name of a new file', 'New File')
        self._choice(box, 'rename_select', ['name', 'all'], lambda v: 'Name only (not the extension)' if v == 'name' else 'The whole name', behaviour=True)
        self._reset_footer(box, 'files')

    def _build_finding(self):
        box = self._new_page('finding')
        self._heading(box, 'Ctrl+F', first=True)
        self._choice(box, 'search_scope', ['folder', 'deep'], lambda v: 'This folder only' if v == 'folder' else 'This folder and all subfolders', behaviour=True)
        self._spin_behaviour(box, 'search_max_results', 'Most results a deep search collects', 500, 100000, 500)
        note = Gtk.Label(label='Searching inside cloud folders has its own setting under Cloud storage.')
        note.set_xalign(0.0)
        note.set_wrap(True)
        note.add_css_class('hive-prefs-hint')
        note.set_margin_bottom(10)
        box.append(note)
        self._reset_footer(box, 'finding')

    def _build_performance(self):
        box = self._new_page('performance')
        self._heading(box, 'Resource use', first=True)
        self._choice(box, 'resource_profile', ['auto', 'light', 'balanced', 'full'],
                     lambda v: {'auto': 'Automatic', 'light': 'Light: least memory, one worker', 'balanced': 'Balanced',
                                'full': 'Full: more memory and workers'}[v], behaviour=True)
        self._choice(box, 'renderer', RENDERERS, behaviour=True)
        self._choice(box, 'gsk_renderer', ['auto', 'gl', 'software'],
                     lambda v: {'auto': 'Automatic', 'gl': 'OpenGL', 'software': 'Software (least graphics memory)'}[v], behaviour=True)
        self._switch(box, 'gpu_skip_software', 'Skip the software Vulkan driver', behaviour=True)
        self._heading(box, 'Thumbnails')
        self._switch(box, 'thumbnails', 'Show picture thumbnails', behaviour=True)
        self._choice(box, 'thumb_ram', ['profile', 'small', 'minimal'],
                     lambda v: {'profile': 'Follow the resource profile', 'small': 'Small (about 6 MB)', 'minimal': 'Minimal (about 2 MB)'}[v], behaviour=True)
        self._choice(box, 'thumb_disk', ['full', 'read', 'off'],
                     lambda v: {'full': 'Read and save', 'read': 'Only use existing thumbnails', 'off': 'Do not use'}[v], behaviour=True)
        self._choice(box, 'thumb_decoder', ['auto', 'gdkpixbuf'], lambda v: 'Automatic' if v == 'auto' else 'Always GdkPixbuf', behaviour=True)
        self._choice(box, 'thumb_external', ['off', 'pdf', 'pdf_video'],
                     lambda v: {'off': 'Only those the system made', 'pdf': 'Make PDF thumbnails', 'pdf_video': 'Make PDF and video thumbnails'}[v], behaviour=True)
        self._switch(box, 'thumb_exif', 'Use the preview inside photos', behaviour=True)
        self._heading(box, 'Background work')
        self._choice(box, 'thumb_workers', ['auto', '1', '2', '3', '4', '6', '8'], lambda v: 'Automatic' if v == 'auto' else v, behaviour=True)
        self._switch(box, 'thumb_low_priority', 'Run thumbnail workers at low priority', behaviour=True)
        self._choice(box, 'folder_stats', ['full', 'balanced', 'off'],
                     lambda v: {'full': 'Full', 'balanced': 'Balanced (first 20 000 items)', 'off': 'Off'}[v], behaviour=True)
        self._heading(box, 'Memory')
        self._switch(box, 'memory_auto_release', 'Give memory back when in the background', behaviour=True)
        self._memory_label = Gtk.Label(label=self._memory_now())
        self._memory_label.set_xalign(0.0)
        self._memory_label.set_wrap(True)
        self._memory_label.add_css_class('hive-prefs-hint')
        self._memory_label.set_margin_top(6)
        box.append(self._memory_label)
        self._button_rows(box, [('Release memory now', self._on_release_memory), ('Memory report…', self._on_memory_report),
                                ('Show / hide the frame-time meter', self._on_toggle_meter)], per_row=3, margin_top=4)
        self._switch(box, 'memory_trace', 'Track Python memory for the report', behaviour=True)
        note = Gtk.Label(label='A large part of the memory is the toolkit and graphics driver rather than Hive Manager’s own data; the memory report shows the split.')
        note.set_xalign(0.0)
        note.set_wrap(True)
        note.add_css_class('hive-prefs-hint')
        note.set_margin_bottom(10)
        box.append(note)
        self._reset_footer(box, 'performance')

    def _build_cloud(self):
        from .cloud import ui as cloud_ui
        cloud_ui.build_page(self, self._new_page('cloud'))

    def _on_release_memory(self, _button=None):
        """`clicked` passes the button: the handler must accept it (a missing argument used to raise TypeError) and survive a failing release."""
        try:
            self._memory_label.set_text(self._host.release_memory())
        except Exception as exc:
            log_warn(f'release memory: {exc!r}')
            self._memory_label.set_text('Could not release memory: %s' % exc)

    def _on_memory_report(self, _button=None):
        """A window with the memory report (where the resident memory comes from) and a Copy button."""
        try:
            text = self._host.memory_full_report()
        except Exception as exc:
            log_warn(f'memory report: {exc!r}')
            self._tell('Could not make the memory report: %s' % exc, True)
            return
        dialog = Gtk.Window(title='Memory report')
        dialog.set_transient_for(self)
        dialog.set_default_size(720, 560)
        dialog.add_css_class('hive-props')
        compact_titlebar(dialog)
        shell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        shell.add_css_class('hive-props-body')
        view = Gtk.TextView()
        view.set_editable(False)
        view.set_monospace(True)
        view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        view.get_buffer().set_text(text)
        scroller = Gtk.ScrolledWindow()
        scroller.set_vexpand(True)
        scroller.set_child(view)
        shell.append(scroller)
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        copy = Gtk.Button(label='Copy report')
        copy.add_css_class('hive-dialog-button')
        copy.connect('clicked', lambda _b: self.get_display().get_clipboard().set(text))
        row.append(copy)
        where = Gtk.Label(label='Also saved to ~/.local/state/hive-manager/memory-report.txt')
        where.add_css_class('hive-prefs-hint')
        where.set_hexpand(True)
        where.set_xalign(1.0)
        row.append(where)
        shell.append(row)
        dialog.set_child(shell)
        dialog.present()

    def _on_toggle_meter(self, _button=None):
        self._host.toggle_meter()

    def _memory_now(self):
        """The sentence under the buttons while the page opens: lets the user SEE the numbers without a performance log."""
        report = getattr(self._host, 'memory_report', None)
        try:
            return report() if report else ''
        except Exception:
            return ''

    def _build_menus(self):
        box = self._new_page('menus')
        self._heading(box, 'Right-click menu', first=True)
        self._choice(box, 'menu_style', menuconfig.STYLES,
                     lambda v: {'full': 'Full: every entry', 'compact': 'Compact: essentials, the rest under “More…”',
                                'minimal': 'Minimal: essentials only'}[v], behaviour=True)
        self._switch(box, 'menu_title', 'Show the item name at the top', behaviour=True)
        self._switch(box, 'menu_icons', 'Show icons', behaviour=True)
        self._switch(box, 'menu_accels', 'Show keyboard shortcuts', behaviour=True)
        self._spin_behaviour(box, 'open_with_count', '“Open with” apps listed (0 hides them)', 0, 6, 1)
        note = Gtk.Label(label='Switch off the entries you never use. Compact keeps Open, Cut, Copy, Paste, Rename, Trash, Properties, New Folder / File and Select All on the first level.')
        note.set_xalign(0.0)
        note.set_wrap(True)
        note.add_css_class('hive-props-key')
        box.append(note)
        for title, items in menuconfig.ITEM_GROUPS:
            self._heading(box, title)
            for item_id, text in items:
                self._menu_switch(box, 'item', item_id, text)
        self._heading(box, 'Main menu (the ≡ button)')
        for title, items in menuconfig.MAIN_GROUPS:
            for item_id, text in items:
                self._menu_switch(box, 'main', item_id, text)
        self._heading(box, 'Toolbar buttons')
        for item_id, text in menuconfig.TOOLBAR_ITEMS:
            self._menu_switch(box, 'toolbar', item_id, text)
        show_all = Gtk.Button(label='Show every menu entry and button again')
        show_all.add_css_class('hive-dialog-button')
        show_all.set_halign(Gtk.Align.START)
        show_all.set_margin_top(10)
        show_all.connect('clicked', lambda _b: self._show_every_entry())
        box.append(show_all)
        self._page_keys.setdefault('menus', []).extend(['menu_hidden', 'main_menu_hidden', 'toolbar_hidden'])
        self._reset_footer(box, 'menus')

    def _menu_switch(self, box, scope, item_id, text):
        switch = Toggle(on_change=lambda t, s=scope, i=item_id: self._on_menu_toggle(s, i, t.get_active()))
        self._row(box, text, switch)
        if item_id in menuconfig.PROTECTED[scope]:
            switch.set_sensitive(False)                   # Preferences itself can never be taken out of the main menu
        self._controls[f'{scope}:{item_id}'] = (switch, 'hidden', (scope, item_id))

    def _on_menu_toggle(self, scope, item_id, shown):
        if self._loading:
            return
        menuconfig.set_hidden(self._host.options, item_id, not shown, scope)
        self._host.apply_behaviour(menuconfig.key_for(scope))

    def _build_animations(self):
        box = self._new_page('animations')
        self._heading(box, 'Overall', first=True)
        self._switch(box, 'anim_enabled', 'Use animations', behaviour=True)
        quick = Choice(['-', 'off', 'subtle', 'balanced', 'lively'], ['\u2014', 'Off', 'Subtle', 'Balanced', 'Lively'], self._on_motion_pick)
        self._row(box, 'Quick setting', quick.button, 'Sets all the switches below at once.')
        self._scale(box, 'anim_speed', 'Animation speed', 0.4, 2.5, 0.1, 1)
        self._choice(box, 'anim_style', ['smooth', 'springy', 'snappy'], behaviour=True)
        reset = Gtk.Button(label='Reset animations to defaults')
        reset.add_css_class('hive-dialog-button')
        reset.set_halign(Gtk.Align.START)
        reset.connect('clicked', self._on_motion_reset)
        box.append(reset)
        self._heading(box, 'Honeycomb view')
        self._choice(box, 'open_anim', OPEN_ANIMS)
        self._choice(box, 'folder_peek', ['off', 'peek', 'wide'], behaviour=True)
        self._choice(box, 'click_feedback', ['off', 'press', 'deep'], behaviour=True)
        self._heading(box, 'Interface')
        self._switch(box, 'anim_hover', 'Smooth hover and press feedback', behaviour=True)
        self._switch(box, 'anim_menus', 'Menus pop in', behaviour=True)
        self._choice(box, 'anim_rows', ['off', 'fade', 'stagger'], behaviour=True)
        self._switch(box, 'anim_feedback', 'Animate tabs, notices and switches', behaviour=True)
        self._switch(box, 'anim_sidebar', 'Slide the sidebars open and shut', behaviour=True)
        self._switch(box, 'anim_inspector', 'Reveal the inspector content step by step', behaviour=True)
        self._switch(box, 'anim_tabs', 'Cross-fade between tabs', behaviour=True)
        self._switch(box, 'anim_pages', 'Cross-fade between Preferences pages', behaviour=True)
        self._switch(box, 'anim_windows', 'Fade in dialogs and windows', behaviour=True)

    def _build_behaviour(self):
        box = self._new_page('behaviour')
        self._heading(box, 'Opening and deleting', first=True)
        self._choice(box, 'click_tolerance', ['system', 'relaxed', 'generous'],
                     lambda v: {'system': 'As the system says', 'relaxed': 'Relaxed', 'generous': 'Very relaxed'}[v], behaviour=True)
        self._switch(box, 'single_click', 'Open with a single click', behaviour=True)
        self._switch(box, 'confirm_delete', 'Ask before deleting permanently', behaviour=True)
        self._switch(box, 'confirm_trash', 'Ask before moving to the Trash', behaviour=True)
        self._heading(box, 'Startup')
        self._switch(box, 'restore_tabs', 'Reopen the tabs of the last session', behaviour=True)
        self._text(box, 'startup_folder', 'Always start in this folder', 'e.g. ~/Documents')
        self._heading(box, 'Terminal')
        self._text(box, 'terminal_command', 'Terminal command', 'e.g. kitty   or   gnome-terminal --working-directory={}')
        self._reset_footer(box, 'behaviour')

    def _build_plugins(self):
        from . import prefs_plugins
        prefs_plugins.build_page(self, self._new_page('plugins'))

    def _build_about(self):
        from . import prefs_about
        prefs_about.build_page(self, self._new_page('about'))

    def _build_advanced(self):
        box = self._new_page('advanced')
        self._heading(box, 'Back up and share settings', first=True)
        self._button_rows(box, [('Copy all settings as text', self._on_export_settings), ('Apply settings from clipboard', self._on_import_settings),
                                ('Save settings to file…', self._on_export_settings_file), ('Load settings from file…', self._on_import_settings_file)])
        note = Gtk.Label(label='The text holds every setting (look, menus, behaviour). Paste it on another computer, or to a friend, with “Apply settings from clipboard”.')
        note.set_xalign(0.0)
        note.set_wrap(True)
        note.add_css_class('hive-prefs-hint')
        note.set_margin_bottom(10)
        box.append(note)
        self._heading(box, 'Diagnostics')
        self._switch(box, 'perf_log', 'Record a performance log', behaviour=True)
        from .perflog import perf
        path_label = Gtk.Label(label=perf.path)
        path_label.set_xalign(0.0)
        path_label.set_wrap(True)
        path_label.add_css_class('hive-prefs-hint')
        path_label.set_margin_bottom(6)
        box.append(path_label)
        self._button_rows(box, [('Show summary', self._on_perf_show), ('Open log folder', self._on_perf_open),
                                ('Copy report', self._on_perf_copy), ('Clear log', self._on_perf_clear)], per_row=2, margin_top=4)
        self._page_keys.setdefault('advanced', []).append('perf_log')
        self._heading(box, 'Integration')
        self._switch(box, 'show_in_folder_service', 'Handle “Show in folder” requests from other apps', behaviour=True)
        self._switch(box, 'reuse_window', 'Open folders from other apps in the window that is already open', behaviour=True)
        self._heading(box, 'Start over')
        self._reset_all_button = Gtk.Button(label='Reset every setting to its default')
        self._reset_all_button.add_css_class('hive-dialog-button')
        self._reset_all_button.set_halign(Gtk.Align.START)
        self._reset_all_button.connect('clicked', self._on_reset_all)
        box.append(self._reset_all_button)

    def _build_search_page(self):
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.add_css_class('hive-prefs-scroll')
        self._results = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self._results.add_css_class('hive-props-body')
        scroller.set_child(self._results)
        self._stack.add_named(scroller, 'search')

    # ------------------------------------------------------------------ search, reset, share
    def _on_search(self, entry):
        self._ensure_all()                            # the index needs every page's rows
        text = entry.get_text().strip().lower()
        if not text:
            self.show_page(self._last_page)
            return
        child = self._results.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self._results.remove(child)
            child = following
        hits = [(page, label, line) for page, label, line in self._search_rows
                if text in label.lower() or text in self._search_hints.get(id(line), '') or text in PAGE_TITLES.get(page, '').lower()][:40]
        title = Gtk.Label(label=('%d settings found' % len(hits)) if hits else 'Nothing matches “%s”' % entry.get_text().strip())
        title.set_xalign(0.0)
        title.add_css_class('hive-props-title')
        self._results.append(title)
        for page, label, line in hits:
            result = ClickBox(on_click=lambda _b, p=page, w=line: self._jump(p, w))
            result.add_css_class('hive-prefs-result')
            name = Gtk.Label(label=label)
            name.set_xalign(0.0)
            name.set_hexpand(True)
            name.set_wrap(True)
            where = Gtk.Label(label=PAGE_TITLES.get(page, page))
            where.add_css_class('hive-props-key')
            result.append(name)
            result.append(where)
            self._results.append(result)
        self._stack.set_visible_child_name('search')
        for button in self._tabs.values():
            button.remove_css_class('on')

    def _jump(self, page, line):
        self._search.set_text('')
        self.show_page(page)
        line.add_css_class('hive-pref-hit')
        GLib.timeout_add(2200, lambda: (line.remove_css_class('hive-pref-hit'), GLib.SOURCE_REMOVE)[1])
        GLib.idle_add(self._scroll_to, page, line)

    def _scroll_to(self, page, line):
        try:
            scroller = self._stack.get_child_by_name(page)
            ok, bounds = line.compute_bounds(self._pages[page])
            if ok:
                scroller.get_vadjustment().set_value(max(0.0, bounds.get_y() - 60))
        except Exception:
            pass
        return GLib.SOURCE_REMOVE

    def _reset_footer(self, box, page):
        button = Gtk.Button(label='Reset this page to defaults')
        button.add_css_class('hive-dialog-button')
        button.set_halign(Gtk.Align.START)
        button.set_margin_top(16)
        button.connect('clicked', lambda _b, p=page: self._reset_keys(self._page_keys.get(p, [])))
        box.append(button)

    def _show_every_entry(self):
        options = self._host.options
        for key in ('menu_hidden', 'main_menu_hidden', 'toolbar_hidden'):
            options[key] = ''
            self._host.apply_behaviour(key)
        self.sync()
        self._tell('Every menu entry and button is shown')

    def _reset_keys(self, keys):
        """Put these options back to their defaults and apply them (look keys in one go, behaviour keys one by one)."""
        options = self._host.options
        keys = [k for k in dict.fromkeys(keys) if k in DEFAULT_OPTIONS]
        for key in keys:
            options[key] = DEFAULT_OPTIONS[key]
        if any(k in LOOK_KEYS for k in keys):
            self._host.apply_look()
        for key in keys:
            if key not in LOOK_KEYS:
                self._host.apply_behaviour(key)
        self.sync()
        self._tell('Settings reset')

    def _on_reset_all(self, button):
        if not self._reset_armed:                       # two clicks: nothing is lost by a stray one
            self._reset_armed = True
            button.set_label('Click again to reset everything')
            GLib.timeout_add(4000, self._disarm_reset)
            return
        self._disarm_reset()
        self._reset_keys(list(DEFAULT_OPTIONS))

    def _disarm_reset(self):
        if self._reset_all_button is None:            # the window was closed in the meantime
            return GLib.SOURCE_REMOVE
        self._reset_armed = False
        self._reset_all_button.set_label('Reset every setting to its default')
        return GLib.SOURCE_REMOVE

    def _on_perf_open(self, _button):
        import os
        from .perflog import perf
        from . import fs
        folder = os.path.dirname(perf.path)
        os.makedirs(folder, exist_ok=True)
        perf.flush(summary=True)
        pane = getattr(self._host, 'active', None)
        if pane is not None:                           # show it in THIS window (the default folder handler may be Hive Manager
            pane.navigate(folder)                      # itself, and a second process would write into the same log)
            self._host.present()
            return
        ok, error = fs.open_path(folder)
        if not ok:
            self._tell(error, True)

    def _on_perf_copy(self, _button):
        from .perflog import perf
        try:
            perf.flush(summary=True)
            Gdk.Display.get_default().get_clipboard().set_content(Gdk.ContentProvider.new_for_value(perf.report()))
            self._tell('Performance report copied' if perf.enabled else 'Report copied (the log is off, so it may be empty)')
        except Exception as exc:
            self._tell('Could not copy the report' + f' ({exc})', True)

    def _on_perf_show(self, _button):
        """A plain-language summary of the session in a small window (what the numbers mean, no log reading needed)."""
        from . import resources
        from .perflog import perf
        text = ['Resource profile: ' + resources.describe(self._host.options), '']
        digest = perf.digest() if perf.enabled else []
        text += digest if digest else ['The performance log is off or has no data yet. Turn it on, use the app for a few minutes, then open this again.']
        window = Gtk.Window(title='Performance summary', transient_for=self, modal=False)
        window.set_default_size(560, 320)
        label = Gtk.Label(label='\n'.join(text))
        label.set_wrap(True)
        label.set_xalign(0.0)
        label.set_yalign(0.0)
        label.set_margin_top(16)
        label.set_margin_bottom(16)
        label.set_margin_start(16)
        label.set_margin_end(16)
        window.set_child(label)
        window.present()

    # ---- look / settings as files
    def _save_text_file(self, title, name, text, done_message):
        try:
            dialog = Gtk.FileDialog()
            dialog.set_title(title)
            dialog.set_initial_name(name)
        except Exception as exc:                      # GTK older than 4.10: no file dialog
            self._tell('Saving to a file needs GTK 4.10 or newer; use the clipboard buttons instead' + f' ({exc})', True)
            return

        def finished(source, result):
            try:
                gfile = source.save_finish(result)
            except GLib.Error:
                return                                # cancelled
            try:
                gfile.replace_contents(text.encode('utf-8'), None, False, Gio.FileCreateFlags.NONE, None)
                self._tell(done_message % (gfile.get_basename() or ''))
            except GLib.Error as exc:
                self._tell('Could not write the file' + f' ({exc.message})', True)
        dialog.save(self, None, finished)

    def _load_text_file(self, title, handler):
        try:
            dialog = Gtk.FileDialog()
            dialog.set_title(title)
        except Exception as exc:
            self._tell('Loading from a file needs GTK 4.10 or newer; use the clipboard buttons instead' + f' ({exc})', True)
            return

        def finished(source, result):
            try:
                gfile = source.open_finish(result)
                ok, data, _etag = gfile.load_contents(None)
            except GLib.Error:
                return
            handler(data[:1048576].decode('utf-8', 'replace') if ok else '')
        dialog.open(self, None, finished)

    def _on_export_look_file(self, _button):
        self._save_text_file('Save look', 'hive-manager-look.json', export_look(self._host.options), 'Look saved to %s')

    def _on_import_look_file(self, _button):
        def apply(text):
            try:
                name, look = import_look(text)
            except ValueError:
                self._tell('That file is not a Hive Manager look', True)
                return
            self._host.custom_presets[name] = look
            self._host.apply_preset('custom:' + name)
            self.sync()
            self._tell('Look imported as the preset "%s"' % name)
        self._load_text_file('Load look', apply)

    def _on_export_settings_file(self, _button):
        self._save_text_file('Save settings', 'hive-manager-settings.json', export_settings(self._host.options), 'Settings saved to %s')

    def _on_import_settings_file(self, _button):
        def apply(text):
            try:
                clean = import_settings(text)
            except ValueError:
                self._tell('That file does not hold Hive Manager settings', True)
                return
            self._apply_imported_settings(clean)
        self._load_text_file('Load settings', apply)

    def _on_perf_clear(self, _button):
        from .perflog import perf
        perf.clear()
        self._tell('Performance log cleared')

    def _on_export_settings(self, _button):
        try:
            Gdk.Display.get_default().get_clipboard().set_content(Gdk.ContentProvider.new_for_value(export_settings(self._host.options)))
            self._tell('Settings copied: paste them anywhere to keep or share them')
        except Exception as exc:
            self._tell('Could not copy the settings' + f' ({exc})', True)

    def _on_import_settings(self, _button):
        try:
            Gdk.Display.get_default().get_clipboard().read_text_async(None, self._settings_from_clipboard)
        except Exception as exc:
            self._tell('Could not read the clipboard' + f' ({exc})', True)

    def _settings_from_clipboard(self, clipboard, result):
        try:
            clean = import_settings(clipboard.read_text_finish(result))
        except ValueError:
            self._tell('The clipboard does not hold Hive Manager settings', True)
            return
        except Exception as exc:
            self._tell('Could not read the clipboard' + f' ({exc})', True)
            return
        self._apply_imported_settings(clean)

    def _apply_imported_settings(self, clean):
        self._host.options.update(clean)
        self._host.apply_look()
        for key in clean:
            if key not in LOOK_KEYS:
                self._host.apply_behaviour(key)
        self.sync()
        self._tell('Settings applied')

    # ------------------------------------------------------------------ builders
    @staticmethod
    def _heading(box, text, first=False):
        """Start a titled card (all rows appended to the page afterwards land inside it)."""
        if isinstance(box, PageBox):
            box.open_section(text, first)
            return
        label = Gtk.Label(label=text)
        label.set_xalign(0.0)
        label.set_margin_top(0 if first else 14)
        label.add_css_class('hive-props-title')
        box.append(label)

    def _row(self, box, text, widget, hint=''):
        line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        line.add_css_class('hive-prefs-row')
        words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        words.set_hexpand(True)
        words.set_valign(Gtk.Align.CENTER)
        label = Gtk.Label(label=text)
        label.set_xalign(0.0)
        label.set_wrap(True)
        label.add_css_class('hive-props-value')
        words.append(label)
        if hint:
            note = Gtk.Label(label=hint)
            note.set_xalign(0.0)
            note.set_wrap(True)
            note.add_css_class('hive-prefs-hint')
            words.append(note)
        line.append(words)
        widget.set_halign(Gtk.Align.END)
        widget.set_valign(Gtk.Align.CENTER)             # a stretched switch / slider drew only its knob on some themes
        line.append(widget)
        box.append(line)
        self._search_rows.append((self._page, text, line))
        if hint:
            self._search_hints[id(line)] = hint.lower()
        return line

    def _track(self, key):
        self._page_keys.setdefault(self._page, []).append(key)

    def _choice(self, box, key, values, title=None, behaviour=False):
        names = [title(v) if title else v.replace('-', ' ') for v in values]
        choice = Choice(values, names, lambda value, k=key, b=behaviour: self._on_value(k, value, b))
        self._row(box, LABELS.get(key, key), choice.button, HINTS.get(key, ''))
        self._track(key)
        self._controls[key] = (choice, 'choice', values)

    def _switch(self, box, key, text, behaviour=False):
        switch = Toggle(on_change=lambda t, k=key, b=behaviour: self._on_value(k, t.get_active(), b))
        self._row(box, text, switch, HINTS.get(key, ''))
        accessibility.describe(switch, text)
        self._track(key)
        self._controls[key] = (switch, 'switch', None)

    def _scale(self, box, key, text, low, high, step, digits=2):
        scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, low, high, step)
        scale.set_size_request(220, -1)
        scale.add_css_class('hive-scale')
        scale.set_draw_value(True)
        scale.set_value_pos(Gtk.PositionType.RIGHT)     # the number sat above the slider and pushed the row out of line
        scale.set_digits(digits)
        scale.connect('value-changed', lambda s, k=key, d=digits: self._on_scale(k, round(s.get_value(), d) if d else int(round(s.get_value()))))
        self._row(box, text, scale, HINTS.get(key, ''))
        self._track(key)
        self._controls[key] = (scale, 'scale', None)

    def _text(self, box, key, text, placeholder=''):
        entry = Gtk.Entry()
        entry.set_placeholder_text(placeholder)
        entry.set_width_chars(26)
        entry.add_css_class('hive-rename-entry')
        entry.connect('changed', lambda e, k=key: self._on_value(k, e.get_text().strip(), True))
        self._row(box, text, entry, HINTS.get(key, ''))
        self._track(key)
        self._controls[key] = (entry, 'text', None)

    def _spin_behaviour(self, box, key, text, low, high, step):
        spin = Gtk.SpinButton.new_with_range(low, high, step)
        spin.connect('value-changed', lambda s, k=key: self._on_value(k, int(s.get_value()), True))
        self._row(box, text, spin, HINTS.get(key, ''))
        self._track(key)
        self._controls[key] = (spin, 'spin', None)

    def _spin(self, box, key, text, low, high):
        spin = Gtk.SpinButton.new_with_range(low, high, 1)
        spin.connect('value-changed', lambda s, k=key: self._on_value(k, int(s.get_value()), False))
        self._row(box, text, spin, HINTS.get(key, ''))
        self._track(key)
        self._controls[key] = (spin, 'spin', None)

    # ------------------------------------------------------------------ syncing
    def sync(self):
        """Set every control from the host's options (without triggering changes)."""
        self._loading = True
        options = self._host.options
        labels = preset_labels(self._host.custom_presets)
        self._preset_ids = [pid for pid, _label in labels]
        self._preset.values = list(self._preset_ids)
        self._preset.labels = [label for _pid, label in labels]
        if self._host.preset_id in self._preset_ids:
            self._preset.set(self._host.preset_id)
        for key, (widget, kind, _values) in self._controls.items():
            if kind == 'hidden':
                widget.set_active(not menuconfig.is_hidden(options, _values[1], _values[0]))
                continue
            value = options.get(key)
            if kind == 'choice':
                widget.set(value)
            elif kind == 'switch':
                widget.set_active(bool(value))
            elif kind == 'scale':
                widget.set_value(float(value))
            elif kind == 'spin':
                widget.set_value(int(value))
            elif kind == 'text':
                widget.set_text(value or '')
        self._sync_colors()
        self._loading = False

    def _sync_colors(self):
        palette = S.cfg.palette
        options = self._host.options
        for option, (button, status) in self._color_rows.items():
            value = options.get(option, '')
            color = S.hex_to_rgb(value) or default_color_of(option, palette)
            rgba = Gdk.RGBA()
            rgba.red, rgba.green, rgba.blue, rgba.alpha = color[0], color[1], color[2], 1.0
            button.set_rgba(rgba)
            status.set_text(value.upper() if value else 'Theme')

    # ------------------------------------------------------------------ handlers
    def _on_preset_pick(self, value):
        if self._loading:
            return
        self._host.apply_preset(value)
        self.sync()

    def _button_rows(self, box, items, per_row=2, margin_top=0):
        """Rows of at most `per_row` dialog buttons (four in one row overflowed the page)."""
        for start in range(0, len(items), per_row):
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            if margin_top and start == 0:
                row.set_margin_top(margin_top)
            for text, handler in items[start:start + per_row]:
                button = Gtk.Button(label=text)
                button.add_css_class('hive-dialog-button')
                button.connect('clicked', handler)
                row.append(button)
            box.append(row)

    def _tell(self, text, error=False):
        flash = getattr(self._host, 'flash_error' if error else 'flash', None)
        if flash:
            flash(text)

    def _on_export_look(self, _button):
        try:
            from gi.repository import Gdk
            Gdk.Display.get_default().get_clipboard().set_content(
                Gdk.ContentProvider.new_for_value(export_look(self._host.options)))
            self._tell('Look copied: paste it anywhere to share it')
        except Exception as exc:
            self._tell('Could not copy the look' + f' ({exc})', True)

    def _on_import_look(self, _button):
        try:
            from gi.repository import Gdk
            Gdk.Display.get_default().get_clipboard().read_text_async(None, self._look_from_clipboard)
        except Exception as exc:
            self._tell('Could not read the clipboard' + f' ({exc})', True)

    def _look_from_clipboard(self, clipboard, result):
        try:
            name, look = import_look(clipboard.read_text_finish(result))
        except ValueError:
            self._tell('The clipboard does not hold a Hive Manager look', True)
            return
        except Exception as exc:
            self._tell('Could not read the clipboard' + f' ({exc})', True)
            return
        self._host.custom_presets[name] = look
        self._host.apply_preset('custom:' + name)
        self.sync()
        self._tell('Look imported as the preset "%s"' % name)

    def apply_motion(self, values):
        """Apply a dict of animation options at once (quick settings / reset) and refresh the controls."""
        self._host.options.update(values)
        self._host.apply_behaviour('anim_enabled')
        self._host.apply_look()
        self.sync()

    def _on_motion_pick(self, value):
        if self._loading or value == '-':
            return
        from . import animations
        self.apply_motion(animations.motion_values(value))

    def _on_motion_reset(self, _button):
        from . import animations
        self.apply_motion(animations.motion_defaults())

    def _on_save_preset(self, _button):
        name = self._preset_name.get_text().strip()
        if not name:
            return
        self._host.custom_presets[name] = look_of(self._host.options)
        self._host.preset_id = 'custom:' + name
        self._host.save_config()
        self._preset_name.set_text('')
        self.sync()

    def _on_value(self, key, value, behaviour):
        if self._loading or self._host.options.get(key) == value:
            return
        self._host.options[key] = value
        if behaviour:
            self._host.apply_behaviour(key)
        else:
            self._host.apply_look()

    def _on_scale(self, key, value):
        if self._loading or self._host.options.get(key) == value:
            return
        self._host.options[key] = value
        self._schedule_look()

    def _on_color(self, option, button):
        if self._loading:
            return
        rgba = button.get_rgba()
        value = rgb_to_hex(rgba.red, rgba.green, rgba.blue)
        options = self._host.options
        if options.get(option) == value:
            return
        options[option] = value
        extra = next((row[3] for row in COLOR_ROWS if row[0] == option), None)
        if extra:
            options[extra[0]] = extra[1]
        self._color_rows[option][1].set_text(value.upper())
        self._host.apply_look()

    def _reset_color(self, option):
        options = self._host.options
        options[option] = ''
        extra = next((row[3] for row in COLOR_ROWS if row[0] == option), None)
        if extra and options.get(extra[0]) == extra[1]:
            options[extra[0]] = extra[2]
        self._host.apply_look()
        self.sync()

    def _reset_all_colors(self):
        for option, _title, _hint, _extra in COLOR_ROWS:
            self._host.options[option] = ''
        self._host.options['border_mode'] = 'kind'
        self._host.options['icon_tint'] = 'original'
        self._host.apply_look()
        self.sync()
