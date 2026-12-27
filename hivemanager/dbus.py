# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# org.freedesktop.FileManager1: the standard interface other apps (browsers, chat clients, ...) use for "Show in folder".
# We only claim the name while Hive Manager is running and never replace another file manager that already owns it.

from gi.repository import Gio, GLib

from .clipboard import uri_to_path
from .log import log_warn

BUS_NAME = 'org.freedesktop.FileManager1'
OBJECT_PATH = '/org/freedesktop/FileManager1'
XML = """
<node>
  <interface name="org.freedesktop.FileManager1">
    <method name="ShowFolders"><arg type="as" name="URIs" direction="in"/><arg type="s" name="StartupId" direction="in"/></method>
    <method name="ShowItems"><arg type="as" name="URIs" direction="in"/><arg type="s" name="StartupId" direction="in"/></method>
    <method name="ShowItemProperties"><arg type="as" name="URIs" direction="in"/><arg type="s" name="StartupId" direction="in"/></method>
  </interface>
</node>
"""


def register(app):
    """Own the bus name and serve the three methods. Returns the owner id (or None when D-Bus is unavailable)."""
    node = Gio.DBusNodeInfo.new_for_xml(XML)

    def method_call(connection, sender, path, interface, method, parameters, invocation):
        uris = parameters.unpack()[0]
        paths = [p for p in (uri_to_path(u) for u in uris) if p]
        invocation.return_value(None)          # answer FIRST: the caller can be xdg-desktop-portal, which must not wait for a window to open
        action = {'ShowFolders': app.show_folders, 'ShowItems': app.show_items, 'ShowItemProperties': app.show_properties}.get(method)
        if action is not None:
            GLib.idle_add(lambda: (action(paths), GLib.SOURCE_REMOVE)[1])

    def bus_acquired(connection, name):
        try:
            connection.register_object(OBJECT_PATH, node.interfaces[0], method_call, None, None)
        except GLib.Error as error:
            log_warn(f'cannot export {BUS_NAME}: {error.message}')

    return Gio.bus_own_name(Gio.BusType.SESSION, BUS_NAME, Gio.BusNameOwnerFlags.DO_NOT_QUEUE,
                            bus_acquired, None, lambda connection, name: log_warn(f'{BUS_NAME} is owned by another program'))
