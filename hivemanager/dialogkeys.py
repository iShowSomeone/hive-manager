# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Enter in a dialog presses its main button. The dialogs are built from plain buttons: the "suggested" one is the main one.
# A capture-phase handler on the window sees Enter before a text field swallows it, so typing the e-mail / password / code and pressing
# Enter works without the mouse. A focused button keeps its own Enter (it presses itself); a multi-line text field keeps its Enter.

import gi

gi.require_version('Gdk', '4.0')
gi.require_version('Gtk', '4.0')
from gi.repository import Gdk, Gtk  # noqa: E402

ENTER_KEYS = (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_ISO_Enter)


def main_button(root):
    """First visible, enabled button of `root` with the 'suggested' style class, or None."""
    stack = [root]
    while stack:
        widget = stack.pop(0)
        if isinstance(widget, Gtk.Button) and widget.has_css_class('suggested') and widget.get_visible() and widget.get_sensitive() \
                and widget.get_mapped():
            return widget
        child = widget.get_first_child()
        while child is not None:
            stack.append(child)
            child = child.get_next_sibling()
    return None


def press_main_button(window):
    button = main_button(window)
    if button is None:
        return False
    button.emit('clicked')
    return True


def install_enter_default(window):
    """Make Enter press the main (suggested) button of `window`."""
    keys = Gtk.EventControllerKey.new()
    keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)

    def pressed(_controller, keyval, _keycode, state):
        if keyval not in ENTER_KEYS or state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK):
            return False
        focus = window.get_focus()
        if isinstance(focus, (Gtk.Button, Gtk.TextView)) or (focus is not None and isinstance(focus.get_parent(), Gtk.Button)):
            return False
        return press_main_button(window)
    keys.connect('key-pressed', pressed)
    window.add_controller(keys)
    return keys
