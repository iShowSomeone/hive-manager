# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# ClickBox: a button-like row made from a plain Gtk.Box. Themes give Gtk.Button a padding / min-height of their own (about
# 36 px tall on common GTK themes) that app CSS cannot always override, which made menus, crumbs and sidebar rows far
# taller than intended. A Box has no theme sizing, so only our own CSS (.hive-menu-item, .hive-place ...) decides its size.

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Gdk', '4.0')
from gi.repository import Gdk, Gtk, Pango  # noqa: E402


class ClickBox(Gtk.Box):
    """Button-like row. Clicks are read from the raw button events (Gtk.EventControllerLegacy) and NOT from Gtk.GestureClick:
    a GestureClick silently discards a press when the pointer drifts further than gtk-double-click-distance before the
    release, or when a parent ScrolledWindow / drag source claims the sequence. Both happen constantly with a touchpad or a
    quick flick, and made sidebar rows and menu items 'ignore' clicks. Here a press arms the row and the release fires it as
    long as the pointer is still over the row, however far it moved on the way."""
    __gtype_name__ = 'HiveClickBox'

    def __init__(self, orientation=Gtk.Orientation.HORIZONTAL, spacing=0, on_click=None):
        super().__init__(orientation=orientation, spacing=spacing)
        self.on_click = on_click or (lambda _box: None)
        self._armed = False
        self._inside = False
        self.set_focusable(True)
        self.set_focus_on_click(False)       # a mouse click must not leave a focus ring behind; Tab / arrows still reach it
        self._legacy_ok = False              # set once the raw controller delivers a usable event (see _event / _fallback_released)
        raw = Gtk.EventControllerLegacy.new()
        raw.connect('event', self._event)
        self.add_controller(raw)
        # Safety net: on some PyGObject builds the 'event' signal hands the handler None instead of the Gdk.Event, so the raw
        # controller can never see a click. Until it has proven it works, a plain GestureClick fires the callback instead.
        fallback = Gtk.GestureClick.new()
        fallback.set_button(1)
        fallback.connect('released', self._fallback_released)
        self.add_controller(fallback)
        motion = Gtk.EventControllerMotion.new()
        motion.connect('enter', self._enter)
        motion.connect('leave', self._leave)
        self.add_controller(motion)
        keys = Gtk.EventControllerKey.new()
        keys.connect('key-pressed', self._key)
        self.add_controller(keys)

    def _enter(self, *_args):
        self._inside = True

    def _leave(self, *_args):
        self._inside = False
        self.remove_css_class('pressing')

    def _fallback_released(self, *_args):
        if not self._legacy_ok and self.get_sensitive():
            self.on_click(self)

    def _event(self, controller, event):
        if event is None and controller is not None and hasattr(controller, 'get_current_event'):
            try:
                event = controller.get_current_event()       # PyGObject may pass None as the signal argument; this getter still works
            except Exception:
                event = None
        if event is None:
            return False                                     # nothing usable: the GestureClick fallback handles the click
        self._legacy_ok = True
        kind = event.get_event_type()
        if kind == Gdk.EventType.BUTTON_PRESS:
            if event.get_button() == 1:
                self._armed = True
                self._inside = True
                self.add_css_class('pressing')          # the press animation (see style.css)
        elif kind == Gdk.EventType.TOUCH_BEGIN:
            self._armed = True
            self._inside = True
            self.add_css_class('pressing')
        elif kind in (Gdk.EventType.BUTTON_RELEASE, Gdk.EventType.TOUCH_END):
            if kind == Gdk.EventType.BUTTON_RELEASE and event.get_button() != 1:
                return False
            armed, self._armed = self._armed, False
            self.remove_css_class('pressing')
            if armed and (self._inside or kind == Gdk.EventType.TOUCH_END) and self.get_sensitive():
                self.on_click(self)
        elif kind in (Gdk.EventType.TOUCH_CANCEL, Gdk.EventType.GRAB_BROKEN):
            self._armed = False
            self.remove_css_class('pressing')
        return False          # never swallow the event: hover, tooltips and popover grabs keep working

    def _key(self, controller, keyval, keycode, state):
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_space) and self.get_sensitive():
            self.on_click(self)
            return True
        return False


def parse_decoration_layout(layout):
    """GTK decoration layout ('appmenu:minimize,maximize,close') -> (left names, right names), only the three window buttons."""
    left, _sep, right = (layout or '').partition(':')

    def pick(part):
        return [n.strip() for n in part.split(',') if n.strip() in ('minimize', 'maximize', 'close')]
    return pick(left), pick(right)


_CONTROL_ICONS = {
    'minimize': ('window-minimize-symbolic', '\u2013', 'Minimise'),
    'maximize': ('window-maximize-symbolic', '\u25a1', 'Maximise'),
    'restore': ('window-restore-symbolic', '\u2750', 'Restore'),
    'close': ('window-close-symbolic', '\u2715', 'Close'),
}


def _draw_glyph(kind):
    """Draw function for a window-button symbol (minimize / maximize / restore / close), centred by arithmetic."""
    half = 4.0

    def draw(area, cr, width, height):
        try:
            color = area.get_color() if hasattr(area, 'get_color') else area.get_style_context().get_color()
            cr.set_source_rgba(color.red, color.green, color.blue, color.alpha)
        except Exception:
            cr.set_source_rgba(0.8, 0.8, 0.8, 1.0)
        cx, cy = width / 2.0, height / 2.0
        cr.set_line_width(1.5)
        cr.set_line_cap(1)                            # round caps
        cr.set_line_join(1)
        if kind == 'minimize':
            cr.move_to(cx - half, cy)
            cr.line_to(cx + half, cy)
        elif kind == 'maximize':
            cr.rectangle(cx - half, cy - half, 2 * half, 2 * half)
        elif kind == 'restore':
            gap = 2.0
            cr.rectangle(cx - half, cy - half + gap, 2 * half - gap, 2 * half - gap)
            cr.move_to(cx - half + gap, cy - half + gap)
            cr.line_to(cx - half + gap, cy - half)
            cr.line_to(cx + half, cy - half)
            cr.line_to(cx + half, cy + half - gap)
            cr.line_to(cx + half - gap, cy + half - gap)
        else:                                         # close
            cr.move_to(cx - half, cy - half)
            cr.line_to(cx + half, cy + half)
            cr.move_to(cx + half, cy - half)
            cr.line_to(cx - half, cy + half)
        cr.stroke()
    return draw


def _glyph(name):
    """The symbol as a small drawing: no icon theme and no font involved, so it can never be missing or off-centre."""
    area = Gtk.DrawingArea()
    area.set_content_width(14)
    area.set_content_height(14)
    area.set_hexpand(True)
    area.set_vexpand(True)
    area.set_halign(Gtk.Align.CENTER)
    area.set_valign(Gtk.Align.CENTER)
    area.set_draw_func(_draw_glyph(name))
    return area


def _control_button(window, name):
    button = ClickBox()
    button.add_css_class('hive-wc')
    button.add_css_class(name)
    button.set_valign(Gtk.Align.CENTER)
    button.set_halign(Gtk.Align.CENTER)
    button.set_size_request(22, 22)
    button.set_focusable(False)
    button.set_tooltip_text(_CONTROL_ICONS[name][2])

    def show(icon_name):
        child = button.get_first_child()
        if child is not None:
            button.remove(child)
        button.append(_glyph(icon_name))
    show(name)

    def run(_box):
        if name == 'close':
            window.close()
        elif name == 'minimize':
            window.minimize()
        elif window.is_maximized():
            window.unmaximize()
        else:
            window.maximize()
    button.on_click = run
    if name == 'maximize':
        window.connect('notify::maximized', lambda *_a: show('restore' if window.is_maximized() else 'maximize'))
    return button


def install_window_controls(window, bar, allowed=None):
    """Replace the theme's window buttons (big round ones on many themes) by compact buttons of our own, placed where the
    user's decoration layout (gtk-decoration-layout) puts them. allowed: restrict to some of the three (dialogs: close only)."""
    bar.set_show_title_buttons(False)
    layout = ''
    try:
        layout = Gtk.Settings.get_default().get_property('gtk-decoration-layout')
    except Exception:
        pass
    if not isinstance(layout, str) or not layout:
        layout = ':minimize,maximize,close'
    left, right = parse_decoration_layout(layout)
    if allowed is not None:
        left = [n for n in left if n in allowed]
        right = [n for n in right if n in allowed]
    if not left and not right:
        right = ['close']
    buttons = []
    for names, pack in ((left, bar.pack_start), (right, bar.pack_end)):
        if not names:
            continue
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        box.add_css_class('hive-wcbox')
        box.set_valign(Gtk.Align.CENTER)
        for name in names:
            button = _control_button(window, name)
            box.append(button)
            buttons.append(button)
        pack(box)
    return buttons


class _BoxBar:
    """Lets install_window_controls() fill two plain boxes the way it fills a Gtk.HeaderBar (start / end)."""

    def __init__(self, left, right):
        self.left, self.right = left, right

    def set_show_title_buttons(self, _value):
        pass

    def pack_start(self, widget):
        widget.set_halign(Gtk.Align.START)
        self.left.append(widget)

    def pack_end(self, widget):
        widget.set_halign(Gtk.Align.END)
        self.right.append(widget)


def compact_titlebar(window, title=None):
    """A slim title bar (centred title, close button at the window's edge) for dialogs, instead of the theme's tall one.
    Built from plain boxes in a Gtk.WindowHandle (drag to move): a Gtk.HeaderBar left the close button floating well inside
    the bar on some themes, so the layout is simply [left slot][title, expanding][right slot] with equal slots."""
    handle = Gtk.WindowHandle()
    row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
    row.add_css_class('hive-dlgbar')
    left = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
    right = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
    for slot in (left, right):
        slot.set_size_request(36, -1)
        slot.set_valign(Gtk.Align.CENTER)
    label = Gtk.Label(label=title if title is not None else (window.get_title() or ''))
    label.add_css_class('hive-prefs-heading')
    label.set_ellipsize(Pango.EllipsizeMode.END)
    label.set_hexpand(True)
    label.set_xalign(0.5)
    row.append(left)
    row.append(label)
    row.append(right)
    install_window_controls(window, _BoxBar(left, right), allowed=('close',))
    handle.set_child(row)
    window.set_titlebar(handle)
    return handle


class Toggle(ClickBox):
    """An on/off switch drawn only by our CSS (.hive-toggle). Gtk.Switch is skinned by the theme, and some themes left the
    'on' state nearly invisible; a plain box cannot be restyled by the theme. API: get_active / set_active / on_change(toggle)."""
    __gtype_name__ = 'HiveToggle'

    def __init__(self, active=False, on_change=None):
        super().__init__(on_click=lambda _box: self.set_active(not self._active))
        self._active = False
        self.on_change = on_change or (lambda _toggle: None)
        self.add_css_class('hive-toggle')
        self._knob = Gtk.Box()
        self._knob.add_css_class('hive-toggle-knob')
        self._knob.set_hexpand(True)
        self._knob.set_valign(Gtk.Align.CENTER)
        self._knob.set_halign(Gtk.Align.START)
        self.append(self._knob)
        self.set_valign(Gtk.Align.CENTER)
        if active:
            self.set_active(True)

    def get_active(self):
        return self._active

    def set_active(self, value):
        value = bool(value)
        if value == self._active:
            return
        self._active = value
        if value:
            self.add_css_class('on')
        else:
            self.remove_css_class('on')
        self._knob.set_halign(Gtk.Align.START)      # the position comes from CSS margins so it can animate
        self.on_change(self)


def tick_button(callback, tooltip=''):
    """The round ✓ button that sits beside a one-line text field: click it instead of pressing Enter."""
    from . import accessibility, fallbackicons
    button = fallbackicons.icon_button('object-select-symbolic')
    button.add_css_class('hive-tick')
    button.set_tooltip_text(tooltip or 'Confirm (Enter)')
    button.set_focusable(False)
    button.set_focus_on_click(False)
    accessibility.describe(button, tooltip or 'Confirm')
    button.connect('clicked', lambda _b: callback())
    return button


def dismantle(window, menus=()):
    """Take a CLOSED window apart so that its memory really goes away. Signal handlers that are bound methods or closures form loops
    through GTK's C side which Python's collector cannot see, so a destroyed window stayed alive: every open and close of Preferences
    kept ~12 MB and ~55 popovers (measured, user report 2026-12-14: 73 popovers alive). Dispose the menus, drop our click handlers,
    unparent everything and forget the window's own references. Call once, after the window has closed."""
    for menu in list(menus):
        menu.dispose()
    found, stack = [], [window]
    while stack:
        child = stack.pop().get_first_child()
        while child is not None:
            found.append(child)
            stack.append(child)
            child = child.get_next_sibling()
    for widget in found:
        if isinstance(widget, ClickBox):
            widget.on_click = None
            if hasattr(widget, 'on_change'):
                widget.on_change = None
            controllers = widget.observe_controllers()
            for controller in [controllers.get_item(i) for i in range(controllers.get_n_items())]:
                widget.remove_controller(controller)
    for widget in reversed(found):
        parent = widget.get_parent()
        if parent is not None and isinstance(parent, Gtk.Box):
            parent.remove(widget)
    window.set_child(None)
    window.set_titlebar(None)
    for name, value in list(window.__dict__.items()):
        if name == '_host':
            continue
        if isinstance(value, (dict, list, set)):
            value.clear()
        elif not isinstance(value, (str, int, float, bool, type(None))):
            window.__dict__[name] = None
