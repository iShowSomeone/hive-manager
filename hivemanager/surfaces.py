# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Window surfaces: how opaque / translucent the app's own panels are, and how it coexists with the user's GTK theme.
#
#   solid  (default)  every panel opaque; our stylesheet is loaded ABOVE the user's gtk.css so a custom theme can not
#                     make parts of the window see-through or add gradients / glows (GTK_PRIORITY_USER is 800).
#   glass             every panel (window, bars, sidebars, menus, dialogs, honeycomb backdrop) translucent by the same
#                     "surface opacity", so the whole window is evenly see-through (blurred by the compositor if it blurs).
#   theme             the app paints no backgrounds at all and its stylesheet stays below the user's theme: the user's
#                     gtk.css (e.g. a glass theme) decides how every panel looks.
#
#   gradient          opaque like solid, but the window paints a smooth two-colour gradient behind the file area (lists, grids,
#                     the honeycomb backdrop) instead of one flat colour; direction and second colour are options.
#
# On top of the mode: `menu_opacity` (menus, pop-overs) and `bars_opacity` (sidebar, toolbar, status bar) can make just those
# parts translucent in solid / gradient mode, and `window_border` outlines the window.
#
# Pure logic, no GTK: app.build_css() and shapes.configure() read these numbers.

MODES = ['solid', 'glass', 'theme', 'gradient']
GRADIENT_DIRECTIONS = ['vertical', 'diagonal', 'horizontal', 'radial']
WINDOW_BORDERS = ['none', 'thin', 'accent']
PRIORITY_THEME = 600          # Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION: the user's gtk.css (800) wins
PRIORITY_FORCE = 900          # above Gtk.STYLE_PROVIDER_PRIORITY_USER


def mode(options):
    value = (options or {}).get('surface_mode', 'solid')
    return value if value in MODES else 'solid'


def opacity(options):
    try:
        return max(0.2, min(1.0, float((options or {}).get('surface_opacity', 0.7))))
    except (TypeError, ValueError):
        return 0.7


def priority(options):
    return PRIORITY_THEME if mode(options) == 'theme' else PRIORITY_FORCE


def _unit(options, key, default):
    try:
        return max(0.4, min(1.0, float((options or {}).get(key, default))))
    except (TypeError, ValueError):
        return default


def alphas(options):
    """Alpha (0..1) per kind of surface.
    window: the toplevel and its content box; inner: panes / lists painted on top of the window (transparent in glass,
    so layers do not pile up); side: bars and sidebars; panel: cards and the inspector; menu: popovers and menus
    (a little more opaque so text stays readable); backdrop: the honeycomb canvas background."""
    chosen = mode(options)
    if chosen in ('solid', 'gradient'):
        bars, menus = _unit(options, 'bars_opacity', 1.0), _unit(options, 'menu_opacity', 1.0)
        inner = 0.0 if chosen == 'gradient' else 1.0           # the gradient shows through the file area
        return {'window': 1.0, 'inner': inner, 'side': bars, 'panel': bars, 'menu': menus, 'backdrop': inner}
    if chosen == 'theme':
        return {'window': 0.0, 'inner': 0.0, 'side': 0.0, 'panel': 0.0, 'menu': 0.0, 'backdrop': 0.0}
    a = opacity(options)
    return {'window': a, 'inner': 0.0, 'side': min(1.0, a * 1.1), 'panel': min(1.0, a + 0.05), 'menu': min(1.0, a + 0.25), 'backdrop': 0.0}


def gradient_css(palette, options):
    """Extra stylesheet for the gradient surface and the window border (appended after the guard rules, so it wins)."""
    from . import shapes as S
    options = options or {}
    parts = []
    if mode(options) == 'gradient':
        bg, accent = palette['backdrop'], palette['accent']
        second = S.hex_to_rgb(options.get('surface_gradient_color', '') or '') or S.mix(bg, accent, 0.22)
        first, last = S.css_rgba(bg), S.css_rgba(second)
        direction = options.get('surface_gradient', 'vertical')
        if direction == 'radial':
            image = f'radial-gradient(circle at 50% 0%, {last}, {first} 75%)'
        else:
            angle = {'vertical': 'to bottom', 'horizontal': 'to right', 'diagonal': 'to bottom right'}.get(direction, 'to bottom')
            image = f'linear-gradient({angle}, {first}, {last})'
        parts.append(f'window.hive-window, window.hive-window.background, .hive-root {{ background-color: {first}; background-image: {image}; }}')
    border = options.get('window_border', 'none')
    if border in ('thin', 'accent') and mode(options) != 'theme':
        color = S.css_rgba(palette['accent']) if border == 'accent' else S.css_rgba(palette['fg'], 0.25)
        parts.append(f'window.hive-window.background {{ border: 1px solid {color}; }}')
    return '\n'.join(parts)


# Stops the user's theme from adding gradients, glows and inset shadows to our own widgets (solid and glass only; in
# 'theme' mode the user's rules are exactly what is wanted).
GUARD_CSS = '''
window.hive-window, window.hive-window.background, window.hive-window.csd, window.hive-window decoration,
window.hive-props, window.hive-props.background, window.hive-prefs, window.hive-prefs.background,
.hive-root, .hive-pane, .hive-side, .hive-topbar, .hive-tabbar, .hive-statusbar, .hive-prefs-nav,
headerbar.hive-topbar, headerbar.hive-prefs-bar, headerbar.hive-dlgbar { background-image: none; box-shadow: none; border-image: none; }
popover.hive-menu > contents, popover.hive-menu.background > contents { background-image: none; }
popover.hive-menu > arrow, popover.hive-menu.background > arrow { background-image: none; box-shadow: none; background-color: transparent; border-color: transparent; }
window.hive-window entry, window.hive-props entry, window.hive-prefs entry, entry.hive-rename-entry { background-image: none; box-shadow: none; }
window.hive-window scrollbar, window.hive-props scrollbar, window.hive-prefs scrollbar { background-image: none; box-shadow: none; }
window.hive-window list, window.hive-props list, window.hive-prefs list { background-image: none; box-shadow: none; }
window.hive-window toast, window.hive-props toast { background-image: none; }
'''


def guard_css(options):
    return '' if mode(options) == 'theme' else GUARD_CSS


def user_css_path():
    import os
    base = os.environ.get('XDG_CONFIG_HOME') or os.path.join(os.path.expanduser('~'), '.config')
    return os.path.join(base, 'gtk-4.0', 'gtk.css')


def user_css_present():
    """True when the user has their own GTK 4 stylesheet (a theme tweak that can reach every GTK app)."""
    import os
    try:
        return os.path.getsize(user_css_path()) > 0
    except OSError:
        return False
