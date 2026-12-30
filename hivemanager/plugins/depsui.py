# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
# "This plugin needs packages you don't have. Install them?" -> install -> continue.

import importlib
import threading

from gi.repository import GLib

from ..dialogs import confirm
from . import deps

_busy = False


def offer(window, plugin, say, then, names=None):
    """Run `then()` at once when nothing is missing; otherwise ask, install, and run it after success.
    `say(text)` shows progress and errors. Declining does nothing."""
    names = deps.missing(plugin) if names is None else names
    if not names:
        then()
        return

    def finished(ok, message):
        global _busy
        _busy = False
        importlib.invalidate_caches()           # new Python modules must be found without a restart
        say(message)
        if ok and deps.manager() != 'rpm-ostree':
            then()
        return False

    def start():
        global _busy
        if _busy:
            say('Another installation is still running.')
            return
        _busy = True
        say('Installing dependencies… (enter your password if asked)')

        def work():
            try:
                result = deps.install(names)
            except Exception as exc:            # never leave the busy flag set
                result = False, f'Could not install: {exc}'
            GLib.idle_add(finished, *result)
        threading.Thread(target=work, daemon=True).start()

    listed = '\n'.join(f'  • {n}' for n in names)
    confirm(window, 'Install dependencies?',
            f'{plugin["name"]} uses dependencies that you don’t have installed:\n\n{listed}\n\nDo you want to install them?',
            'Install', start, danger=False)
