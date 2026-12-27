# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Vector glyphs for each file kind, drawn with Cairo so no icon theme is needed (icon themes differ per distro / DE).
# Every glyph is designed on a 44 x 44 grid and scaled to the requested size. `fg` is the glyph colour, `ink` the dark
# colour used for details cut into the glyph (text lines, play triangle, ...).

import math

import cairo

from .shapes import SQ3


def _rrect(ctx, x, y, w, h, r):
    ctx.new_sub_path()
    ctx.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    ctx.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    ctx.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    ctx.arc(x + r, y + r, r, math.pi, 1.5 * math.pi)
    ctx.close_path()


def _poly(ctx, points):
    ctx.move_to(*points[0])
    for point in points[1:]:
        ctx.line_to(*point)
    ctx.close_path()


def _rgba(ctx, color, alpha):
    ctx.set_source_rgba(color[0], color[1], color[2], alpha)


def _page(ctx, fg, with_fold=True):
    """A document page with a folded corner."""
    ctx.new_path()
    ctx.move_to(11, 4)
    ctx.line_to(27, 4)
    ctx.line_to(35, 12)
    ctx.line_to(35, 37)
    ctx.arc(31, 37, 4, 0, math.pi / 2)
    ctx.line_to(15, 41)
    ctx.arc(15, 37, 4, math.pi / 2, math.pi)
    ctx.line_to(11, 8)
    ctx.arc(15, 8, 4, math.pi, 1.5 * math.pi)
    ctx.close_path()
    _rgba(ctx, fg, 0.92)
    ctx.fill()
    if with_fold:
        _poly(ctx, [(27, 4), (27, 12), (35, 12)])
        _rgba(ctx, fg, 0.5)
        ctx.fill()


def _folder(ctx, fg, ink, o=0.0):
    """A folder. `o` (0..1) is how far it is open: the front flap folds down and a sheet of paper rises out of it."""
    ctx.new_path()
    _rrect(ctx, 4, 7, 17, 11, 3)
    _rgba(ctx, fg, 0.6)
    ctx.fill()
    _rrect(ctx, 4, 12, 36, 26, 4)
    _rgba(ctx, fg, 0.6)
    ctx.fill()
    if o <= 0.001:
        _rrect(ctx, 4, 16, 36, 22, 4)
        _rgba(ctx, fg, 0.96)
        ctx.fill()
        return
    o = min(1.0, o)
    _rrect(ctx, 6, 14, 32, 10, 2)                                  # shadowed inside of the open folder
    _rgba(ctx, ink, 0.28)
    ctx.fill()
    _rrect(ctx, 10, 14 - 7 * o, 24, 20, 2)                         # the sheet rising out
    ctx.set_source_rgba(1, 1, 1, min(1.0, 0.25 + 0.75 * o) * 0.92)
    ctx.fill()
    ctx.set_line_width(1.8)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    _rgba(ctx, ink, 0.3 * o)
    for dy in (0, 4.5):
        ctx.move_to(14, 18 - 7 * o + dy)
        ctx.line_to(30, 18 - 7 * o + dy)
        ctx.stroke()
    top = 16 + 6.5 * o                                             # the flap's top edge drops and widens (it swings toward you)
    spread = 2.2 * o
    ctx.new_path()
    ctx.move_to(4 - spread, top)
    ctx.line_to(40 + spread, top)
    ctx.line_to(40, 34)
    ctx.arc(36, 34, 4, 0, math.pi / 2)
    ctx.line_to(8, 38)
    ctx.arc(8, 34, 4, math.pi / 2, math.pi)
    ctx.close_path()
    _rgba(ctx, fg, 0.96)
    ctx.fill()


def _file(ctx, fg, ink):
    _page(ctx, fg)


def _text(ctx, fg, ink):
    _page(ctx, fg)
    ctx.set_line_width(2.2)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    _rgba(ctx, ink, 0.55)
    for y, x2 in ((19, 29), (25, 29), (31, 24)):
        ctx.move_to(16, y)
        ctx.line_to(x2, y)
        ctx.stroke()


def _image(ctx, fg, ink):
    _rrect(ctx, 6, 9, 32, 26, 4)
    _rgba(ctx, fg, 0.93)
    ctx.fill()
    ctx.new_path()
    ctx.arc(15, 17, 3.2, 0, 2 * math.pi)
    _rgba(ctx, ink, 0.55)
    ctx.fill()
    _poly(ctx, [(8, 33), (17, 22), (23, 29), (28, 24), (36, 33), (36, 34), (8, 34)])
    _rgba(ctx, ink, 0.5)
    ctx.fill()


def _audio(ctx, fg, ink):
    ctx.new_path()
    ctx.arc(17, 32, 6, 0, 2 * math.pi)
    _rgba(ctx, fg, 0.95)
    ctx.fill()
    ctx.rectangle(20.5, 8, 3.6, 24)
    ctx.fill()
    _poly(ctx, [(24, 8), (34, 13), (34, 19.5), (24, 15)])
    ctx.fill()


def _video(ctx, fg, ink):
    _rrect(ctx, 5, 10, 34, 24, 4.5)
    _rgba(ctx, fg, 0.93)
    ctx.fill()
    _poly(ctx, [(18, 16), (18, 28), (28.5, 22)])
    _rgba(ctx, ink, 0.6)
    ctx.fill()


def _archive(ctx, fg, ink):
    _rrect(ctx, 9, 5, 26, 35, 4)
    _rgba(ctx, fg, 0.93)
    ctx.fill()
    _rgba(ctx, ink, 0.55)
    y = 7.0
    left = True
    while y < 23:
        ctx.rectangle(19.2 if left else 22.0, y, 2.8, 2.6)
        ctx.fill()
        left = not left
        y += 3.4
    _rrect(ctx, 18, 24, 8, 10, 2.2)
    ctx.set_line_width(1.8)
    ctx.stroke()


def _up(ctx, fg, ink):
    _poly(ctx, [(22, 6), (37, 22), (27.5, 22), (27.5, 38), (16.5, 38), (16.5, 22), (7, 22)])
    _rgba(ctx, fg, 0.97)
    ctx.fill()


def _hive(ctx, fg, ink):
    """Six small hexagons around an empty centre: the Hive logo."""
    radius = 7.2
    for index in range(7):
        if index == 6:
            continue
        angle = index * math.pi / 3 + math.pi / 6
        cx = 22 + math.cos(angle) * radius * SQ3 * 0.98
        cy = 22 + math.sin(angle) * radius * SQ3 * 0.98
        ctx.new_path()
        for vertex in range(6):
            a = vertex * math.pi / 3
            px = cx + radius * 0.92 * math.cos(a)
            py = cy + radius * 0.92 * math.sin(a)
            if vertex == 0:
                ctx.move_to(px, py)
            else:
                ctx.line_to(px, py)
        ctx.close_path()
        _rgba(ctx, fg, 0.95)
        ctx.fill()


def _drive(ctx, fg, ink):
    _rrect(ctx, 5, 12, 34, 20, 5)
    _rgba(ctx, fg, 0.93)
    ctx.fill()
    ctx.new_path()
    ctx.arc(32, 22, 2.2, 0, 2 * math.pi)
    _rgba(ctx, ink, 0.6)
    ctx.fill()
    ctx.rectangle(10, 20.5, 14, 3)
    ctx.fill()


def _trash(ctx, fg, ink):
    ctx.rectangle(9, 10, 26, 3.6)
    _rgba(ctx, fg, 0.95)
    ctx.fill()
    ctx.rectangle(17, 6, 10, 4.5)
    ctx.fill()
    _poly(ctx, [(11, 16), (33, 16), (31, 38), (13, 38)])
    ctx.fill()
    ctx.set_line_width(2)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    _rgba(ctx, ink, 0.55)
    for x in (18, 22, 26):
        ctx.move_to(x, 20)
        ctx.line_to(x, 33)
        ctx.stroke()


def _home(ctx, fg, ink):
    _poly(ctx, [(22, 5), (40, 21), (35, 21), (35, 38), (9, 38), (9, 21), (4, 21)])
    _rgba(ctx, fg, 0.95)
    ctx.fill()
    ctx.rectangle(18.5, 25, 7, 13)
    _rgba(ctx, ink, 0.55)
    ctx.fill()


def _star(ctx, fg, ink):
    points = []
    for index in range(10):
        radius = 17 if index % 2 == 0 else 7.2
        angle = -math.pi / 2 + index * math.pi / 5
        points.append((22 + radius * math.cos(angle), 23 + radius * math.sin(angle)))
    _poly(ctx, points)
    _rgba(ctx, fg, 0.95)
    ctx.fill()


def _network(ctx, fg, ink):
    ctx.new_path()
    ctx.arc(22, 22, 16, 0, 2 * math.pi)
    _rgba(ctx, fg, 0.93)
    ctx.fill()
    ctx.set_line_width(1.8)
    _rgba(ctx, ink, 0.55)
    ctx.new_path()
    ctx.arc(22, 22, 16, 0, 2 * math.pi)
    ctx.stroke()
    ctx.new_path()
    ctx.save()
    ctx.translate(22, 22)
    ctx.scale(0.45, 1.0)
    ctx.arc(0, 0, 16, 0, 2 * math.pi)
    ctx.restore()
    ctx.stroke()
    ctx.move_to(6, 22)
    ctx.line_to(38, 22)
    ctx.stroke()


_GLYPHS = {
    'network': _network, 'drive': _drive, 'trash': _trash, 'home': _home, 'bookmark': _star, 'place': _folder,
    'folder': _folder, 'file': _file, 'text': _text, 'image': _image, 'audio': _audio,
    'video': _video, 'archive': _archive, 'up': _up, 'hive': _hive,
}


# ---- finer file-type glyphs ------------------------------------------------------------------------------------
def _band_text(ctx, ink, text, x, y, size=9.0):
    ctx.select_font_face('Sans', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    ctx.set_font_size(size)
    _rgba(ctx, ink, 0.7)
    ctx.move_to(x, y)
    ctx.show_text(text)


def _pdf(ctx, fg, ink):
    _page(ctx, fg)
    _rrect(ctx, 8, 21, 28, 12, 2.5)
    _rgba(ctx, ink, 0.55)
    ctx.fill()
    _band_text(ctx, fg, 'PDF', 11.5, 30.5, 9.5)


def _doc(ctx, fg, ink):
    _page(ctx, fg)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.set_line_width(3.4)
    _rgba(ctx, ink, 0.6)
    ctx.move_to(16, 18)
    ctx.line_to(26, 18)
    ctx.stroke()
    ctx.set_line_width(2.0)
    for y, x2 in ((24, 30), (29, 30), (34, 24)):
        ctx.move_to(16, y)
        ctx.line_to(x2, y)
        ctx.stroke()


def _sheet(ctx, fg, ink):
    _page(ctx, fg)
    ctx.set_line_width(1.8)
    _rgba(ctx, ink, 0.6)
    for y in (19, 25, 31):
        ctx.move_to(14, y)
        ctx.line_to(32, y)
        ctx.stroke()
    for x in (21, 27):
        ctx.move_to(x, 15)
        ctx.line_to(x, 35)
        ctx.stroke()


def _slides(ctx, fg, ink):
    _rrect(ctx, 5, 8, 34, 24, 3.5)
    _rgba(ctx, fg, 0.93)
    ctx.fill()
    _rgba(ctx, ink, 0.55)
    for x, top in ((12, 22), (19, 16), (26, 19)):
        ctx.rectangle(x, top, 4.5, 26 - top)
        ctx.fill()
    ctx.set_line_width(2.4)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    _rgba(ctx, fg, 0.93)
    ctx.move_to(22, 32)
    ctx.line_to(22, 38)
    ctx.move_to(15, 38)
    ctx.line_to(29, 38)
    ctx.stroke()


def _code(ctx, fg, ink):
    _page(ctx, fg)
    ctx.set_line_width(2.6)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)
    _rgba(ctx, ink, 0.65)
    ctx.move_to(19, 20)
    ctx.line_to(13.5, 26.5)
    ctx.line_to(19, 33)
    ctx.stroke()
    ctx.move_to(26, 20)
    ctx.line_to(31.5, 26.5)
    ctx.line_to(26, 33)
    ctx.stroke()


def _config(ctx, fg, ink):
    _page(ctx, fg)
    ctx.set_line_width(1.8)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    _rgba(ctx, ink, 0.6)
    for y, knob in ((19, 20), (26, 27), (33, 18)):
        ctx.move_to(13, y)
        ctx.line_to(32, y)
        ctx.stroke()
        ctx.new_path()
        ctx.arc(knob, y, 2.6, 0, 2 * math.pi)
        ctx.fill()


def _ebook(ctx, fg, ink):
    _rrect(ctx, 8, 6, 28, 33, 3.5)
    _rgba(ctx, fg, 0.95)
    ctx.fill()
    _rgba(ctx, ink, 0.5)
    ctx.rectangle(8, 6, 5, 33)
    ctx.fill()
    ctx.set_line_width(2.0)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    for y, x2 in ((15, 31), (21, 31), (27, 25)):
        ctx.move_to(17, y)
        ctx.line_to(x2, y)
        ctx.stroke()


def _font(ctx, fg, ink):
    _page(ctx, fg)
    _band_text(ctx, ink, 'A', 14.5, 33, 22.0)


def _db(ctx, fg, ink):
    for top in (28, 19, 10):
        ctx.save()
        ctx.translate(22, top + 5)
        ctx.scale(1.0, 0.42)
        ctx.new_path()
        ctx.arc(0, 0, 15, 0, 2 * math.pi)
        ctx.restore()
        _rgba(ctx, fg, 0.95 if top == 10 else 0.7)
        ctx.fill()
    ctx.rectangle(7, 15, 30, 18)
    _rgba(ctx, fg, 0.75)
    ctx.fill()
    ctx.save()
    ctx.translate(22, 10 + 5)
    ctx.scale(1.0, 0.42)
    ctx.new_path()
    ctx.arc(0, 0, 15, 0, 2 * math.pi)
    ctx.restore()
    _rgba(ctx, fg, 0.97)
    ctx.fill()


def _package(ctx, fg, ink):
    _poly(ctx, [(22, 5), (38, 13), (22, 21), (6, 13)])
    _rgba(ctx, fg, 0.98)
    ctx.fill()
    _poly(ctx, [(6, 13), (22, 21), (22, 39), (6, 31)])
    _rgba(ctx, fg, 0.72)
    ctx.fill()
    _poly(ctx, [(38, 13), (22, 21), (22, 39), (38, 31)])
    _rgba(ctx, fg, 0.55)
    ctx.fill()
    ctx.set_line_width(2.4)
    _rgba(ctx, ink, 0.45)
    ctx.move_to(14, 9)
    ctx.line_to(30, 17)
    ctx.stroke()


def _disk(ctx, fg, ink):
    ctx.new_path()
    ctx.arc(22, 22, 17, 0, 2 * math.pi)
    _rgba(ctx, fg, 0.95)
    ctx.fill()
    ctx.new_path()
    ctx.arc(22, 22, 5.5, 0, 2 * math.pi)
    _rgba(ctx, ink, 0.6)
    ctx.fill()
    ctx.set_line_width(1.6)
    ctx.new_path()
    ctx.arc(22, 22, 11, -0.9, 0.5)
    _rgba(ctx, ink, 0.4)
    ctx.stroke()


def _exec(ctx, fg, ink):
    _rrect(ctx, 5, 8, 34, 28, 4)
    _rgba(ctx, fg, 0.93)
    ctx.fill()
    ctx.set_line_width(2.6)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)
    _rgba(ctx, ink, 0.65)
    ctx.move_to(12, 17)
    ctx.line_to(18, 22)
    ctx.line_to(12, 27)
    ctx.stroke()
    ctx.move_to(21, 29)
    ctx.line_to(30, 29)
    ctx.stroke()


def _folder_badge(draw):
    """A folder with a small symbol on its front panel; `draw(ctx, ink)` paints the symbol around (22, 28)."""
    def glyph(ctx, fg, ink, o=0.0):
        _folder(ctx, fg, ink, o)
        ctx.save()
        draw(ctx, ink)
        ctx.restore()
    return glyph


def _b_docs(ctx, ink):
    ctx.set_line_width(2.0)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    _rgba(ctx, ink, 0.6)
    for y, x2 in ((23, 29), (28, 29), (33, 25)):
        ctx.move_to(15, y)
        ctx.line_to(x2, y)
        ctx.stroke()


def _b_music(ctx, ink):
    _rgba(ctx, ink, 0.6)
    ctx.new_path()
    ctx.arc(19, 33, 3.4, 0, 2 * math.pi)
    ctx.fill()
    ctx.rectangle(21.4, 22, 2.2, 11)
    ctx.fill()
    _poly(ctx, [(23.6, 22), (29, 24.5), (29, 28), (23.6, 25.5)])
    ctx.fill()


def _b_pics(ctx, ink):
    _rgba(ctx, ink, 0.55)
    _poly(ctx, [(13, 34), (19.5, 24), (24, 30), (27.5, 26), (32, 34)])
    ctx.fill()
    ctx.new_path()
    ctx.arc(28, 22.5, 2.2, 0, 2 * math.pi)
    ctx.fill()


def _b_video(ctx, ink):
    _rgba(ctx, ink, 0.6)
    _poly(ctx, [(18, 22), (18, 34), (28.5, 28)])
    ctx.fill()


def _b_dl(ctx, ink):
    ctx.set_line_width(2.6)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)
    _rgba(ctx, ink, 0.6)
    ctx.move_to(22, 21.5)
    ctx.line_to(22, 32)
    ctx.stroke()
    ctx.move_to(16.5, 27.5)
    ctx.line_to(22, 33)
    ctx.line_to(27.5, 27.5)
    ctx.stroke()


def _b_desktop(ctx, ink):
    ctx.set_line_width(2.0)
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)
    _rgba(ctx, ink, 0.6)
    _rrect(ctx, 14, 22, 16, 10, 1.6)
    ctx.stroke()
    ctx.move_to(19, 35)
    ctx.line_to(25, 35)
    ctx.stroke()


def _b_git(ctx, ink):
    ctx.set_line_width(2.0)
    _rgba(ctx, ink, 0.6)
    ctx.move_to(17, 23)
    ctx.line_to(17, 33)
    ctx.move_to(17, 28)
    ctx.line_to(27, 25)
    ctx.stroke()
    for cx, cy in ((17, 23), (17, 33), (27, 25)):
        ctx.new_path()
        ctx.arc(cx, cy, 2.6, 0, 2 * math.pi)
        ctx.fill()


_GLYPHS.update({
    'pdf': _pdf, 'doc': _doc, 'sheet': _sheet, 'slides': _slides, 'code': _code, 'config': _config, 'ebook': _ebook,
    'font': _font, 'db': _db, 'package': _package, 'disk': _disk, 'exec': _exec,
    'folder-docs': _folder_badge(_b_docs), 'folder-music': _folder_badge(_b_music), 'folder-pics': _folder_badge(_b_pics),
    'folder-video': _folder_badge(_b_video), 'folder-dl': _folder_badge(_b_dl), 'folder-desktop': _folder_badge(_b_desktop),
    'folder-git': _folder_badge(_b_git),
})


# ---- more glyphs + the symlink badge --------------------------------------------------------------------------
def _markdown(ctx, fg, ink):
    _page(ctx, fg)
    _band_text(ctx, ink, 'M', 12.5, 33, 17.0)
    ctx.set_line_width(2.4)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)
    _rgba(ctx, ink, 0.65)
    ctx.move_to(30, 22)
    ctx.line_to(30, 32)
    ctx.stroke()
    ctx.move_to(26.5, 28.5)
    ctx.line_to(30, 32)
    ctx.line_to(33.5, 28.5)
    ctx.stroke()


def _log(ctx, fg, ink):
    _page(ctx, fg)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.set_line_width(2.0)
    _rgba(ctx, ink, 0.6)
    for y, x2 in ((18, 30), (23, 26), (28, 31), (33, 24)):
        ctx.move_to(19, y)
        ctx.line_to(x2, y)
        ctx.stroke()
        ctx.new_path()
        ctx.arc(15, y, 1.3, 0, 2 * math.pi)
        ctx.fill()


def _key(ctx, fg, ink):
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)
    ctx.set_line_width(4.6)
    _rgba(ctx, fg, 0.95)
    ctx.new_path()
    ctx.arc(15.5, 16.5, 8, 0, 2 * math.pi)
    ctx.stroke()
    ctx.move_to(21.5, 22.5)
    ctx.line_to(36, 37)
    ctx.stroke()
    ctx.move_to(30, 31)
    ctx.line_to(26, 35)
    ctx.stroke()
    ctx.move_to(34, 35)
    ctx.line_to(31, 38)
    ctx.stroke()


def _web(ctx, fg, ink):
    ctx.new_path()
    ctx.arc(22, 22, 16, 0, 2 * math.pi)
    _rgba(ctx, fg, 0.93)
    ctx.fill()
    ctx.set_line_width(1.8)
    _rgba(ctx, ink, 0.55)
    ctx.new_path()
    ctx.arc(22, 22, 16, 0, 2 * math.pi)
    ctx.stroke()
    ctx.move_to(6, 22)
    ctx.line_to(38, 22)
    ctx.stroke()
    ctx.save()
    ctx.translate(22, 22)
    ctx.scale(0.45, 1.0)
    ctx.new_path()
    ctx.arc(0, 0, 16, 0, 2 * math.pi)
    ctx.restore()
    ctx.stroke()


def _calendar(ctx, fg, ink):
    _rrect(ctx, 6, 8, 32, 30, 4)
    _rgba(ctx, fg, 0.95)
    ctx.fill()
    ctx.rectangle(6, 8, 32, 8)
    _rgba(ctx, ink, 0.45)
    ctx.fill()
    _rgba(ctx, ink, 0.6)
    for cx in (14, 22, 30):
        for cy in (23, 30):
            ctx.rectangle(cx - 2.2, cy - 2.2, 4.4, 4.4)
            ctx.fill()


def _contact(ctx, fg, ink):
    _rrect(ctx, 5, 9, 34, 26, 4)
    _rgba(ctx, fg, 0.93)
    ctx.fill()
    _rgba(ctx, ink, 0.55)
    ctx.new_path()
    ctx.arc(15, 20, 4, 0, 2 * math.pi)
    ctx.fill()
    ctx.new_path()
    ctx.arc(15, 33, 7, math.pi, 2 * math.pi)
    ctx.fill()
    ctx.set_line_width(2.0)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    for y, x2 in ((17, 34), (23, 34), (29, 30)):
        ctx.move_to(24, y)
        ctx.line_to(x2, y)
        ctx.stroke()


def _vector(ctx, fg, ink):
    _rrect(ctx, 6, 6, 32, 32, 4)
    _rgba(ctx, fg, 0.93)
    ctx.fill()
    ctx.set_line_width(2.2)
    _rgba(ctx, ink, 0.55)
    ctx.move_to(12, 32)
    ctx.curve_to(12, 12, 32, 36, 32, 14)
    ctx.stroke()
    for x, y in ((12, 32), (32, 14)):
        ctx.rectangle(x - 2.6, y - 2.6, 5.2, 5.2)
        ctx.fill()


def _model3d(ctx, fg, ink):
    ctx.set_line_width(3.0)
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    _rgba(ctx, fg, 0.95)
    _poly(ctx, [(22, 5), (37, 13.5), (37, 30.5), (22, 39), (7, 30.5), (7, 13.5)])
    ctx.stroke()
    ctx.move_to(7, 13.5)
    ctx.line_to(22, 22)
    ctx.line_to(37, 13.5)
    ctx.move_to(22, 22)
    ctx.line_to(22, 39)
    ctx.stroke()


def _torrent(ctx, fg, ink):
    ctx.new_path()
    ctx.arc(22, 22, 17, 0, 2 * math.pi)
    _rgba(ctx, fg, 0.93)
    ctx.fill()
    ctx.set_line_width(3.0)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)
    _rgba(ctx, ink, 0.6)
    ctx.move_to(22, 11)
    ctx.line_to(22, 30)
    ctx.stroke()
    ctx.move_to(14.5, 23)
    ctx.line_to(22, 30.5)
    ctx.line_to(29.5, 23)
    ctx.stroke()


def _subtitle(ctx, fg, ink):
    _rrect(ctx, 5, 9, 34, 26, 4)
    _rgba(ctx, fg, 0.93)
    ctx.fill()
    ctx.set_line_width(2.4)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    _rgba(ctx, ink, 0.6)
    ctx.move_to(11, 25)
    ctx.line_to(33, 25)
    ctx.stroke()
    ctx.move_to(15, 30)
    ctx.line_to(29, 30)
    ctx.stroke()


def _b_code(ctx, ink):
    ctx.set_line_width(2.2)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)
    _rgba(ctx, ink, 0.6)
    ctx.move_to(19, 23)
    ctx.line_to(14, 28.5)
    ctx.line_to(19, 34)
    ctx.stroke()
    ctx.move_to(25, 23)
    ctx.line_to(30, 28.5)
    ctx.line_to(25, 34)
    ctx.stroke()


def _b_share(ctx, ink):
    ctx.set_line_width(2.0)
    _rgba(ctx, ink, 0.6)
    ctx.move_to(16, 29)
    ctx.line_to(28, 23.5)
    ctx.move_to(16, 29)
    ctx.line_to(28, 34.5)
    ctx.stroke()
    for cx, cy in ((16, 29), (28, 23.5), (28, 34.5)):
        ctx.new_path()
        ctx.arc(cx, cy, 2.8, 0, 2 * math.pi)
        ctx.fill()


def _b_config(ctx, ink):
    ctx.set_line_width(2.2)
    _rgba(ctx, ink, 0.6)
    ctx.new_path()
    ctx.arc(22, 29, 4.2, 0, 2 * math.pi)
    ctx.stroke()
    for i in range(8):
        angle = i * math.pi / 4
        ctx.move_to(22 + 6.2 * math.cos(angle), 29 + 6.2 * math.sin(angle))
        ctx.line_to(22 + 8.4 * math.cos(angle), 29 + 8.4 * math.sin(angle))
        ctx.stroke()


def _b_lock(ctx, ink):
    _rgba(ctx, ink, 0.6)
    _rrect(ctx, 16.5, 28, 11, 8, 1.8)
    ctx.fill()
    ctx.set_line_width(2.0)
    ctx.new_path()
    ctx.arc(22, 27, 3.8, math.pi, 2 * math.pi)
    ctx.stroke()


def _b_cloud(ctx, ink):
    _rgba(ctx, ink, 0.55)
    ctx.new_path()
    ctx.arc(18, 31, 4.2, 0, 2 * math.pi)
    ctx.fill()
    ctx.new_path()
    ctx.arc(24, 28.5, 5.4, 0, 2 * math.pi)
    ctx.fill()
    ctx.new_path()
    ctx.arc(29.5, 31.5, 3.8, 0, 2 * math.pi)
    ctx.fill()
    ctx.rectangle(18, 31, 11.5, 4.2)
    ctx.fill()


_GLYPHS.update({
    'markdown': _markdown, 'log': _log, 'key': _key, 'web': _web, 'calendar': _calendar, 'contact': _contact,
    'vector': _vector, 'model3d': _model3d, 'torrent': _torrent, 'subtitle': _subtitle,
    'folder-code': _folder_badge(_b_code), 'folder-share': _folder_badge(_b_share), 'folder-config': _folder_badge(_b_config),
    'folder-lock': _folder_badge(_b_lock), 'folder-cloud': _folder_badge(_b_cloud),
})


# ---- more glyphs ----------------------------------------------------------------------------------------------------
def _notebook(ctx, fg, ink):
    _rrect(ctx, 8, 6, 28, 33, 3.5)
    _rgba(ctx, fg, 0.95)
    ctx.fill()
    _rgba(ctx, ink, 0.5)
    for y in (13, 20, 27, 34):
        ctx.new_path()
        ctx.arc(8, y, 2.2, 0, 2 * math.pi)
        ctx.fill()
    ctx.set_line_width(2.0)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.move_to(17, 15)
    ctx.line_to(30, 15)
    ctx.move_to(17, 22)
    ctx.line_to(30, 22)
    ctx.move_to(17, 29)
    ctx.line_to(25, 29)
    ctx.stroke()


def _design(ctx, fg, ink):
    ctx.new_path()
    ctx.arc(22, 22, 17, 0, 2 * math.pi)
    _rgba(ctx, fg, 0.93)
    ctx.fill()
    for cx, cy, alpha in ((15, 18, 0.6), (24, 14, 0.45), (30, 22, 0.6), (26, 31, 0.45)):
        ctx.new_path()
        ctx.arc(cx, cy, 3.2, 0, 2 * math.pi)
        _rgba(ctx, ink, alpha)
        ctx.fill()


def _playlist(ctx, fg, ink):
    _page(ctx, fg)
    ctx.set_line_width(2.0)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    _rgba(ctx, ink, 0.6)
    for y, x2 in ((18, 30), (24, 30), (30, 24)):
        ctx.move_to(14, y)
        ctx.line_to(x2, y)
        ctx.stroke()
    _poly(ctx, [(26, 28), (26, 36), (32, 32)])
    ctx.fill()


def _backup(ctx, fg, ink):
    _page(ctx, fg)
    ctx.set_line_width(2.4)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)
    _rgba(ctx, ink, 0.6)
    ctx.new_path()
    ctx.arc(22, 26, 7, 0.6, 2 * math.pi - 0.9)
    ctx.stroke()
    _poly(ctx, [(27.5, 16.5), (31, 22), (24, 22)])
    ctx.fill()


def _library(ctx, fg, ink):
    for x, w, alpha in ((6, 8, 0.95), (16, 8, 0.8), (26, 12, 0.65)):
        _rrect(ctx, x, 8, w, 30, 2)
        _rgba(ctx, fg, alpha)
        ctx.fill()
    _rgba(ctx, ink, 0.45)
    ctx.rectangle(7.5, 12, 5, 2.4)
    ctx.fill()
    ctx.rectangle(17.5, 12, 5, 2.4)
    ctx.fill()


def _launcher(ctx, fg, ink):
    _rrect(ctx, 6, 6, 32, 32, 8)
    _rgba(ctx, fg, 0.93)
    ctx.fill()
    _rgba(ctx, ink, 0.6)
    _poly(ctx, [(17, 13), (17, 31), (32, 22)])
    ctx.fill()


def _cad(ctx, fg, ink):
    _page(ctx, fg)
    ctx.set_line_width(1.8)
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)
    _rgba(ctx, ink, 0.6)
    ctx.rectangle(13, 20, 14, 11)
    ctx.stroke()
    ctx.move_to(13, 20)
    ctx.line_to(18, 15)
    ctx.line_to(32, 15)
    ctx.line_to(27, 20)
    ctx.move_to(27, 31)
    ctx.line_to(32, 26)
    ctx.line_to(32, 15)
    ctx.stroke()


def _raw(ctx, fg, ink):
    _rrect(ctx, 5, 11, 34, 25, 4.5)
    _rgba(ctx, fg, 0.93)
    ctx.fill()
    ctx.rectangle(14, 7, 9, 5)
    ctx.fill()
    ctx.new_path()
    ctx.arc(22, 23.5, 7.5, 0, 2 * math.pi)
    _rgba(ctx, ink, 0.55)
    ctx.fill()
    ctx.new_path()
    ctx.arc(22, 23.5, 3.4, 0, 2 * math.pi)
    _rgba(ctx, fg, 0.9)
    ctx.fill()


def _encrypted(ctx, fg, ink):
    _page(ctx, fg)
    _rgba(ctx, ink, 0.6)
    _rrect(ctx, 15, 25, 14, 10, 2)
    ctx.fill()
    ctx.set_line_width(2.2)
    ctx.new_path()
    ctx.arc(22, 24.5, 4.6, math.pi, 2 * math.pi)
    ctx.stroke()


def _animation(ctx, fg, ink):
    _rrect(ctx, 5, 8, 34, 28, 4.5)
    _rgba(ctx, fg, 0.93)
    ctx.fill()
    ctx.new_path()
    ctx.arc(22, 22, 8, 0, 2 * math.pi)
    _rgba(ctx, ink, 0.5)
    ctx.fill()
    _rgba(ctx, fg, 0.95)
    _poly(ctx, [(19.5, 17.5), (19.5, 26.5), (27, 22)])
    ctx.fill()


def _container(ctx, fg, ink):
    _rgba(ctx, fg, 0.95)
    for row, count in ((0, 3), (1, 4)):
        for i in range(count):
            x = 6 + i * 8 + (0 if count == 4 else 4)
            ctx.rectangle(x, 18 + row * 7.5, 6.5, 6)
            ctx.fill()
    _rrect(ctx, 5, 28, 34, 9, 4.5)
    _rgba(ctx, fg, 0.7)
    ctx.fill()
    _rgba(ctx, ink, 0.5)
    ctx.new_path()
    ctx.arc(14, 32.5, 1.6, 0, 2 * math.pi)
    ctx.fill()


_GLYPHS.update({
    'notebook': _notebook, 'design': _design, 'playlist': _playlist, 'backup': _backup, 'library': _library, 'launcher': _launcher,
    'cad': _cad, 'raw': _raw, 'encrypted': _encrypted, 'animation': _animation, 'container': _container,
})


# ---- language / archive / media badges and a few new shapes ----------------------------------------------
def _labelled(text):
    """A document page with a coloured band carrying the short file-type label (PY, ZIP, MP3 ...)."""
    def glyph(ctx, fg, ink):
        _page(ctx, fg)
        _rrect(ctx, 7, 20, 30, 14, 2.5)
        _rgba(ctx, ink, 0.6)
        ctx.fill()
        ctx.select_font_face('Sans', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        ctx.set_font_size(10.0)
        width = ctx.text_extents(text)[2]
        ctx.set_font_size(10.0 * min(1.0, 25.0 / max(1.0, width)))
        x_bearing, y_bearing, width, height = tuple(ctx.text_extents(text))[:4]
        _rgba(ctx, fg, 1.0)
        ctx.move_to(22 - width / 2 - x_bearing, 27 - height / 2 - y_bearing)
        ctx.show_text(text)
    return glyph


LABELLED = {   # glyph -> (label, base kind used for the tile colour / filters)
    'py': ('PY', 'text'), 'js': ('JS', 'text'), 'ts': ('TS', 'text'), 'c': ('C', 'text'), 'cpp': ('C++', 'text'),
    'rs': ('RS', 'text'), 'go': ('GO', 'text'), 'java': ('JAVA', 'text'), 'rb': ('RB', 'text'), 'php': ('PHP', 'text'),
    'css': ('CSS', 'text'), 'json': ('JSON', 'text'), 'yaml': ('YAML', 'text'), 'xml': ('XML', 'text'), 'kt': ('KT', 'text'),
    'cs': ('C#', 'text'), 'swift': ('SWIFT', 'text'), 'lua': ('LUA', 'text'), 'sql': ('SQL', 'text'), 'tex': ('TEX', 'text'),
    'csv': ('CSV', 'text'), 'txt': ('TXT', 'text'), 'toml': ('TOML', 'text'), 'ini': ('INI', 'text'),
    'zip': ('ZIP', 'archive'), 'tar': ('TAR', 'archive'), 'gz': ('GZ', 'archive'), '7z': ('7Z', 'archive'),
    'rar': ('RAR', 'archive'), 'xz': ('XZ', 'archive'),
    'deb': ('DEB', 'archive'), 'rpm': ('RPM', 'archive'), 'apk': ('APK', 'archive'), 'exe': ('EXE', 'file'), 'jar': ('JAR', 'archive'),
    'mp3': ('MP3', 'audio'), 'flac': ('FLAC', 'audio'), 'wav': ('WAV', 'audio'), 'ogg': ('OGG', 'audio'),
    'mp4': ('MP4', 'video'), 'mkv': ('MKV', 'video'), 'webm': ('WEBM', 'video'),
    'png': ('PNG', 'image'), 'jpg': ('JPG', 'image'), 'webp': ('WEBP', 'image'), 'ico': ('ICO', 'image'),
}
_GLYPHS.update({name: _labelled(label) for name, (label, _base) in LABELLED.items()})


def _terminal(ctx, fg, ink):
    _rrect(ctx, 4, 8, 36, 28, 4)
    _rgba(ctx, fg, 0.95)
    ctx.fill()
    ctx.set_line_width(3.0)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)
    _rgba(ctx, ink, 0.7)
    ctx.move_to(11, 17)
    ctx.line_to(18, 22.5)
    ctx.line_to(11, 28)
    ctx.stroke()
    ctx.move_to(21, 29)
    ctx.line_to(31, 29)
    ctx.stroke()


def _diff(ctx, fg, ink):
    _page(ctx, fg)
    ctx.set_line_width(2.8)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    _rgba(ctx, ink, 0.65)
    ctx.move_to(14, 20)
    ctx.line_to(22, 20)
    ctx.move_to(18, 16)
    ctx.line_to(18, 24)
    ctx.move_to(14, 31)
    ctx.line_to(30, 31)
    ctx.stroke()


def _make(ctx, fg, ink):
    ctx.save()
    ctx.translate(22, 22)
    _rgba(ctx, fg, 0.95)
    for i in range(8):
        ctx.save()
        ctx.rotate(i * math.pi / 4)
        _rrect(ctx, -3.6, -17, 7.2, 8, 1.6)
        ctx.fill()
        ctx.restore()
    ctx.new_path()
    ctx.arc(0, 0, 12.5, 0, 2 * math.pi)
    ctx.fill()
    ctx.new_path()
    ctx.arc(0, 0, 5, 0, 2 * math.pi)
    _rgba(ctx, ink, 0.6)
    ctx.fill()
    ctx.restore()


def _vmdisk(ctx, fg, ink):
    _poly(ctx, [(22, 4), (39, 13), (39, 31), (22, 40), (5, 31), (5, 13)])
    _rgba(ctx, fg, 0.95)
    ctx.fill()
    ctx.set_line_width(2.2)
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)
    _rgba(ctx, ink, 0.55)
    ctx.move_to(5, 13)
    ctx.line_to(22, 22)
    ctx.line_to(39, 13)
    ctx.move_to(22, 22)
    ctx.line_to(22, 40)
    ctx.stroke()


def _vault(ctx, fg, ink):
    ctx.set_line_width(4.2)
    _rgba(ctx, fg, 0.9)
    ctx.new_path()
    ctx.arc(22, 17, 8.5, math.pi, 2 * math.pi)
    ctx.stroke()
    _rrect(ctx, 8, 17, 28, 22, 4)
    _rgba(ctx, fg, 0.96)
    ctx.fill()
    _rgba(ctx, ink, 0.6)
    ctx.new_path()
    ctx.arc(22, 26.5, 3.4, 0, 2 * math.pi)
    ctx.fill()
    _rrect(ctx, 20.6, 27, 2.8, 7, 1.2)
    ctx.fill()


def _geo(ctx, fg, ink):
    _poly(ctx, [(11.6, 24), (22, 41), (32.4, 24)])
    _rgba(ctx, fg, 0.95)
    ctx.fill()
    ctx.new_path()
    ctx.arc(22, 17, 12, 0, 2 * math.pi)
    ctx.fill()
    ctx.new_path()
    ctx.arc(22, 17, 4.6, 0, 2 * math.pi)
    _rgba(ctx, ink, 0.6)
    ctx.fill()


def _email(ctx, fg, ink):
    _rrect(ctx, 4, 10, 36, 25, 4)
    _rgba(ctx, fg, 0.95)
    ctx.fill()
    ctx.set_line_width(2.4)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)
    _rgba(ctx, ink, 0.55)
    ctx.move_to(7, 14)
    ctx.line_to(22, 25)
    ctx.line_to(37, 14)
    ctx.stroke()


def _dataset(ctx, fg, ink):
    _page(ctx, fg)
    _rgba(ctx, ink, 0.6)
    for x, y, h in ((14, 28, 7), (21, 22, 13), (28, 16, 19)):
        _rrect(ctx, x, y, 4.4, h, 1.2)
        ctx.fill()


def _neural(ctx, fg, ink):
    left, mid, right = [(8, 13), (8, 31)], [(22, 9), (22, 22), (22, 35)], [(36, 22)]
    ctx.set_line_width(1.8)
    _rgba(ctx, fg, 0.55)
    for a in left:
        for b in mid:
            ctx.move_to(*a)
            ctx.line_to(*b)
    for a in mid:
        ctx.move_to(*a)
        ctx.line_to(*right[0])
    ctx.stroke()
    _rgba(ctx, fg, 0.97)
    for x, y in left + mid + right:
        ctx.new_path()
        ctx.arc(x, y, 4.2, 0, 2 * math.pi)
        ctx.fill()


def _rom(ctx, fg, ink):
    _rrect(ctx, 9, 4, 26, 36, 3.5)
    _rgba(ctx, fg, 0.95)
    ctx.fill()
    _rrect(ctx, 13, 8, 18, 15, 2)
    _rgba(ctx, ink, 0.45)
    ctx.fill()
    _rrect(ctx, 14, 31, 16, 6, 1.5)
    _rgba(ctx, ink, 0.6)
    ctx.fill()
    ctx.set_line_width(1.6)
    for x in (17, 22, 27):
        ctx.move_to(x, 31)
        ctx.line_to(x, 37)
    ctx.stroke()


_GLYPHS.update({'terminal': _terminal, 'diff': _diff, 'make': _make, 'vmdisk': _vmdisk, 'vault': _vault, 'geo': _geo,
                'email': _email, 'dataset': _dataset, 'neural': _neural, 'rom': _rom})


def _b_games(ctx, ink):
    ctx.set_line_width(2.0)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    _rgba(ctx, ink, 0.6)
    _rrect(ctx, 12.5, 24, 19, 11, 5)
    ctx.stroke()
    ctx.move_to(17, 29.5)
    ctx.line_to(21, 29.5)
    ctx.move_to(19, 27.5)
    ctx.line_to(19, 31.5)
    ctx.stroke()
    for x, y in ((26, 28), (28.5, 31)):
        ctx.new_path()
        ctx.arc(x, y, 1.3, 0, 2 * math.pi)
        ctx.fill()


def _b_books(ctx, ink):
    _rgba(ctx, ink, 0.6)
    for x, h in ((14, 10), (19.5, 12), (25, 9)):
        _rrect(ctx, x, 35 - h, 4.4, h, 1)
        ctx.fill()


def _b_backup(ctx, ink):
    ctx.set_line_width(2.2)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    _rgba(ctx, ink, 0.6)
    ctx.new_path()
    ctx.arc(22, 29, 6.5, math.radians(40), math.radians(320))
    ctx.stroke()
    _poly(ctx, [(26.5, 22.5), (31, 25.5), (25, 27.5)])
    ctx.fill()


def _b_mail(ctx, ink):
    ctx.set_line_width(2.0)
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)
    _rgba(ctx, ink, 0.6)
    _rrect(ctx, 13, 24, 18, 11, 2)
    ctx.stroke()
    ctx.move_to(13.5, 25)
    ctx.line_to(22, 31)
    ctx.line_to(30.5, 25)
    ctx.stroke()


def _b_apps(ctx, ink):
    _rgba(ctx, ink, 0.6)
    for x in (14.5, 23):
        for y in (23.5, 30.5):
            _rrect(ctx, x, y, 6.5, 5.5, 1.4)
            ctx.fill()


_GLYPHS.update({'folder-games': _folder_badge(_b_games), 'folder-books': _folder_badge(_b_books),
                'folder-backup': _folder_badge(_b_backup), 'folder-mail': _folder_badge(_b_mail),
                'folder-apps': _folder_badge(_b_apps)})


def _link_badge(ctx, fg, ink):
    """Small round arrow at the bottom-right corner: this item is a symbolic link."""
    ctx.new_path()
    ctx.arc(34, 34, 8, 0, 2 * math.pi)
    _rgba(ctx, ink, 0.92)
    ctx.fill()
    ctx.set_line_width(2.2)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)
    _rgba(ctx, fg, 1.0)
    ctx.move_to(29.5, 38.5)
    ctx.line_to(38, 30)
    ctx.stroke()
    ctx.move_to(32, 29.8)
    ctx.line_to(38.2, 29.8)
    ctx.line_to(38.2, 36)
    ctx.stroke()


def draw_icon(ctx, kind, cx, cy, size, fg, ink, openness=0.0):
    """Draw the glyph for `kind` centred at (cx, cy), `size` pixels square. `openness` (0..1) only affects folders."""
    name, _plus, badge = kind.partition('+')
    glyph = _GLYPHS.get(name, _file)
    ctx.save()
    ctx.translate(cx - size / 2, cy - size / 2)
    ctx.scale(size / 44, size / 44)
    if openness > 0 and (name == 'folder' or name.startswith('folder-') or name == 'place'):
        glyph(ctx, fg, ink, openness)
    else:
        glyph(ctx, fg, ink)
    if badge == 'link':
        _link_badge(ctx, fg, ink)
    ctx.restore()
