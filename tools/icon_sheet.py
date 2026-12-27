#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Renders every fallback glyph (hivemanager/fallbackicons.py) into one PNG contact sheet WITHOUT GTK or pycairo, using a tiny
# PIL-backed drawing context. It lets a developer look at the drawings on a machine without GTK (CI, a container).
#   python3 tools/icon_sheet.py [out.png] [size=64]
# Needs Pillow. Approximation only: flat caps, no anti-aliasing beyond 4x supersampling.

import math
import os
import sys
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PIL import Image, ImageDraw  # noqa: E402


class PilContext:
    def __init__(self, draw, scale_up):
        self.draw = draw
        self.k = scale_up
        self.stack = []
        self.sx = self.sy = 1.0
        self.tx = self.ty = 0.0
        self.rgba = (255, 255, 255, 255)
        self.width = 1.5
        self.dash = None
        self.subpaths = []
        self.current = None

    # transform -----------------------------------------------------------------------------------------------------------
    def save(self):
        self.stack.append((self.sx, self.sy, self.tx, self.ty, self.rgba, self.width, self.dash))

    def restore(self):
        self.sx, self.sy, self.tx, self.ty, self.rgba, self.width, self.dash = self.stack.pop()

    def translate(self, x, y):
        self.tx += x * self.sx
        self.ty += y * self.sy

    def scale(self, x, y):
        self.sx *= x
        self.sy *= y

    def _pt(self, x, y):
        return ((x * self.sx + self.tx) * self.k, (y * self.sy + self.ty) * self.k)

    # state ---------------------------------------------------------------------------------------------------------------
    def set_source_rgba(self, r, g, b, a):
        self.rgba = (int(r * 255), int(g * 255), int(b * 255), int(a * 255))

    def set_line_width(self, w):
        self.width = w

    def set_line_cap(self, _v):
        pass

    def set_line_join(self, _v):
        pass

    def set_dash(self, dashes, _offset=0):
        self.dash = list(dashes) or None

    # path ----------------------------------------------------------------------------------------------------------------
    def new_path(self):
        self.subpaths, self.current = [], None

    def new_sub_path(self):
        self.current = None

    def move_to(self, x, y):
        self.current = [self._pt(x, y)]
        self.subpaths.append(self.current)

    def line_to(self, x, y):
        if self.current is None:
            self.move_to(x, y)
        else:
            self.current.append(self._pt(x, y))

    def close_path(self):
        if self.current:
            self.current.append(self.current[0])
            self.current = None

    def curve_to(self, x1, y1, x2, y2, x3, y3):
        if not self.current:
            return
        (x0, y0) = self.current[-1]
        p1, p2, p3 = self._pt(x1, y1), self._pt(x2, y2), self._pt(x3, y3)
        for i in range(1, 17):
            t = i / 16
            a, b, c, d = (1 - t) ** 3, 3 * (1 - t) ** 2 * t, 3 * (1 - t) * t * t, t ** 3
            self.current.append((a * x0 + b * p1[0] + c * p2[0] + d * p3[0], a * y0 + b * p1[1] + c * p2[1] + d * p3[1]))

    def arc(self, cx, cy, r, a0, a1):
        steps = max(8, int(abs(a1 - a0) / (math.pi / 16)))
        points = [self._pt(cx + r * math.cos(a0 + (a1 - a0) * i / steps), cy + r * math.sin(a0 + (a1 - a0) * i / steps))
                  for i in range(steps + 1)]
        if self.current is None:
            self.current = points
            self.subpaths.append(self.current)
        else:
            self.current.extend(points)

    # painting ------------------------------------------------------------------------------------------------------------
    def stroke(self):
        width = max(1, round(self.width * abs(self.sx) * self.k))
        for points in self.subpaths:
            if len(points) > 1:
                if self.dash:
                    self._dashed(points, width)
                else:
                    self.draw.line(points, fill=self.rgba, width=width, joint='curve')
                    for p in (points[0], points[-1]):
                        self.draw.ellipse((p[0] - width / 2, p[1] - width / 2, p[0] + width / 2, p[1] + width / 2), fill=self.rgba)
        self.new_path()

    def _dashed(self, points, width):
        on = self.dash[0] * abs(self.sx) * self.k
        off = (self.dash[1] if len(self.dash) > 1 else self.dash[0]) * abs(self.sx) * self.k
        drawing, left = True, on
        for (x0, y0), (x1, y1) in zip(points, points[1:]):
            length = math.hypot(x1 - x0, y1 - y0)
            done = 0.0
            while done < length:
                step = min(left, length - done)
                if drawing:
                    a, b = done / length, (done + step) / length
                    self.draw.line((x0 + (x1 - x0) * a, y0 + (y1 - y0) * a, x0 + (x1 - x0) * b, y0 + (y1 - y0) * b), fill=self.rgba, width=width)
                done += step
                left -= step
                if left <= 1e-6:
                    drawing = not drawing
                    left = on if drawing else off

    def fill(self):
        for points in self.subpaths:
            if len(points) > 2:
                self.draw.polygon(points, fill=self.rgba)
        self.new_path()


def main():
    fake = types.ModuleType('cairo')
    fake.LINE_CAP_ROUND = fake.LINE_JOIN_ROUND = 1
    sys.modules.setdefault('cairo', fake)
    for name in ('gi', 'gi.repository'):                      # fallbackicons imports Gtk for its widgets; only the drawings are used here
        if name not in sys.modules:
            try:
                __import__(name)
            except ImportError:
                sys.modules[name] = types.ModuleType(name)
    try:
        from hivemanager import fallbackicons
    except Exception:
        sys.path.insert(0, os.path.join(ROOT, 'tests'))
        import _fakes
        _fakes.install_cairo()
        _fakes.install_gtk() if hasattr(_fakes, 'install_gtk') else None
        from hivemanager import fallbackicons
    out = sys.argv[1] if len(sys.argv) > 1 else '/tmp/icon_sheet.png'
    size = int(sys.argv[2]) if len(sys.argv) > 2 else 64
    names = sorted(fallbackicons.GLYPHS)
    cols = 10
    rows = (len(names) + cols - 1) // cols
    cell = size + 34
    image = Image.new('RGBA', (cols * cell, rows * cell), (30, 32, 40, 255))
    draw = ImageDraw.Draw(image)
    for index, name in enumerate(names):
        x, y = (index % cols) * cell + 17, (index // cols) * cell + 8
        layer = Image.new('RGBA', (size * 4, size * 4), (0, 0, 0, 0))
        ctx = PilContext(ImageDraw.Draw(layer), 4)
        fallbackicons.GLYPHS[name]
        ctx.save()
        ctx.scale(size / 16.0, size / 16.0)
        ctx.set_source_rgba(0.92, 0.93, 0.96, 1.0)
        ctx.set_line_width(fallbackicons.LINE)
        fallbackicons.GLYPHS[name](ctx)
        ctx.restore()
        image.alpha_composite(layer.resize((size, size), Image.LANCZOS), (x, y))
        draw.text((x - 8, y + size + 6), name[:14], fill=(150, 156, 170, 255))
    image.save(out)
    print(f'{len(names)} glyphs -> {out}')


if __name__ == '__main__':
    main()
