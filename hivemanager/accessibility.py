# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Accessibility labels for the widgets we draw ourselves (ClickBox rows, icon-only buttons, the honeycomb canvas, drawn icons).
# GTK exposes standard widgets to screen readers automatically, but a Box that acts as a button, an icon-only button and a custom
# Gtk.Widget have no name or role unless we say so. Everything is guarded: old GTK or the test doubles simply do nothing.

import gi
gi.require_version('Gtk', '4.0')
from gi.repository import Gtk  # noqa: E402


def describe(widget, label, description=None, role=None):
    """Give `widget` an accessible name (and optionally description / role). Returns True when GTK accepted it."""
    if widget is None or not label:
        return False
    try:
        properties, values = [Gtk.AccessibleProperty.LABEL], [str(label)]
        if description:
            properties.append(Gtk.AccessibleProperty.DESCRIPTION)
            values.append(str(description))
        widget.update_property(properties, values)
        return True
    except Exception:
        return False
