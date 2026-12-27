# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Per-element interface colours. Every option is '' = "follow the theme"; a '#rrggbb' value replaces the theme's colour for ONE
# part of the interface. Pure logic, no GTK: app.build_css() merges derive() into its placeholder values, prefs.py lists ELEMENTS.
#
# option            what it paints                           CSS placeholder
# sidebar_color     the places sidebar                       $sidebar_bg   (alpha follows the 'side' surface)
# toolbar_color     header bar, toolbar and tab bar          $toolbar_bg   (alpha follows 'side')
# status_color      status bar, F-key bar, chooser bar       $status_bg    (alpha follows 'side')
# list_color        list / grid / columns / pane background  $list_bg      (alpha follows 'inner')
# inspector_color   the right-hand inspector                 $inspector_bg (alpha follows 'panel')
# menu_color        menus, popovers, tooltips                $menu_bg      (alpha follows 'menu')
# selection_color   selected rows / tiles / drop targets     $select_bg
# hover_color       hovered buttons, places, rows            $hover_bg, $hover_row
# line_color        separators and borders                   $line
# muted_color       secondary text (sizes, dates, hints)     $muted

from . import shapes as S

# option, title, what it paints
ELEMENTS = [
    ('sidebar_color', 'Sidebar', 'The places sidebar'),
    ('toolbar_color', 'Toolbar and tabs', 'Header bar, toolbar and tab bar'),
    ('status_color', 'Status bar', 'Status bar, F-key bar and file-chooser bar'),
    ('list_color', 'File area', 'Background of the list, grid and columns views'),
    ('inspector_color', 'Inspector', 'The right-hand inspector panel'),
    ('menu_color', 'Menus', 'Context menus, pop-overs and tooltips'),
    ('selection_color', 'Selection', 'Selected files and drop targets'),
    ('hover_color', 'Hover', 'Buttons, places and rows under the pointer'),
    ('line_color', 'Lines', 'Separators and borders between areas'),
    ('muted_color', 'Secondary text', 'Sizes, dates, hints and placeholders'),
]
OPTIONS = tuple(row[0] for row in ELEMENTS)


def custom(options, key):
    """The chosen colour of `key` as floats, or None while it follows the theme."""
    return S.hex_to_rgb((options or {}).get(key, '') or '')


def default_of(key, palette):
    """The colour `key` has while it follows the theme (for the swatch in Preferences)."""
    bg, surface, fg, accent = palette['backdrop'], palette['surface'], palette['fg'], palette['accent']
    return {
        'sidebar_color': S.mix(surface, bg, 0.55), 'toolbar_color': S.mix(surface, bg, 0.7), 'status_color': S.mix(surface, bg, 0.7),
        'list_color': bg, 'inspector_color': S.mix(surface, bg, 0.4), 'menu_color': S.mix(surface, bg, 0.25),
        'selection_color': accent, 'hover_color': fg, 'line_color': fg, 'muted_color': fg,
    }[key]


def derive(palette, options, alphas):
    """Placeholder values for the element colours. `alphas` = surfaces.alphas(options): glass mode keeps working because a custom
    panel colour gets the same alpha as the panel it replaces."""
    rgba = S.css_rgba
    fg, accent = palette['fg'], palette['accent']

    def panel(key, alpha):
        return rgba(custom(options, key) or default_of(key, palette), alpha)
    own_select = custom(options, 'selection_color')
    own_hover = custom(options, 'hover_color')
    own_line = custom(options, 'line_color')
    own_muted = custom(options, 'muted_color')
    return {
        'sidebar_bg': panel('sidebar_color', alphas['side']), 'toolbar_bg': panel('toolbar_color', alphas['side']),
        'status_bg': panel('status_color', alphas['side']), 'list_bg': panel('list_color', alphas['inner']),
        'inspector_bg': panel('inspector_color', alphas['panel']), 'menu_bg': panel('menu_color', alphas['menu']),
        'select_bg': rgba(own_select, 0.5) if own_select else rgba(accent, 0.35),
        'hover_bg': rgba(own_hover, 0.5) if own_hover else rgba(fg, 0.08),
        'hover_row': rgba(own_hover, 0.35) if own_hover else rgba(fg, 0.05),
        'line': rgba(own_line, 1.0) if own_line else rgba(fg, 0.08),
        'muted': rgba(own_muted, 1.0) if own_muted else rgba(fg, 0.45),
    }
