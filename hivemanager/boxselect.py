# The selection box of the grid and list views, as in Windows: drag from a gap or from empty space and the files it touches light up
# while the button is still down. It replaces GTK's rubber band, which took presses that should have dragged a file.
#
# One rule, applied once, when the button goes down: on a file -> the file drag (listview.py) has it; anywhere else -> the box.
import math

import gi

gi.require_version('Gtk', '4.0')
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from . import themes  # noqa: E402

THRESHOLD = 4            # px of movement before a press becomes a box (less is a click)
EDGE = 28                # px from the top or bottom in which the list scrolls by itself


def box_hits(box, count, columns, origin, pitch, size):
    """Positions of the items touched by `box` (x0, y0, x1, y1). Items are laid out in `columns` columns: item (column, row) is the
    rectangle at origin + (column, row) * pitch with `size`. All in content coordinates, so scrolled-away items count too."""
    x0, y0, x1, y1 = box
    (ox, oy), (px, py), (w, h) = origin, pitch, size
    if count <= 0 or px <= 0 or py <= 0:
        return []
    first_row, last_row = max(0, math.floor((y0 - oy - h) / py)), min((count - 1) // columns, math.floor((y1 - oy) / py))
    hits = []
    for row in range(first_row, last_row + 1):
        if not (oy + row * py < y1 and oy + row * py + h > y0):
            continue
        for column in range(columns):
            position = row * columns + column
            if position < count and ox + column * px < x1 and ox + column * px + w > x0:
                hits.append(position)
    return hits


class BoxSelect:
    """Mixed into ListBrowser. Uses its view, scroller, _bound, _order, _entry_at, _sel_get, _sel_set and, in the grid, columns()."""

    def _build_box(self):
        """Returns the widget to show in place of the scroller: the scroller with the box drawn over it."""
        self._box = None
        self._box_timer = 0
        if hasattr(self.view, 'set_enable_rubberband'):
            self.view.set_enable_rubberband(False)
        drag = Gtk.GestureDrag.new()
        drag.set_button(1)
        drag.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        drag.connect('drag-begin', self._box_begin)
        drag.connect('drag-update', self._box_update)
        drag.connect('drag-end', self._box_end)
        drag.connect('cancel', lambda gesture, _sequence: self._box_end(gesture, 0, 0))
        self.view.add_controller(drag)
        self._box_area = Gtk.DrawingArea()
        self._box_area.set_can_target(False)                   # it only shows the box; the pointer goes to the files
        self._box_area.set_draw_func(self._box_draw)
        overlay = Gtk.Overlay()
        overlay.set_hexpand(True)
        overlay.set_vexpand(True)
        overlay.set_child(self.scroller)
        overlay.add_overlay(self._box_area)
        return overlay

    def _scroll(self):
        adjustment = self.scroller.get_vadjustment()
        return adjustment.get_value() if adjustment is not None else 0

    def _box_begin(self, gesture, x, y):
        self._box = None
        if self._entry_at(x, y) is not None:
            gesture.set_state(Gtk.EventSequenceState.DENIED)    # a file: dragging it is the drag source's job
            return
        state = gesture.get_current_event_state()
        self._box = {'x': x, 'y': y + self._scroll(), 'px': x, 'py': y, 'active': False, 'before': set(self._sel_get()),
                     'toggle': bool(state & Gdk.ModifierType.CONTROL_MASK), 'add': bool(state & Gdk.ModifierType.SHIFT_MASK)}

    def _box_update(self, gesture, dx, dy):
        box = self._box
        if box is None:
            return
        if not box['active']:
            if max(abs(dx), abs(dy)) < THRESHOLD:
                return
            box['active'] = True
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        box['px'], box['py'] = box['x'] + dx, box['y'] - box.setdefault('start_scroll', self._scroll()) + dy
        self._box_apply()
        height = self.view.get_height()
        if (box['py'] < EDGE or box['py'] > height - EDGE) and not self._box_timer:
            self._box_timer = GLib.timeout_add(30, self._box_autoscroll)

    def _box_autoscroll(self):
        box, adjustment = self._box, self.scroller.get_vadjustment()
        if box is None or adjustment is None:
            self._box_timer = 0
            return GLib.SOURCE_REMOVE
        height = self.view.get_height()
        step = min(0, box['py'] - EDGE) or max(0, box['py'] - (height - EDGE))
        if not step:
            self._box_timer = 0
            return GLib.SOURCE_REMOVE
        adjustment.set_value(adjustment.get_value() + max(-40, min(40, step)))
        self._box_apply()
        return GLib.SOURCE_CONTINUE

    def _box_rect(self):
        box = self._box
        x0, x1 = sorted((box['x'], box['px']))
        y0, y1 = sorted((box['y'], box['py'] + self._scroll()))
        return x0, y0, x1, y1

    def _box_layout(self):
        """(columns, origin, pitch, size) worked out from the items on screen, or None when there are none."""
        index = {id(entry): n for n, entry in enumerate(self._order)}
        seen = {}
        for widget, item in self._bound.items():
            cell = widget.get_parent()
            position = index.get(id(item.entry))
            if position is None or cell is None or not cell.get_mapped():
                continue
            found, bounds = cell.compute_bounds(self.view)
            if found:
                seen[position] = (bounds.get_x(), bounds.get_y() + self._scroll(), bounds.get_width(), bounds.get_height())
        if not seen:
            return None
        columns = max(1, self.columns()) if hasattr(self, 'columns') else 1      # a list is one column
        first = min(seen)
        x, y, w, h = seen[first]
        column, row = first % columns, first // columns
        px = next(((sx - x) / (n % columns - column) for n, (sx, _y, _w, _h) in seen.items() if n % columns != column), w)
        py = next(((sy - y) / (n // columns - row) for n, (_x, sy, _w, _h) in seen.items() if n // columns != row), h + 2)
        return columns, (x - column * px, y - row * py), (px, py), (w, h)

    def _box_apply(self):
        layout = self._box_layout()
        if layout is not None:
            hits = set(box_hits(self._box_rect(), len(self._order), *layout))
            before = self._box['before']
            wanted = before ^ hits if self._box['toggle'] else before | hits if self._box['add'] else hits
            if wanted != set(self._sel_get()):
                self._sel_set(sorted(wanted), emit=False)       # lights up now; the rest of the window hears of it on release
        self._box_area.queue_draw()

    def _box_end(self, _gesture, _dx, _dy):
        box, self._box = self._box, None
        if self._box_timer:
            GLib.source_remove(self._box_timer)
            self._box_timer = 0
        if box is not None and box['active']:
            self._box_area.queue_draw()
            self._emit_selection(programmatic=False)

    def _box_draw(self, area, cr, _width, _height):
        if self._box is None or not self._box['active']:
            return
        x0, y0, x1, y1 = self._box_rect()
        scroll = self._scroll()
        found, origin = self.view.compute_bounds(area)
        if not found:
            return
        colour = Gdk.RGBA()                                     # the chosen accent, else the theme's
        if not colour.parse(str(self.options.get('accent_color') or themes.THEMES.get(self.options.get('theme'), {}).get('accent', ''))):
            colour.parse('#5a9bff')
        red, green, blue = colour.red, colour.green, colour.blue
        cr.rectangle(origin.get_x() + x0 + 0.5, origin.get_y() + y0 - scroll + 0.5, x1 - x0, y1 - y0)
        cr.set_source_rgba(red, green, blue, 0.18)
        cr.fill_preserve()
        cr.set_source_rgba(red, green, blue, 0.9)
        cr.set_line_width(1)
        cr.stroke()
