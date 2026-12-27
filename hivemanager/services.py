# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The two processes that D-Bus starts ON DEMAND for other programs, written WITHOUT GTK:
#
#   python3 hive-manager.py --portal-backend        org.freedesktop.impl.portal.desktop.hive   (the system Open / Save dialog)
#   python3 hive-manager.py --file-manager-service  org.freedesktop.FileManager1               ("Show in folder")
#
# Why no GTK here: a GTK 4 program asks xdg-desktop-portal for the colour scheme while it starts. The portal, in turn,
# STARTS its backends and waits for them to own their bus name (and OpenURI may wait for FileManager1.ShowItems). A backend that
# was itself a GTK app therefore waited for the portal while the portal waited for it, until the 25 s D-Bus timeout ran out: the
# 30-second log-in, the slow "Show in folder", and a portal that gave up on Hive and used the desktop's chooser. These processes
# claim their name within milliseconds, answer at once, and start the real window in a SEPARATE process (hive-manager.py with
# --chooser-request / --show-items ...), which may take as long as it likes.
#
# Importing this module must never import Gtk or Gdk (a test enforces it).

import json
import os
import shlex
import sys

from .log import log_error, log_info, log_warn

ENTRY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'hive-manager.py')
FM_BUS_NAME = 'org.freedesktop.FileManager1'
FM_OBJECT_PATH = '/org/freedesktop/FileManager1'
FM_XML = """
<node>
  <interface name="org.freedesktop.FileManager1">
    <method name="ShowFolders"><arg type="as" name="URIs" direction="in"/><arg type="s" name="StartupId" direction="in"/></method>
    <method name="ShowItems"><arg type="as" name="URIs" direction="in"/><arg type="s" name="StartupId" direction="in"/></method>
    <method name="ShowItemProperties"><arg type="as" name="URIs" direction="in"/><arg type="s" name="StartupId" direction="in"/></method>
  </interface>
</node>
"""
FM_FLAGS = {'ShowFolders': '--show-folders', 'ShowItems': '--show-items', 'ShowItemProperties': '--show-properties'}
STARTER_VARS = ('DBUS_STARTER_ADDRESS', 'DBUS_STARTER_BUS_TYPE')
NO_CALL_GRACE_MS = 2500        # started by D-Bus but nobody called: someone launched us by hand without arguments -> open a normal window
QUIT_AFTER_CALL_MS = 1500      # the reply must be flushed before this small process exits
START_WAIT_MS = 12000          # how long to hold further requests while the window we started is coming up


# ============================================================================ pure helpers (tested without a bus)
def started_by_dbus(argv, environ=None):
    """True when this process was started by D-Bus activation for the FileManager1 name and was given no arguments: the old
    one-line .service files of older installs ran plain `hive-manager.py`. Never true when arguments are present."""
    environ = os.environ if environ is None else environ
    return not argv and any(environ.get(name) for name in STARTER_VARS)


def service_mode(argv, environ=None):
    """'portal' | 'files' | None for the command line `argv` (without the program name). Decided BEFORE GTK is imported."""
    if '--portal-backend' in argv:
        return 'portal'
    if '--file-manager-service' in argv or started_by_dbus(argv, environ):
        return 'files'
    return None


def gui_command(extra_args, environ=None):
    """argv that starts the real (GTK) Hive Manager with `extra_args`. HIVE_GUI_COMMAND replaces the interpreter + script (tests)."""
    environ = os.environ if environ is None else environ
    override = environ.get('HIVE_GUI_COMMAND')
    base = shlex.split(override) if override else [sys.executable or 'python3', ENTRY]
    return base + list(extra_args)


def parse_child_output(text):
    """Last JSON object with a 'response' key in the dialog process's stdout -> (response, results), or None."""
    for line in reversed((text or '').strip().splitlines()):
        line = line.strip()
        if not line.startswith('{'):
            continue
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if isinstance(data, dict) and 'response' in data:
            results = data.get('results')
            return int(data['response']), (results if isinstance(results, dict) else {})
    return None


def spawn_gui(args, wait_pipes=False, env=None):
    """Start the GTK program with `args` as a separate process (never inherits the D-Bus activation variables). Returns a Gio.Subprocess."""
    from gi.repository import Gio
    flags = Gio.SubprocessFlags.STDIN_PIPE | Gio.SubprocessFlags.STDOUT_PIPE if wait_pipes else Gio.SubprocessFlags.NONE
    launcher = Gio.SubprocessLauncher.new(flags)
    for name in STARTER_VARS:
        launcher.unsetenv(name)
    for name, value in (env or {}).items():
        launcher.setenv(name, value, True)
    return launcher.spawnv(gui_command(args))


# ============================================================================ the file chooser's dialog process
def wants_x11_backend(request, environ=None):
    """True when the window that asked for the dialog is an X11 window (an application running under XWayland, like many browsers)
    while the desktop is Wayland. A Wayland window cannot be the child of an X11 window, so the dialog would never stay in front of it
    or block it; run on the X11 backend instead, where it can (WM_TRANSIENT_FOR + modal)."""
    environ = os.environ if environ is None else environ
    return (str(getattr(request, 'parent_window', '') or '').startswith('x11:') and bool(environ.get('WAYLAND_DISPLAY'))
            and bool(environ.get('DISPLAY')) and not environ.get('GDK_BACKEND'))


class ChildChooser:
    """One pending Open / Save request: the dialog runs in its own process (`--chooser-request`, request as JSON on stdin, answer as one
    JSON line on stdout). `finish(response, results)` is called when it ends; cancel() closes it."""

    def __init__(self, request, finish):
        from gi.repository import GLib
        from . import portal
        self._finish = finish
        self._portal = portal
        self._done = False
        self._request = request
        if not self._start(wants_x11_backend(request)):
            self.process = None
            GLib.idle_add(lambda: (self._answer(portal.RESPONSE_OTHER, {}), GLib.SOURCE_REMOVE)[1])

    def _start(self, x11):
        """Start the dialog process; `x11` forces its X11 backend (see wants_x11_backend). False when it cannot be started."""
        from gi.repository import GLib
        token = getattr(self._request, 'activation_token', '')
        env = {'XDG_ACTIVATION_TOKEN': token, 'DESKTOP_STARTUP_ID': token} if token else {}    # lets the desktop focus the dialog
        if x11:
            env['GDK_BACKEND'] = 'x11'
        self._x11 = x11
        try:
            self.process = spawn_gui(['--chooser-request'], wait_pipes=True, env=env or None)
        except GLib.Error as error:
            log_error(f'cannot start the dialog process: {error.message}')
            return False
        self.process.communicate_utf8_async(json.dumps(self._request.to_dict()), None, self._finished)
        return True

    def _answer(self, response, results):
        if not self._done:
            self._done = True
            self._finish(response, results)

    def _finished(self, process, result):
        from gi.repository import GLib
        portal = self._portal
        try:
            _ok, out, err = process.communicate_utf8_finish(result)
        except GLib.Error as error:
            log_warn(f'dialog process: {error.message}')
            self._answer(portal.RESPONSE_CANCELLED, {})
            return
        parsed = parse_child_output(out)
        if parsed is None and self._x11 and not self._done and process.get_exit_status():
            log_warn('the dialog could not start on the X11 backend; trying the default one')
            if self._start(False):
                return
        if parsed is None:
            if err:
                log_error('dialog process failed: ' + err.strip().splitlines()[-1][:300])
            self._answer(portal.RESPONSE_OTHER if process.get_exit_status() else portal.RESPONSE_CANCELLED, {})
            return
        self._answer(*parsed)

    def adopt(self, finish, token=''):
        """The application asked again while this dialog is open: answer the old call as cancelled, give the answer to the new one
        and bring the dialog forward."""
        from . import single
        old, self._finish = self._finish, finish
        old(self._portal.RESPONSE_CANCELLED, {})
        if self.process is not None:
            try:
                single.forward('present', [], token, name=single.chooser_name(self.process.get_identifier()), timeout_ms=1000)
            except (TypeError, ValueError):
                pass

    @property
    def alive(self):
        return not self._done and self.process is not None

    def cancel(self):
        self._done = True
        if self.process is not None:
            try:
                self.process.force_exit()
            except Exception:
                pass


def run_portal_backend():
    """The file chooser portal backend: own the bus name first, answer calls, quit after a quiet while."""
    from gi.repository import GLib
    from .portal import PortalBackend
    loop = GLib.MainLoop()
    backend = PortalBackend(lambda request, finish: ChildChooser(request, finish), on_idle=loop.quit)
    backend.register()
    loop.run()
    return 0


# ============================================================================ "Show in folder"
def run_file_manager_service(grace_ms=None):
    """org.freedesktop.FileManager1 for a moment: reply to the caller immediately, start Hive Manager's real window in another
    process, and exit. (The caller may be xdg-desktop-portal, which has to stay responsive for everybody else meanwhile.)"""
    from gi.repository import Gio, GLib
    from . import single
    from .clipboard import uri_to_path
    if grace_ms is None:
        try:
            grace_ms = int(os.environ.get('HIVE_SERVICE_GRACE_MS', NO_CALL_GRACE_MS))      # (tests shorten it)
        except ValueError:
            grace_ms = NO_CALL_GRACE_MS
    loop = GLib.MainLoop()
    state = {'calls': 0, 'quit_id': 0, 'starting': False, 'waiting': [], 'watch': 0, 'timer': 0}
    node = Gio.DBusNodeInfo.new_for_xml(FM_XML)

    def quit_soon(ms):
        if state['quit_id']:
            GLib.source_remove(state['quit_id'])
        state['quit_id'] = GLib.timeout_add(ms, lambda: (loop.quit(), GLib.SOURCE_REMOVE)[1])

    def start_window(flag, paths, token):
        env = {'XDG_ACTIVATION_TOKEN': token, 'DESKTOP_STARTUP_ID': token} if token else None
        try:
            spawn_gui([flag] + paths, env=env)
        except GLib.Error as error:
            log_error(f'cannot start Hive Manager: {error.message}')

    def settle():
        """The window we started is up (or took too long): hand it what arrived meanwhile."""
        if not state['starting']:
            return GLib.SOURCE_REMOVE
        state['starting'] = False
        if state['watch']:
            Gio.bus_unwatch_name(state['watch'])
            state['watch'] = 0
        if state['timer']:
            GLib.source_remove(state['timer'])
            state['timer'] = 0
        waiting, state['waiting'] = state['waiting'], []
        for flag, paths, token in waiting:
            if not single.forward(flag[2:].replace('-', '_'), paths, token):
                start_window(flag, paths, token)
        quit_soon(QUIT_AFTER_CALL_MS)
        return GLib.SOURCE_REMOVE

    def timed_out():
        state['timer'] = 0
        return settle()

    def deliver(flag, paths, token):
        """One window for repeated requests: an open one takes it; while one is starting, further requests wait for it."""
        if state['starting']:
            state['waiting'].append((flag, paths, token))
        elif single.forward(flag[2:].replace('-', '_'), paths, token):
            quit_soon(QUIT_AFTER_CALL_MS)
        else:
            start_window(flag, paths, token)
            state['starting'] = True
            state['timer'] = GLib.timeout_add(START_WAIT_MS, timed_out)
            state['watch'] = Gio.bus_watch_name(Gio.BusType.SESSION, single.NAME, Gio.BusNameWatcherFlags.NONE,
                                                lambda *_a: GLib.idle_add(settle), None)
            quit_soon(START_WAIT_MS + QUIT_AFTER_CALL_MS)

    def method_call(connection, sender, path, interface, method, parameters, invocation):
        flag = FM_FLAGS.get(method)
        if flag is None:
            invocation.return_dbus_error('org.freedesktop.DBus.Error.UnknownMethod', f'unknown method {method}')
            return
        state['calls'] += 1
        try:
            uris, token = parameters.unpack()
        except Exception:
            uris, token = [], ''
        paths = [p for p in (uri_to_path(u) for u in uris) if p]
        invocation.return_value(None)                    # answer FIRST
        if paths:
            deliver(flag, paths, token)
        else:
            quit_soon(QUIT_AFTER_CALL_MS)

    def bus_acquired(connection, name):
        try:
            connection.register_object(FM_OBJECT_PATH, node.interfaces[0], method_call, None, None)
        except GLib.Error as error:
            log_error(f'cannot export {FM_BUS_NAME}: {error.message}')
            loop.quit()

    def name_acquired(connection, name):
        log_info(f'{name} acquired')
        GLib.timeout_add(grace_ms, no_call)

    def no_call():
        if not state['calls']:                           # nobody asked for anything: a person started us, give them a window
            try:
                spawn_gui([])
            except GLib.Error as error:
                log_error(f'cannot start Hive Manager: {error.message}')
            quit_soon(QUIT_AFTER_CALL_MS)
        return GLib.SOURCE_REMOVE

    def name_lost(connection, name):
        log_warn(f'{FM_BUS_NAME} is owned by another program')      # that program gets the call: nothing for us to do
        loop.quit()

    Gio.bus_own_name(Gio.BusType.SESSION, FM_BUS_NAME, Gio.BusNameOwnerFlags.DO_NOT_QUEUE, bus_acquired, name_acquired, name_lost)
    loop.run()
    return 0


def run(mode):
    if mode == 'portal':
        return run_portal_backend()
    return run_file_manager_service()
