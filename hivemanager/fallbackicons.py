# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Icons that never depend on the installed icon theme. Menus, toolbars, the places sidebar and the list view used to ask the
# theme (Adwaita, Hicolor, Papirus ...) for symbolic icons; with a theme that lacks a name the slot stayed BLANK. Every icon
# name the app uses now has a small vector drawing here (16 x 16 grid, drawn with Cairo in the widget's own text colour, so
# it follows light/dark/accent like a real symbolic icon). Option `icon_fallback`:
#   auto    use the theme's icon when it has one, the drawing otherwise (default: nothing is ever blank)
#   always  always use the drawings (the same look on every system)
#   never   theme only (the old behaviour)
# File and folder icons in the list view fall back to the honeycomb glyphs (icons.py), so a file always has a picture.

import math
import weakref

import gi
gi.require_version('Gtk', '4.0')
from gi.repository import Gtk  # noqa: E402

from . import runtime  # noqa: E402

MODES = ('auto', 'always', 'never')
GRID = 16.0
LINE = 1.5
TAU = math.tau


# ============================================================================ drawing primitives (pure, cairo-agnostic)
def _path(c, points, close=False):
    c.move_to(*points[0])
    for point in points[1:]:
        c.line_to(*point)
    if close:
        c.close_path()


def _rrect(c, x, y, w, h, r=1.5):
    c.new_sub_path()
    c.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    c.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    c.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    c.arc(x + r, y + r, r, math.pi, 1.5 * math.pi)
    c.close_path()


def _circle(c, x, y, r):
    c.new_sub_path()
    c.arc(x, y, r, 0, TAU)


def _line(c, x0, y0, x1, y1):
    c.move_to(x0, y0)
    c.line_to(x1, y1)


def _stroke(c):
    c.stroke()


def _dot(c, x, y, r=0.85):
    _circle(c, x, y, r)
    c.fill()


def _star(c, filled):
    points = []
    for i in range(10):
        radius = 6.8 if i % 2 == 0 else 2.9
        angle = -math.pi / 2 + i * math.pi / 5
        points.append((8 + radius * math.cos(angle), 8.4 + radius * math.sin(angle)))
    _path(c, points, True)
    c.fill() if filled else c.stroke()


# ============================================================================ glyphs
def g_folder(c):
    _path(c, [(1.5, 13), (1.5, 3.5), (6, 3.5), (7.5, 5.2), (14.5, 5.2), (14.5, 13)], True)
    _stroke(c)


def g_folder_open(c):
    _path(c, [(1.5, 12.5), (1.5, 3.5), (6, 3.5), (7.5, 5), (12.5, 5), (12.5, 7)])
    _stroke(c)
    _path(c, [(3, 13), (5, 7.5), (15, 7.5), (13, 13)], True)
    _stroke(c)


def g_file(c):
    _path(c, [(3.5, 1.5), (10, 1.5), (13, 4.5), (13, 14.5), (3.5, 14.5)], True)
    _stroke(c)
    _path(c, [(10, 1.5), (10, 4.5), (13, 4.5)])
    _stroke(c)


def g_text(c):
    g_file(c)
    _line(c, 5.5, 8, 11, 8)
    _line(c, 5.5, 10.6, 11, 10.6)
    _stroke(c)


def g_doc_new(c):
    g_file(c)
    _line(c, 8.2, 7.2, 8.2, 12)
    _line(c, 5.8, 9.6, 10.6, 9.6)
    _stroke(c)


def g_pencil(c):
    _path(c, [(2.5, 13.5), (3.3, 10.4), (10.8, 2.9), (13.1, 5.2), (5.6, 12.7)], True)
    _stroke(c)
    _line(c, 9.2, 4.5, 11.5, 6.8)
    _stroke(c)


def g_clock(c):
    _circle(c, 8, 8, 6.3)
    _stroke(c)
    _path(c, [(8, 4.3), (8, 8), (10.6, 9.6)])
    _stroke(c)


def g_preview(c):
    _path(c, [(2.5, 8.5), (2.5, 1.5), (9, 1.5), (11.5, 4), (11.5, 6)])
    _stroke(c)
    _circle(c, 9.2, 10.2, 2.8)
    _stroke(c)
    _line(c, 11.3, 12.3, 14, 15)
    _stroke(c)


def g_copy(c):
    _rrect(c, 5.5, 5.5, 8.5, 8.8, 1.2)
    _stroke(c)
    _path(c, [(5.5, 10.5), (2.5, 10.5), (2.5, 2), (10.5, 2), (10.5, 5.5)])
    _stroke(c)


def g_cut(c):
    _circle(c, 4.5, 12, 2.1)
    _circle(c, 11.5, 12, 2.1)
    _stroke(c)
    _line(c, 5.6, 10.3, 11.6, 2)
    _line(c, 10.4, 10.3, 4.4, 2)
    _stroke(c)


def g_paste(c):
    _rrect(c, 2.5, 3, 11, 11.5, 1.5)
    _stroke(c)
    _rrect(c, 5.5, 1.5, 5, 3, 1)
    c.fill()
    _line(c, 5, 8, 11, 8)
    _line(c, 5, 10.8, 9.5, 10.8)
    _stroke(c)


def g_trash(c):
    _line(c, 2.5, 4, 13.5, 4)
    _path(c, [(6, 4), (6, 2.3), (10, 2.3), (10, 4)])
    _path(c, [(4, 4.2), (4.8, 14), (11.2, 14), (12, 4.2)])
    _line(c, 6.5, 6.5, 6.5, 11.8)
    _line(c, 9.5, 6.5, 9.5, 11.8)
    _stroke(c)


def g_undo(c):
    c.move_to(3.5, 7.5)
    c.curve_to(5, 4.3, 12.8, 3.6, 13, 11)
    _stroke(c)
    _path(c, [(3, 3.5), (3.5, 7.8), (7.8, 7.2)])
    _stroke(c)


def _mirrored(function):
    def draw(c):
        c.save()
        c.translate(GRID, 0)
        c.scale(-1, 1)
        function(c)
        c.restore()
    return draw


def g_select_all(c):
    c.set_dash([2.2, 1.6], 0)
    _rrect(c, 2.5, 2.5, 11, 11, 1.2)
    _stroke(c)
    c.set_dash([], 0)


def g_search(c):
    _circle(c, 6.8, 6.8, 4.4)
    _stroke(c)
    _line(c, 10.2, 10.2, 14, 14)
    _stroke(c)


def g_clear(c):
    _circle(c, 8, 8, 6.2)
    _stroke(c)
    _line(c, 5.8, 5.8, 10.2, 10.2)
    _line(c, 10.2, 5.8, 5.8, 10.2)
    _stroke(c)


def g_tab_new(c):
    _rrect(c, 1.5, 3.5, 13, 9.5, 1.5)
    _stroke(c)
    _line(c, 8, 6, 8, 10.6)
    _line(c, 5.7, 8.3, 10.3, 8.3)
    _stroke(c)


def g_window_new(c):
    _rrect(c, 1.5, 2.5, 13, 11, 1.5)
    _stroke(c)
    _line(c, 1.5, 5.5, 14.5, 5.5)
    _line(c, 8, 7.4, 8, 11.8)
    _line(c, 5.8, 9.6, 10.2, 9.6)
    _stroke(c)


def g_close(c):
    _line(c, 4, 4, 12, 12)
    _line(c, 12, 4, 4, 12)
    _stroke(c)


def g_minimize(c):
    _line(c, 4, 11.5, 12, 11.5)
    _stroke(c)


def g_maximize(c):
    _rrect(c, 3.5, 3.5, 9, 9, 1)
    _stroke(c)


def g_restore(c):
    _rrect(c, 3.5, 5.5, 7.5, 7.5, 1)
    _stroke(c)
    _path(c, [(6, 5.5), (6, 3.5), (12.5, 3.5), (12.5, 10), (11, 10)])
    _stroke(c)


def g_executable(c):
    _rrect(c, 2, 2.5, 12, 11, 1.5)
    _stroke(c)
    _path(c, [(6.6, 5.4), (10.8, 8), (6.6, 10.6)], True)
    c.fill()


def g_package(c):
    _path(c, [(8, 1.5), (14, 4.5), (8, 7.5), (2, 4.5)], True)
    _path(c, [(2, 4.5), (2, 11.5), (8, 14.5), (14, 11.5), (14, 4.5)])
    _line(c, 8, 7.5, 8, 14.5)
    _stroke(c)


def g_star(c):
    _star(c, False)


def g_star_filled(c):
    _star(c, True)


def g_terminal(c):
    _rrect(c, 1.5, 2.5, 13, 11, 1.5)
    _stroke(c)
    _path(c, [(4.4, 5.8), (7, 8), (4.4, 10.2)])
    _line(c, 8.6, 10.6, 11.6, 10.6)
    _stroke(c)


def g_check(c):
    _path(c, [(3, 8.6), (6.6, 12.2), (13, 4.6)])
    c.set_line_width(1.9)
    _stroke(c)
    c.set_line_width(LINE)


def g_next(c):
    _path(c, [(6, 3), (11, 8), (6, 13)])
    _stroke(c)


def g_up(c):
    _path(c, [(3, 10.5), (8, 5.5), (13, 10.5)])
    _stroke(c)


def g_eject(c):
    _path(c, [(3, 9.5), (8, 3.5), (13, 9.5)], True)
    c.fill()
    _rrect(c, 3, 11.3, 10, 2.2, 0.6)
    c.fill()


def g_link(c):
    _rrect(c, 1.5, 5.5, 7, 5, 2.5)
    _rrect(c, 7.5, 5.5, 7, 5, 2.5)
    _stroke(c)
    _line(c, 6, 8, 10, 8)
    _stroke(c)


def g_server(c):
    _rrect(c, 2, 2.5, 12, 4.5, 1.2)
    _rrect(c, 2, 9, 12, 4.5, 1.2)
    _stroke(c)
    _dot(c, 4.6, 4.75)
    _dot(c, 4.6, 11.25)


def g_network(c):
    _line(c, 8, 5.2, 4, 10.4)
    _line(c, 8, 5.2, 12, 10.4)
    _line(c, 5.6, 12.2, 10.4, 12.2)
    _stroke(c)
    for x, y in ((8, 3.6), (3.8, 12.2), (12.2, 12.2)):
        _circle(c, x, y, 2)
        c.fill()


def g_gear(c):
    for i in range(8):
        angle = i * TAU / 8
        _line(c, 8 + 4.6 * math.cos(angle), 8 + 4.6 * math.sin(angle), 8 + 6.6 * math.cos(angle), 8 + 6.6 * math.sin(angle))
    _stroke(c)
    _circle(c, 8, 8, 4.4)
    _stroke(c)
    _circle(c, 8, 8, 1.7)
    _stroke(c)


def g_tools(c):                                            # a spanner: open jaw at the top right, handle to the bottom left
    c.arc(10.6, 5.4, 3.3, -0.2, 4.9)
    _stroke(c)
    _line(c, 8.3, 7.7, 2.8, 13.2)
    c.set_line_width(2.6)
    _stroke(c)
    c.set_line_width(LINE)


def g_keyboard(c):
    _rrect(c, 1, 3.5, 14, 9, 1.5)
    _stroke(c)
    for x in (4, 6.7, 9.3, 12):
        _dot(c, x, 6.4, 0.65)
    for x in (4, 6.7, 9.3, 12):
        _dot(c, x, 8.6, 0.65)
    _line(c, 5, 10.7, 11, 10.7)
    _stroke(c)


def g_shield(c):
    c.move_to(8, 1.5)
    c.line_to(13, 3.3)
    c.line_to(13, 7.5)
    c.curve_to(13, 11, 10.5, 13.3, 8, 14.5)
    c.curve_to(5.5, 13.3, 3, 11, 3, 7.5)
    c.line_to(3, 3.3)
    c.close_path()
    _stroke(c)
    _path(c, [(5.6, 8), (7.3, 9.7), (10.4, 6.3)])
    _stroke(c)


def g_run(c):
    _circle(c, 8, 8, 6.4)
    _stroke(c)
    _path(c, [(6.6, 5.2), (11, 8), (6.6, 10.8)], True)
    c.fill()


def g_unavailable(c):
    _circle(c, 8, 8, 6)
    _stroke(c)
    _line(c, 3.8, 12.2, 12.2, 3.8)
    _stroke(c)


def g_monitor_pulse(c):
    _rrect(c, 1.5, 2.5, 13, 9, 1.2)
    _stroke(c)
    _path(c, [(3.5, 7), (6, 7), (7.3, 4.6), (9, 9.4), (10.3, 7), (12.5, 7)])
    _line(c, 8, 11.5, 8, 13.5)
    _line(c, 5.3, 13.5, 10.7, 13.5)
    _stroke(c)


def _eye(c):
    c.move_to(1.5, 8)
    c.curve_to(4, 4, 12, 4, 14.5, 8)
    c.curve_to(12, 12, 4, 12, 1.5, 8)
    _stroke(c)
    _circle(c, 8, 8, 2.1)
    _stroke(c)


def g_eye_off(c):
    _eye(c)
    _line(c, 3, 13.5, 13, 2.5)
    _stroke(c)


def g_sidebar(c):
    _rrect(c, 1.5, 2.5, 13, 11, 1.5)
    _stroke(c)
    _line(c, 6, 2.5, 6, 13.5)
    _stroke(c)


def g_list(c):
    for y in (4, 8, 12):
        _line(c, 5.5, y, 13.5, y)
    _stroke(c)
    for y in (4, 8, 12):                                   # fill() consumes the path: dots after the stroke
        _dot(c, 2.9, y, 0.95)


def g_menu(c):
    for y in (4, 8, 12):
        _line(c, 2.5, y, 13.5, y)
    _stroke(c)


def g_grid(c):
    for x in (2, 9):
        for y in (2, 9):
            _rrect(c, x, y, 5, 5, 0.9)
    _stroke(c)


def g_columns(c):
    """Miller columns: three side-by-side panes, the first two with a few rows."""
    _rrect(c, 1.5, 2.5, 13, 11, 1.4)
    _line(c, 6, 2.5, 6, 13.5)
    _line(c, 10.2, 2.5, 10.2, 13.5)
    _stroke(c)
    for y in (5.5, 8, 10.5):
        _line(c, 2.7, y, 4.8, y)
    for y in (5.5, 8):
        _line(c, 7.2, y, 9.0, y)
    _stroke(c)


def g_honeycomb(c):
    """Three touching hexagons: the honeycomb view."""
    for cx, cy in ((5.0, 5.2), (11.0, 5.2), (8.0, 10.4)):
        for i in range(6):
            angle = math.pi / 6 + i * math.pi / 3
            point = (cx + 3.0 * math.cos(angle), cy + 3.0 * math.sin(angle))
            c.move_to(*point) if i == 0 else c.line_to(*point)
        c.close_path()
    _stroke(c)


def g_refresh(c):
    c.arc(8, 8, 5.2, 0.5, 5.4)
    _stroke(c)
    _path(c, [(11.8, 1.8), (11.3, 5.2), (7.9, 4.8)])
    _stroke(c)


def g_dual(c):
    _rrect(c, 1.5, 2.5, 13, 11, 1.5)
    _stroke(c)
    _line(c, 8, 2.5, 8, 13.5)
    _stroke(c)


def g_info(c):
    _circle(c, 8, 8, 6.4)
    _stroke(c)
    _dot(c, 8, 5.1, 0.95)
    _line(c, 8, 7.4, 8, 11.5)
    _stroke(c)


def g_sort(c):
    _line(c, 2.5, 4, 13.5, 4)
    _line(c, 2.5, 8, 10, 8)
    _line(c, 2.5, 12, 6.5, 12)
    _stroke(c)


def g_bookmark(c):
    _path(c, [(4, 1.5), (12, 1.5), (12, 14.5), (8, 11), (4, 14.5)], True)
    _stroke(c)


def g_home(c):
    _path(c, [(1.5, 8), (8, 2.4), (14.5, 8)])
    _path(c, [(3.5, 6.8), (3.5, 13.5), (12.5, 13.5), (12.5, 6.8)])
    _path(c, [(6.5, 13.5), (6.5, 9.6), (9.5, 9.6), (9.5, 13.5)])
    _stroke(c)


def g_desktop(c):
    _rrect(c, 1.5, 2.5, 13, 8.6, 1.2)
    _stroke(c)
    _line(c, 8, 11.2, 8, 13.5)
    _line(c, 5, 13.5, 11, 13.5)
    _stroke(c)


def g_drive(c):
    _rrect(c, 1.5, 5.5, 13, 6.5, 1.6)
    _stroke(c)
    _line(c, 4, 8.75, 8, 8.75)
    _stroke(c)
    _dot(c, 11.6, 8.75, 0.9)


def g_image(c):
    _rrect(c, 1.5, 2.5, 13, 11, 1.5)
    _stroke(c)
    _dot(c, 5.4, 6, 1.2)
    _path(c, [(2.5, 12.5), (6.5, 8.6), (9, 11), (10.8, 9.4), (13.5, 12.5)])
    _stroke(c)


def g_audio(c):
    _circle(c, 5.2, 11.6, 2)
    c.fill()
    _circle(c, 11.4, 10.2, 2)
    c.fill()
    _path(c, [(7.2, 11.6), (7.2, 3.6), (13.4, 2.4), (13.4, 10.2)])
    _stroke(c)


def g_video(c):
    _rrect(c, 1.5, 2.5, 13, 11, 1.5)
    _stroke(c)
    _path(c, [(6.5, 5.4), (10.8, 8), (6.5, 10.6)], True)
    c.fill()


def g_link_emblem(c):
    _line(c, 3, 13, 12.4, 3.6)
    _path(c, [(7, 3), (13, 3), (13, 9)])
    _stroke(c)


def g_download(c):
    g_folder(c)
    _line(c, 8, 7, 8, 11.6)
    _path(c, [(6, 9.7), (8, 11.8), (10, 9.7)])
    _stroke(c)


def g_music(c):
    g_folder(c)
    _circle(c, 6.6, 11, 1.3)
    c.fill()
    _path(c, [(7.9, 11), (7.9, 7.2), (10.4, 7.9)])
    _stroke(c)


def g_pictures(c):
    g_folder(c)
    _path(c, [(4, 11.6), (6.8, 8.6), (8.8, 10.4), (10.4, 9), (12, 11.6)])
    _stroke(c)


def g_videos(c):
    g_folder(c)
    _path(c, [(6.8, 7.4), (10.8, 9.4), (6.8, 11.4)], True)
    c.fill()


def g_documents(c):
    g_folder(c)
    _line(c, 5, 8.4, 11, 8.4)
    _line(c, 5, 10.7, 9, 10.7)
    _stroke(c)


def g_folder_plus(c):
    g_folder(c)
    _line(c, 8, 7.2, 8, 11.6)
    _line(c, 5.8, 9.4, 10.2, 9.4)
    _stroke(c)


def g_share(c):
    g_folder(c)
    _line(c, 6, 9.4, 10.4, 7.4)
    _line(c, 6, 9.4, 10.4, 11.4)
    _stroke(c)
    for x, y in ((5.6, 9.4), (10.6, 7.3), (10.6, 11.5)):
        _dot(c, x, y, 1)


def g_cloud(c):
    _path(c, [(3.4, 12.2), (3.2, 9.8), (5.0, 8.6), (5.6, 6.6), (8.0, 5.0), (10.4, 6.4), (11.0, 8.4), (12.8, 9.4), (12.8, 12.2)], True)
    _stroke(c)


GLYPHS = {
    'cloud': g_cloud,
    'folder': g_folder, 'folder-open': g_folder_open, 'file': g_file, 'text': g_text, 'document-new': g_doc_new,
    'pencil': g_pencil, 'clock': g_clock, 'preview': g_preview, 'copy': g_copy, 'cut': g_cut, 'paste': g_paste,
    'trash': g_trash, 'undo': g_undo, 'redo': _mirrored(g_undo), 'select-all': g_select_all, 'search': g_search,
    'clear': g_clear, 'tab-new': g_tab_new, 'window-new': g_window_new, 'close': g_close, 'minimize': g_minimize,
    'maximize': g_maximize, 'restore': g_restore, 'executable': g_executable, 'package': g_package, 'star': g_star,
    'star-filled': g_star_filled, 'terminal': g_terminal, 'next': g_next, 'previous': _mirrored(g_next), 'up': g_up,
    'down': lambda c: (c.save(), c.translate(0, GRID), c.scale(1, -1), g_up(c), c.restore()), 'eject': g_eject,
    'link': g_link, 'server': g_server, 'network': g_network, 'gear': g_gear, 'tools': g_tools, 'keyboard': g_keyboard,
    'shield': g_shield, 'run': g_run, 'unavailable': g_unavailable, 'monitor': g_monitor_pulse, 'eye': _eye,
    'eye-off': g_eye_off, 'sidebar': g_sidebar, 'list': g_list, 'menu': g_menu, 'grid': g_grid, 'columns': g_columns, 'honeycomb': g_honeycomb, 'refresh': g_refresh,
    'dual': g_dual, 'info': g_info, 'sort': g_sort, 'bookmark': g_bookmark, 'home': g_home, 'desktop': g_desktop,
    'drive': g_drive, 'image': g_image, 'audio': g_audio, 'video': g_video, 'link-emblem': g_link_emblem,
    'folder-download': g_download, 'folder-music': g_music, 'folder-pictures': g_pictures, 'folder-videos': g_videos,
    'folder-documents': g_documents, 'folder-new': g_folder_plus, 'folder-share': g_share, 'check': g_check,
}

# theme icon name (without -symbolic) -> glyph key
ALIASES = {
    'weather-overcast': 'cloud', 'folder-remote': 'cloud',
    'document-open': 'folder-open', 'folder-open': 'folder-open', 'tab-new': 'tab-new', 'window-new': 'window-new',
    'application-x-executable': 'executable', 'edit-cut': 'cut', 'edit-copy': 'copy', 'edit-paste': 'paste',
    'document-edit': 'pencil', 'user-trash': 'trash', 'edit-delete': 'trash', 'document-properties': 'text',
    'folder-new': 'folder-new', 'document-new': 'document-new', 'edit-select-all': 'select-all', 'edit-find': 'search',
    'system-search': 'search', 'package-x-generic': 'package', 'non-starred': 'star', 'starred': 'star-filled',
    'utilities-terminal': 'terminal', 'go-next': 'next', 'go-previous': 'previous', 'go-up': 'up', 'go-down': 'down',
    'pan-up': 'up', 'pan-down': 'down', 'pan-end': 'next', 'pan-start': 'previous', 'edit-undo': 'undo',
    'edit-redo': 'redo', 'media-eject': 'eject', 'insert-link': 'link', 'network-server': 'server',
    'network-workgroup': 'network', 'preferences-system': 'gear', 'application-x-addon': 'gear', 'document-open-recent': 'clock',
    'user-home': 'home', 'input-keyboard': 'keyboard', 'security-high': 'shield', 'system-run': 'run',
    'action-unavailable': 'unavailable', 'applications-engineering': 'tools', 'utilities-system-monitor': 'monitor',
    'view-conceal': 'eye-off', 'view-reveal': 'eye', 'sidebar-show': 'sidebar', 'text-x-generic': 'text',
    'view-list': 'list', 'view-grid': 'grid', 'view-columns': 'columns', 'view-honeycomb': 'honeycomb', 'view-refresh': 'refresh', 'view-dual': 'dual', 'window-close': 'close',
    'window-minimize': 'minimize', 'window-maximize': 'maximize', 'window-restore': 'restore', 'help-about': 'info',
    'dialog-information': 'info', 'edit-clear': 'clear', 'view-sort-descending': 'sort', 'view-sort-ascending': 'sort',
    'document-print-preview': 'preview', 'bookmark-new': 'bookmark', 'open-menu': 'menu', 'user-desktop': 'desktop',
    'drive-harddisk': 'drive', 'drive-harddisk-system': 'drive', 'folder': 'folder', 'folder-documents': 'folder-documents',
    'folder-download': 'folder-download', 'folder-music': 'folder-music', 'folder-pictures': 'folder-pictures',
    'folder-videos': 'folder-videos', 'folder-templates': 'folder', 'folder-publicshare': 'folder-share',
    'folder-bookmark': 'folder', 'image-x-generic': 'image', 'audio-x-generic': 'audio', 'video-x-generic': 'video',
    'application-x-generic': 'file', 'emblem-symbolic-link': 'link-emblem', 'go-home': 'home',
    'object-select': 'check', 'emblem-ok': 'check', 'emblem-default': 'check', 'dialog-ok': 'check',
}
# last resort for names we have never heard of: the first keyword that appears
KEYWORDS = (('folder', 'folder'), ('trash', 'trash'), ('delete', 'trash'), ('copy', 'copy'), ('search', 'search'),
            ('find', 'search'), ('edit', 'pencil'), ('home', 'home'), ('drive', 'drive'), ('network', 'network'),
            ('image', 'image'), ('audio', 'audio'), ('video', 'video'), ('terminal', 'terminal'), ('star', 'star'),
            ('close', 'close'), ('info', 'info'), ('next', 'next'), ('previous', 'previous'), ('refresh', 'refresh'))


def base_name(name):
    name = (name or '').strip()
    for suffix in ('-symbolic', '-rtl', '-ltr'):
        if name.endswith(suffix):
            name = name[:-len(suffix)]
    return name


def glyph_key(name):
    """Which drawing stands in for a theme icon name. Never fails: unknown names get a keyword match, then a plain page."""
    base = base_name(name)
    if base in ALIASES:
        return ALIASES[base]
    if base in GLYPHS:
        return base
    for word, key in KEYWORDS:
        if word in base:
            return key
    return 'file'


def draw_glyph(ctx, name, size, rgba):
    """Draw the fallback for icon `name`, `size` pixels square, in colour rgba (r, g, b, a in 0..1), at the context origin."""
    ctx.save()
    ctx.scale(size / GRID, size / GRID)
    ctx.set_source_rgba(*rgba)
    ctx.set_line_width(LINE)
    ctx.set_line_cap(_cap('round'))
    ctx.set_line_join(_join('round'))
    GLYPHS[glyph_key(name)](ctx)
    ctx.restore()


def _cap(kind):
    import cairo
    return cairo.LINE_CAP_ROUND


def _join(kind):
    import cairo
    return cairo.LINE_JOIN_ROUND


# ============================================================================ theme probing
_PROBE = None           # tests install a probe: name -> bool
_AVAILABLE = {}
_WATCHING = False


def set_probe(probe):
    global _PROBE
    _PROBE = probe
    _AVAILABLE.clear()


def _theme():
    from gi.repository import Gdk
    display = Gdk.Display.get_default()
    return Gtk.IconTheme.get_for_display(display) if display is not None else None


def _watch():
    global _WATCHING
    if _WATCHING:
        return
    _WATCHING = True
    try:
        settings = Gtk.Settings.get_default()
        settings.connect('notify::gtk-icon-theme-name', lambda *_a: _AVAILABLE.clear())
    except Exception:
        pass


def theme_has(name):
    """True when the installed icon theme (or its fallbacks) can draw `name`. When that cannot be asked, assume yes (old behaviour)."""
    known = _AVAILABLE.get(name)
    if known is not None:
        return known
    try:
        if _PROBE is not None:
            found = bool(_PROBE(name))
        else:
            _watch()
            theme = _theme()
            found = True if theme is None else bool(theme.has_icon(name))
    except Exception:
        found = True
    _AVAILABLE[name] = found
    return found


def theme_has_gicon(gicon):
    """Same question for a Gio.Icon (content-type icons, themed lists, emblemed icons)."""
    try:
        key = gicon.to_string()
    except Exception:
        return True
    known = _AVAILABLE.get(key)
    if known is not None:
        return known
    try:
        if _PROBE is not None:
            names = []
            if hasattr(gicon, 'get_names'):
                names = list(gicon.get_names())
            found = any(_PROBE(n) for n in names) if names else bool(_PROBE(key))
        else:
            _watch()
            theme = _theme()
            found = True if theme is None else bool(theme.has_gicon(gicon))
    except Exception:
        found = True
    _AVAILABLE[key] = found
    return found


def mode():
    value = runtime.get('icon_fallback', 'auto')
    return value if value in MODES else 'auto'


def use_drawing(name):
    chosen = mode()
    if chosen == 'always':
        return True
    if chosen == 'never':
        return False
    return not theme_has(name)


def use_drawing_for_gicon(gicon):
    chosen = mode()
    if chosen == 'always':
        return True
    if chosen == 'never':
        return False
    return not theme_has_gicon(gicon)


FILE_ICON_SOURCES = ('hive', 'gtk')


def file_icon_source():
    """Option `file_icons`: 'hive' (default) = file and folder pictures drawn by Hive Manager itself, 'gtk' = the icon theme's own."""
    value = runtime.get('file_icons', 'hive')
    return value if value in FILE_ICON_SOURCES else 'hive'


def use_drawing_for_entry(gicon):
    """Draw this file / folder picture ourselves? Always with `file_icons = hive`; with `gtk` only where the theme has none
    (and `icon_fallback` allows it). Drawn pictures follow the Hive theme, the accent colour, the kind colours and the folder-peek animation;
    an icon theme's pictures cannot."""
    if file_icon_source() == 'hive':
        return True
    return use_drawing_for_gicon(gicon)


# ============================================================================ widgets
def widget_rgba(widget):
    """The widget's CSS text colour (so a drawn icon recolours with the theme, hover and disabled states like a symbolic icon)."""
    try:
        color = widget.get_color()
    except Exception:
        try:
            color = widget.get_style_context().get_color()
        except Exception:
            return (0.85, 0.85, 0.88, 1.0)
    return (color.red, color.green, color.blue, color.alpha)


class FallbackIcon(Gtk.DrawingArea):
    """A drawn icon with the same API surface as the Gtk.Image calls we make (set_pixel_size, add_css_class)."""

    def __init__(self, name, px=16):
        super().__init__()
        self._name = name
        self._px = int(px)
        self.add_css_class('hive-fallback-icon')
        self.set_halign(Gtk.Align.CENTER)
        self.set_valign(Gtk.Align.CENTER)
        self._apply_size()
        self.set_draw_func(self._draw)

    def _apply_size(self):
        self.set_content_width(self._px)
        self.set_content_height(self._px)

    def release(self):
        """Cut the loop widget -> draw callback -> bound method -> widget when the owner is done with this picture (rows at teardown)."""
        self.set_draw_func(None)

    def set_pixel_size(self, px):
        self._px = int(px)
        self._apply_size()
        self.queue_draw()

    def set_icon_name(self, name):
        self._name = name
        self.queue_draw()

    def _draw(self, _area, ctx, width, height):
        size = min(width, height) or self._px
        ctx.save()
        ctx.translate((width - size) / 2.0, (height - size) / 2.0)
        draw_glyph(ctx, self._name, size, widget_rgba(self))
        ctx.restore()


class EntryGlyph(Gtk.DrawingArea):
    """List / grid / columns picture of a file or folder drawn with the honeycomb glyph set (no icon theme involved). With set_look() it
    takes the colours the honeycomb tiles use under the current theme; folders open a little under the pointer (animate_open)."""

    def __init__(self, px=20):
        super().__init__()
        self._px = int(px)
        self._kind = 'file'
        self._color = (0.62, 0.66, 0.74)
        self._ink = None
        self._open = 0.0
        self._open_target = 0.0
        self._timer = 0
        self.add_css_class('hive-fallback-icon')
        self.set_halign(Gtk.Align.CENTER)
        self.set_valign(Gtk.Align.CENTER)
        self.set_content_width(self._px)
        self.set_content_height(self._px)
        self.set_draw_func(self._draw)

    def release(self):
        """Cut the loop widget -> draw callback -> bound method -> widget when the owner is done with this picture (rows at teardown)."""
        self.set_draw_func(None)

    def set_pixel_size(self, px):
        self._px = int(px)
        self.set_content_width(self._px)
        self.set_content_height(self._px)

    def set_kind(self, kind, color):
        self._kind = kind or 'file'
        self._color = tuple(color)
        self._ink = None
        self.queue_draw()

    def set_look(self, kind, glyph, ink):
        """Kind plus the glyph and ink colours of the current Hive theme (see entry_look)."""
        self._kind = kind or 'file'
        self._color = tuple(glyph)
        self._ink = tuple(ink) if ink is not None else None
        self.queue_draw()

    def set_openness(self, value):
        self._open = self._open_target = max(0.0, min(1.0, float(value)))
        self.queue_draw()

    def animate_open(self, on):
        """Open (hover) or close the folder picture smoothly; follows the folder-peek and hover animation settings, instant when off.
        Runs on the widget's frame clock with exponential easing (frame-rate independent), so it neither stutters nor depends on a timer."""
        from . import shapes as S
        peek = float(getattr(S.cfg, 'FOLDER_PEEK', 0.0) or 0.0)
        target = peek if on else 0.0
        self._open_target = target
        speed = float(getattr(S.cfg, 'HOVER_SPEED', 1.0) or 1.0)
        if not peek or speed >= 20.0 or not is_openable(self._kind) or not hasattr(self, 'add_tick_callback'):
            if self._timer:
                self.remove_tick_callback(self._timer)
                self._timer = 0
            self.set_openness(target)
            return
        self._rate = 14.0 * speed
        if self._timer or abs(self._open - target) < 1e-3:
            return
        self._last_us = 0

        def step(_widget, clock):
            now = clock.get_frame_time()
            dt = min(0.05, (now - self._last_us) / 1e6) if self._last_us else 1.0 / 60
            self._last_us = now
            delta = self._open_target - self._open
            if abs(delta) < 0.004:
                self._open = self._open_target
                self._timer = 0
                self.queue_draw()
                return False
            self._open += delta * (1.0 - math.exp(-self._rate * dt))
            self.queue_draw()
            return True
        self._timer = self.add_tick_callback(step)

    def do_unmap(self):
        if self._timer:
            try:
                self.remove_tick_callback(self._timer)
            except Exception:
                pass
            self._timer = 0
        self._open = self._open_target = 0.0
        Gtk.DrawingArea.do_unmap(self)

    def _draw(self, _area, ctx, width, height):
        from .icons import draw_icon
        size = min(width, height) or self._px
        fg = self._color
        ink = self._ink or (fg[0] * 0.25, fg[1] * 0.25, fg[2] * 0.25)
        draw_icon(ctx, self._kind, width / 2.0, height / 2.0, size, fg, ink, self._open)


OPENABLE = ('folder', 'place', 'home', 'bookmark')


def is_openable(kind):
    """Does this glyph key draw a folder that can open (plain folders AND the special ones: folder-dl, folder-docs, folder-pics ...)?"""
    base = (kind or '').partition('+')[0]
    return base in OPENABLE or base.startswith('folder-')


def entry_kind_and_color(entry, accent=(0.36, 0.60, 0.95)):
    """(glyph key, RGB) the list view uses for an entry when the theme has no icon for it."""
    from .filetypes import glyph_of, kind_color
    kind = glyph_of(entry)
    return kind, kind_color(kind, accent)


def entry_look(entry):
    """(glyph key, glyph RGB, ink RGB) for an entry under the CURRENT Hive theme: the colours the honeycomb tile of that kind gets
    (accent for folders, kind colours, 'subtle' / 'off' kind strength, icon tint). Plain colours when no theme has been configured yet."""
    from .filetypes import glyph_of
    kind = glyph_of(entry)
    try:
        from . import shapes as S
        from .sprites import tile_colors
        if getattr(S.cfg, 'palette', None):
            _body, _base, glyph, ink = tile_colors(kind)
            return kind, tuple(glyph), tuple(ink)
    except Exception:
        pass
    kind, color = entry_kind_and_color(entry)
    return kind, color, tuple(c * 0.25 for c in color)


def icon(name, px=16):
    """A Gtk.Image (theme) or FallbackIcon (drawing) for `name`, whichever the `icon_fallback` option and the theme call for."""
    if use_drawing(name):
        return FallbackIcon(name, px)
    image = Gtk.Image.new_from_icon_name(name)
    image.set_pixel_size(px)
    return image


# buttons whose icon can be switched live when the option or the theme changes
_REGISTRY = weakref.WeakKeyDictionary()


def set_button_icon(button, name, px=16, register=True):
    """Give a Gtk.Button / Gtk.MenuButton its icon: the theme's when it has it, a drawing otherwise."""
    if use_drawing(name):
        if hasattr(button, 'set_child'):
            button.set_child(FallbackIcon(name, px))
        else:                                              # very old GTK: nothing better than the theme name
            button.set_icon_name(name)
    else:
        button.set_icon_name(name)
    if register:
        try:
            _REGISTRY[button] = (name, px)
        except TypeError:
            pass
    return button


def icon_button(name, px=16):
    button = Gtk.Button()
    return set_button_icon(button, name, px)


def refresh_all():
    """Re-apply every registered button icon (the option changed or the icon theme did)."""
    for button, (name, px) in list(_REGISTRY.items()):
        try:
            set_button_icon(button, name, px, register=False)
        except Exception:
            pass


def all_icon_names():
    """Every theme icon name the app asks for (menus, toolbars, sidebar); used by tests to prove each one has a drawing."""
    from . import menu, placesbar
    names = set(menu.ACTION_ICONS.values())
    names.update(placesbar.ICONS.values())
    names.update(placesbar.KIND_ICONS.values())
    names.update(('go-next-symbolic', 'go-previous-symbolic', 'go-up-symbolic', 'go-down-symbolic', 'edit-copy-symbolic',
                  'utilities-terminal-symbolic', 'view-refresh-symbolic', 'system-search-symbolic', 'view-list-symbolic',
                  'view-grid-symbolic', 'view-columns-symbolic', 'view-honeycomb-symbolic', 'view-dual-symbolic', 'sidebar-show-symbolic', 'dialog-information-symbolic',
                  'open-menu-symbolic', 'media-eject-symbolic', 'network-workgroup-symbolic', 'security-high-symbolic',
                  'edit-delete-symbolic', 'window-close-symbolic', 'window-minimize-symbolic', 'window-maximize-symbolic',
                  'window-restore-symbolic', 'folder-symbolic', 'application-x-executable-symbolic', 'object-select-symbolic'))
    return sorted(names)
