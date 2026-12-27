#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
"""What does an EMPTY Python + GTK 4 window cost on this machine? Compare with the PRIVATE figure in Hive Manager's memory report:
the difference is what Hive Manager itself adds.   python3 tools/baseline_memory.py"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import gi  # noqa: E402

gi.require_version('Gtk', '4.0')
from gi.repository import GLib, Gtk  # noqa: E402

from hivemanager import memory  # noqa: E402


def private_mb():
    total = 0
    try:
        with open('/proc/self/smaps_rollup') as handle:
            for line in handle:
                if line.startswith(('Private_Clean:', 'Private_Dirty:')):
                    total += int(line.split()[1])
    except OSError:
        pass
    return total / 1024


def activate(app):
    window = Gtk.ApplicationWindow(application=app, title='baseline')
    window.set_default_size(1400, 800)
    window.set_child(Gtk.Label(label='Measuring…'))
    window.present()

    def done():
        print(f'Empty Python + GTK 4 window: {private_mb():.0f} MB private')
        app.quit()
        return False
    GLib.timeout_add(3000, done)


memory.tune()
application = Gtk.Application(application_id='com.ishowsomeone.HiveBaseline')
application.connect('activate', activate)
application.run([])
