#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Hive Manager: a honeycomb file manager. Run with:  python3 hive-manager.py [PATH]

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

# The processes D-Bus starts on demand (the system file chooser, "Show in folder") must NOT start GTK: a GTK 4 program asks
# xdg-desktop-portal for the colour scheme while it starts, and the portal may be waiting for exactly this process (see services.py).
# So they are decided here, before GTK is imported.
if __name__ == '__main__':
    try:
        from hivemanager import services as _services
        _mode = _services.service_mode(sys.argv[1:])
    except Exception:           # never let a diagnostic helper stop the normal start
        _mode = None
    if _mode:
        sys.exit(_services.run(_mode))

# A plugin window is its own small program (hivemanager/plugins/host.py).
if __name__ == '__main__' and sys.argv[1:2] == ['--plugin-host']:
    from hivemanager.plugins import host as _plugin_host
    sys.exit(_plugin_host.main(sys.argv[2:]))

# Terminal commands (--doctor, --list, --set, --config-path, --is-running, --quit, --completion ...) need no GTK: they run here, so they
# also work on a system where GTK is missing, which is exactly when --doctor is needed.
if __name__ == '__main__':
    try:
        from hivemanager import cli as _cli
        _code = _cli.run_tools_from_argv(sys.argv[1:])
    except SystemExit:
        raise
    except ImportError as _exc:          # a broken install must not hide the normal start-up message
        sys.stderr.write(f'hive-manager: terminal commands unavailable: {_exc}\n')
        _code = None
    if _code is not None:
        sys.exit(_code)

HINT = """Hive Manager needs GTK 4 with PyGObject and pycairo.

  Debian / Ubuntu : sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-4.0 xdg-utils
  Fedora          : sudo dnf install python3-gobject python3-cairo gtk4 xdg-utils
  Arch            : sudo pacman -S python-gobject python-cairo gtk4 xdg-utils
  openSUSE        : sudo zypper install python3-gobject python3-gobject-cairo typelib-1_0-Gtk-4_0 xdg-utils
"""

try:
    import gi
    gi.require_version('Gtk', '4.0')
    gi.require_version('Gdk', '4.0')
    from gi.repository import Gtk  # noqa: F401
    import cairo  # noqa: F401
except (ImportError, ValueError) as exc:
    sys.stderr.write(f'Hive Manager cannot start: {exc}\n\n{HINT}')
    sys.exit(1)

from hivemanager.app import main  # noqa: E402

if __name__ == '__main__':
    sys.exit(main(sys.argv))
