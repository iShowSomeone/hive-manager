#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
"""Memory-growth check with the REAL app (needs GTK 4 + PyGObject and a display; Xvfb is fine):

    dbus-run-session -- xvfb-run -a python3 tools/leak_check.py

Opens the app on generated folders (340 entries each), navigates 12 times in the list view, 12 times in the honeycomb view, opens
Preferences and prints, after every step, RssAnon / glibc heap in use / Python object count. A healthy build grows only a little (10-15 MB over 12 folders: caches) after the first
folder (about +11 MB after 12 folders; before the leak fix it was +200 MB). Growth of the object count per folder = a
reference cycle that runs through C (a callback on a child widget that holds its parent: use weakref in the callback)."""
import gc
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
work = tempfile.mkdtemp(prefix='hive-leak-')
os.environ['HOME'] = os.path.join(work, 'home')
os.makedirs(os.environ['HOME'])
for d in range(6):
    folder = os.path.join(work, 'data', f'folder{d}')
    os.makedirs(folder)
    for i in range(300):
        with open(os.path.join(folder, f'file_{i}.{["txt", "py", "md", "png", "pdf"][i % 5]}'), 'w') as handle:
            handle.write('x' * i)
    for i in range(40):
        os.makedirs(os.path.join(folder, f'sub{i}'))

import gi  # noqa: E402
gi.require_version('Gtk', '4.0')
gi.require_version('Gdk', '4.0')
from gi.repository import Gio, GLib  # noqa: E402
from hivemanager import app as A, memory  # noqa: E402

memory.tune()


def stats(tag):
    gc.collect()
    status, heap = memory.proc_status(), memory.malloc_stats() or {}
    print(f'{tag:20} RssAnon {status.get("RssAnon", 0):6.1f} MB  heap in use {heap.get("used_mb", 0):6.1f} MB  python objects {len(gc.get_objects()):7d}', flush=True)


def steps(app):
    win = app.windows[0]
    plan = [('start', lambda: None)]
    plan += [(f'list nav {i}', lambda i=i: win.navigate(os.path.join(work, 'data', f'folder{i % 6}'))) for i in range(12)]
    plan.append(('view hive', lambda: win.set_view_mode('hive')))
    plan += [(f'hive nav {i}', lambda i=i: win.navigate(os.path.join(work, 'data', f'folder{i % 6}'))) for i in range(12)]
    plan.append(('preferences', lambda: win.show_preferences()))
    it = iter(plan)

    def tick():
        try:
            tag, action = next(it)
        except StopIteration:
            GLib.idle_add(app.quit)
            return False
        action()
        GLib.timeout_add(1200, lambda: (stats(tag), GLib.timeout_add(100, tick), False)[2])
        return False
    GLib.timeout_add(2500, tick)


def boot():
    app = Gio.Application.get_default()
    if app is None or not getattr(app, 'windows', None):
        return True
    steps(app)
    return False


GLib.timeout_add(1000, boot)
sys.exit(A.main(['hive-manager', os.path.join(work, 'data', 'folder0')]))
