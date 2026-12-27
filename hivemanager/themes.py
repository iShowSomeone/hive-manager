# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Pure data, ported from the Hive Launcher's options.js (themes + the tile-look lists that Hive Manager keeps).
# backdrop = colour behind the lattice (0-255); dark = False switches captions to dark text.

THEMES = {
    'tokyo': {'name': 'Tokyo Night', 'accent': '#7aa2f7', 'accentFg': '#11131c', 'surface': '#1a1b26', 'fg': '#e6e9f5', 'backdrop': [8, 10, 18]},
    'honey': {'name': 'Honey', 'accent': '#f5b301', 'accentFg': '#1a1200', 'surface': '#261d08', 'fg': '#fff4d6', 'backdrop': [16, 11, 2]},
    'catppuccin': {'name': 'Catppuccin Mocha', 'accent': '#cba6f7', 'accentFg': '#1e1e2e', 'surface': '#1e1e2e', 'fg': '#cdd6f4', 'backdrop': [17, 17, 27]},
    'nord': {'name': 'Nord', 'accent': '#88c0d0', 'accentFg': '#2e3440', 'surface': '#2e3440', 'fg': '#eceff4', 'backdrop': [20, 24, 32]},
    'gruvbox': {'name': 'Gruvbox', 'accent': '#d79921', 'accentFg': '#1d2021', 'surface': '#282828', 'fg': '#ebdbb2', 'backdrop': [20, 18, 14]},
    'rose': {'name': 'Rosé Pine', 'accent': '#ebbcba', 'accentFg': '#191724', 'surface': '#1f1d2e', 'fg': '#e0def4', 'backdrop': [14, 12, 24]},
    'emerald': {'name': 'Emerald', 'accent': '#34d399', 'accentFg': '#052018', 'surface': '#0f1f1a', 'fg': '#e6fff5', 'backdrop': [4, 14, 10]},
    'mono': {'name': 'Monochrome', 'accent': '#e8e8e8', 'accentFg': '#101010', 'surface': '#141414', 'fg': '#ffffff', 'backdrop': [0, 0, 0]},
    'light': {'name': 'Daylight', 'accent': '#3584e4', 'accentFg': '#ffffff', 'surface': '#ffffff', 'fg': '#1f2430', 'backdrop': [236, 239, 246], 'dark': False},
}

SHAPES = ['hexagon', 'circle', 'rounded', 'squircle', 'diamond', 'octagon']
LAYOUTS = ['honeycomb', 'grid']
TILE_STYLES = ['gradient', 'solid', 'glass', 'neon', 'soft', 'holo', 'outline', 'accent', 'brackets']
HOVER_EFFECTS = ['glow', 'fill', 'shine', 'invert', 'none']
BORDER_STYLES = ['solid', 'dashed', 'dotted', 'double']
# 'kind' = the tile's file-type colour (Hive Manager's default), 'accent' = the theme accent, 'rainbow' = by position
BORDER_MODES = ['kind', 'accent', 'rainbow', 'custom']
BACKDROP_PATTERNS = ['none', 'grid-paper', 'scanlines', 'dots']
OPEN_ANIMS = ['pop', 'fade', 'spin', 'rise', 'zoom']
LABEL_FONTS = ['default', 'monospace', 'serif']
LABEL_CASES = ['normal', 'upper', 'lower']
ICON_TINTS = ['original', 'accent', 'custom']
CENTER_STYLES = ['filled', 'outline']
SEARCH_STYLES = ['pill', 'square']
KIND_COLOR_MODES = ['full', 'subtle', 'off']
SORT_KEYS = ['name', 'size', 'date', 'type']
RENDERERS = ['gpu', 'cairo']
TREE_FORMATS = ['ascii', 'markdown', 'json', 'paths']
VIEW_MODES = ['list', 'grid', 'columns', 'hive']
DENSITIES = ['tiny', 'compact', 'snug', 'comfortable', 'roomy', 'spacious', 'large', 'huge']
# (row height, icon size) in pixels for the list view; the same height also scales the toolbar, sidebar, tabs, buttons and column heads
DENSITY = {'tiny': (24, 16), 'compact': (28, 16), 'snug': (32, 18), 'comfortable': (36, 20), 'roomy': (40, 22), 'spacious': (44, 24),
           'large': (50, 26), 'huge': (56, 28)}
# ui_padding: inner spacing of bars, rows, menus, cards and dialogs (multiplies the stylesheet's padding values)
PADDINGS = ['none', 'tight', 'snug', 'normal', 'roomy', 'airy', 'extra']
PADDING = {'none': 0.25, 'tight': 0.5, 'snug': 0.75, 'normal': 1.0, 'roomy': 1.3, 'airy': 1.6, 'extra': 2.0}

# Defaults follow the launcher's default preset (PRESET_BASE) except where a file manager needs something else
# (readable captions on the small outer tiles -> higher min_scale; a slightly smaller tile so more files fit).
# LOOK_KEYS are what a preset controls; the rest are behaviour settings that presets never touch.
from .menuconfig import SLIM_MAIN_HIDDEN  # noqa: E402

DEFAULT_OPTIONS = {
    # ---- look (presets)
    'theme': 'honey', 'accent_color': '', 'shape': 'hexagon', 'layout': 'honeycomb',
    'tile_size': 0.9, 'gap': 5.0, 'icon_scale': 1.0, 'min_scale': 0.5, 'zoom': 1.0,
    'tile_style': 'gradient', 'tile_opacity': 0.85, 'tile_color': '', 'sheen': True,
    'hover_effect': 'glow', 'hover_scale': 1.16, 'corner': 0.42,
    'border_width': 2.0, 'border_style': 'solid', 'border_mode': 'kind', 'border_color': '', 'border_opacity': 0.45,
    'shadow': 0.0, 'vignette': True, 'backdrop_color': '',
    'pattern': 'none', 'pattern_opacity': 0.12, 'pattern_spacing': 24.0,
    'open_anim': 'pop', 'anim_speed': 1.0,
    'anim_enabled': True, 'anim_menus': True, 'anim_hover': True, 'anim_sidebar': True, 'anim_rows': 'stagger', 'anim_pages': True,
    'anim_windows': True, 'anim_inspector': True, 'anim_tabs': True, 'anim_style': 'smooth', 'anim_feedback': True, 'folder_peek': 'peek', 'click_feedback': 'press',
    'label_size': 1.0, 'label_font': 'default', 'label_case': 'normal', 'label_glow': 0.0, 'caption_lines': 2,
    'icon_tint': 'original', 'icon_tint_color': '', 'icon_tint_strength': 1.0,
    'center_style': 'filled', 'search_style': 'pill', 'search_prompt': 'none',
    'show_empty': True, 'kind_colors': 'full',
    # interface colours / shape (all '' = taken from the theme)
    'text_color': '', 'surface_color': '', 'sidebar_color': '', 'toolbar_color': '', 'status_color': '', 'list_color': '', 'inspector_color': '',
    'menu_color': '', 'selection_color': '', 'hover_color': '', 'line_color': '', 'muted_color': '', 'ui_radius': 10, 'ui_font_size': 14, 'ui_density': 'snug', 'ui_padding': 'snug', 'gpu_skip_software': True,
    # ---- behaviour (never changed by a preset)
    'show_hidden': False, 'sort_key': 'name', 'sort_desc': False, 'folders_first': True,
    'perf_log': False, 'flatpak_cloud_host': False, 'thumb_exif': True, 'icon_fallback': 'auto', 'file_icons': 'hive', 'grid_zoom': 'medium', 'miller_width': 240, 'search_scope': 'folder', 'list_icon_size': 'auto', 'grid_caption': 'none', 'remember_folder_view': False, 'grid_spacing': 'normal', 'grid_name_lines': 'auto', 'grid_thumbnails': True, 'miller_folder_column': True, 'miller_chevrons': True, 'search_max_results': 10000, 'resource_profile': 'auto', 'show_in_folder_service': False, 'reuse_window': True, 'click_tolerance': 'relaxed', 'fkey_bar': False, 'tree_gitignore': 'dim', 'thumb_external': 'off', 'thumb_decoder': 'auto', 'thumb_workers': 'auto', 'thumb_low_priority': True, 'folder_stats': 'balanced', 'surface_mode': 'solid', 'surface_opacity': 0.7, 'surface_gradient': 'vertical', 'surface_gradient_color': '', 'menu_opacity': 1.0, 'bars_opacity': 1.0,
    'window_border': 'none', 'archive_open': 'auto', 'menu_style': 'full', 'menu_hidden': '', 'main_menu_hidden': ','.join(sorted(SLIM_MAIN_HIDDEN)), 'menu_slim_v1': True, 'thumbnails': True, 'cloud_thumbnails': 'never', 'cloud_previews': 'never', 'cloud_folder_info': False, 'cloud_search': 'folder', 'cloud_warm': True, 'cloud_meta_cache': '100', 'memory_trace': False, 'gsk_renderer': 'auto', 'cloud_file_cache': '1024', 'cloud_open_mode': 'smart', 'cloud_file_cache_clear_on_quit': False, 'thumb_ram': 'profile', 'thumb_disk': 'full', 'memory_auto_release': True, 'menu_icons': True, 'menu_accels': True, 'menu_title': True, 'open_with_count': 3, 'size_units': 'decimal', 'date_style': 'friendly', 'confirm_trash': False, 'new_folder_name': 'New Folder', 'new_file_name': 'New File', 'rename_select': 'name', 'tab_bar': 'auto', 'show_statusbar': True, 'startup_folder': '', 'toolbar_hidden': '', 'confirm_delete': True, 'single_click': False, 'renderer': 'gpu',
    'sidebar_open': True, 'sidebar_width': 350, 'sidebar_fixed': True, 'view_mode': 'list', 'places_open': True, 'restore_tabs': True, 'follow_system': False, 'theme_dark': 'tokyo', 'theme_light': 'light', 'col_w_size': 92, 'col_w_date': 150, 'col_w_type': 160, 'col_w_perm': 100, 'col_w_owner': 110, 'remember_folder_sort': True, 'col_size': True, 'col_modified': True, 'col_type': True, 'col_permissions': False, 'col_owner': False, 'terminal_command': '', 'tree_format': 'ascii', 'tree_depth': 4, 'tree_hidden': False, 'tree_skip_junk': True,
}
BEHAVIOUR_KEYS = ('click_tolerance', 'reuse_window', 'archive_open', 'thumbnails', 'cloud_thumbnails', 'cloud_previews', 'cloud_folder_info', 'cloud_search', 'cloud_warm', 'cloud_meta_cache', 'memory_trace', 'cloud_file_cache', 'cloud_open_mode', 'cloud_file_cache_clear_on_quit', 'thumb_ram', 'thumb_disk', 'memory_auto_release', 'anim_enabled', 'anim_menus', 'anim_hover', 'anim_sidebar', 'anim_rows', 'anim_pages', 'anim_windows', 'anim_inspector',
                  'anim_tabs', 'anim_style', 'anim_feedback', 'folder_peek', 'click_feedback', 'view_mode', 'places_open', 'restore_tabs', 'follow_system', 'theme_dark', 'theme_light', 'col_w_size', 'col_w_date', 'col_w_type', 'col_w_perm', 'col_w_owner', 'remember_folder_sort', 'col_size', 'col_modified', 'col_type', 'col_permissions', 'col_owner', 'terminal_command', 'show_hidden', 'sort_key', 'sort_desc', 'folders_first', 'confirm_delete', 'single_click', 'renderer',
                  'sidebar_open', 'sidebar_width', 'sidebar_fixed', 'surface_mode', 'surface_opacity', 'surface_gradient', 'surface_gradient_color', 'menu_opacity', 'bars_opacity', 'window_border', 'flatpak_cloud_host', 'perf_log', 'thumb_exif', 'icon_fallback', 'file_icons', 'grid_zoom', 'miller_width', 'search_scope', 'list_icon_size', 'grid_caption', 'remember_folder_view', 'grid_spacing', 'grid_name_lines', 'grid_thumbnails', 'miller_folder_column', 'miller_chevrons', 'search_max_results', 'resource_profile', 'show_in_folder_service', 'fkey_bar', 'tree_gitignore', 'thumb_external', 'thumb_decoder', 'thumb_workers', 'thumb_low_priority', 'folder_stats', 'menu_style', 'menu_hidden', 'main_menu_hidden', 'menu_icons', 'menu_accels', 'menu_title', 'open_with_count', 'size_units', 'date_style', 'confirm_trash', 'new_folder_name', 'new_file_name', 'rename_select', 'tab_bar', 'show_statusbar', 'startup_folder', 'toolbar_hidden', 'tree_format', 'tree_depth', 'tree_hidden', 'tree_skip_junk')
LOOK_KEYS = tuple(k for k in DEFAULT_OPTIONS if k not in BEHAVIOUR_KEYS)
