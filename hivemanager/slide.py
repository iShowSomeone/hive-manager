# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Smooth re-arrangement of rows / tiles while searching, for List, Grid and Columns like the honeycomb already had.
# A Gtk.ListView only keeps the rows that are on screen, so nothing can be "moved": instead every row that is still in the result
# starts displaced to where it WAS (FLIP technique) and glides to its new place; rows that are new fade in. The displacement is
# drawn in the row's own snapshot, so no layout work happens per frame.

import math

import gi

gi.require_version('Gtk', '4.0')
from gi.repository import Gtk  # noqa: E402

try:
    gi.require_version('Graphene', '1.0')
    from gi.repository import Graphene  # noqa: E402
except (ValueError, ImportError):
    Graphene = None

SLIDE_RATE = 16.0        # 1/s of the exponential glide (about 0.2 s to settle)
SLIDE_WINDOW = 0.4       # seconds after a search change in which freshly bound rows may slide


class SlideBox(Gtk.Box):
    """A Gtk.Box (row or tile) that can be drawn displaced by (dx, dy) and glides back to 0."""
    __gtype_name__ = 'HiveSlideBox'

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.dx = 0.0
        self.dy = 0.0
        self._tick = 0
        self._last = 0

    def do_snapshot(self, snapshot):
        if (self.dx or self.dy) and Graphene is not None:
            snapshot.save()
            snapshot.translate(Graphene.Point().init(self.dx, self.dy))
            Gtk.Box.do_snapshot(self, snapshot)
            snapshot.restore()
        else:
            Gtk.Box.do_snapshot(self, snapshot)

    def glide_from(self, dx, dy):
        """Start displaced by (dx, dy) and ease back to the real place."""
        self.dx, self.dy = float(dx), float(dy)
        self._last = 0
        if not (self.dx or self.dy):
            self.queue_draw()
            return
        if not self._tick:
            self._tick = self.add_tick_callback(self._step)
        self.queue_draw()

    def settle(self):
        self.dx = self.dy = 0.0
        if self._tick:
            self.remove_tick_callback(self._tick)
            self._tick = 0
        self.queue_draw()

    def _step(self, _widget, clock):
        now = clock.get_frame_time()
        dt = min(0.05, (now - self._last) / 1e6) if self._last else 1.0 / 60
        self._last = now
        keep = math.exp(-SLIDE_RATE * dt)
        self.dx *= keep
        self.dy *= keep
        if abs(self.dx) < 0.4 and abs(self.dy) < 0.4:
            self.dx = self.dy = 0.0
            self._tick = 0
            self.queue_draw()
            return False
        self.queue_draw()
        return True

    def do_unmap(self):
        self.settle()
        Gtk.Box.do_unmap(self)
