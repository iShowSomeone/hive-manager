# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The "Places" honeycomb: standard user folders, GTK bookmarks (shared with Nautilus / Thunar / ...), local drives and the
# Trash. Network mounts are deliberately not listed in v1.

import os
from urllib.parse import quote, unquote, urlparse

from gi.repository import Gio, GLib

from . import atomicio
from .fs import FileEntry, home_dir, quick_isdir
from .log import log_warn
from .cloud import mountinfo

PLACES_LOCATION = 'places://'
TRASH_LOCATION = 'trash://'
RECENT_LOCATION = 'recent://'

_XDG = [
    ('Desktop', GLib.UserDirectory.DIRECTORY_DESKTOP), ('Documents', GLib.UserDirectory.DIRECTORY_DOCUMENTS),
    ('Downloads', GLib.UserDirectory.DIRECTORY_DOWNLOAD), ('Music', GLib.UserDirectory.DIRECTORY_MUSIC),
    ('Pictures', GLib.UserDirectory.DIRECTORY_PICTURES), ('Videos', GLib.UserDirectory.DIRECTORY_VIDEOS),
]


def bookmarks_file():
    base = os.environ.get('XDG_CONFIG_HOME') or os.path.join(os.path.expanduser('~'), '.config')
    return os.path.join(base, 'gtk-3.0', 'bookmarks')


def parse_bookmarks(text):
    """-> [(path, label)] for the local file:// lines of a GTK bookmarks file."""
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith('file://'):
            continue
        uri, _, label = line.partition(' ')
        path = unquote(urlparse(uri).path)
        out.append((path, label.strip() or os.path.basename(path.rstrip('/')) or '/'))
    return out


def read_bookmarks():
    try:
        with open(bookmarks_file(), encoding='utf-8') as handle:
            return parse_bookmarks(handle.read())
    except OSError:
        return []


def _write_lines(lines):
    atomicio.write_text(bookmarks_file(), '\n'.join(lines) + ('\n' if lines else ''))     # shared with GNOME Files: never half a file


def _all_lines():
    try:
        with open(bookmarks_file(), encoding='utf-8') as handle:
            return [line.rstrip('\n') for line in handle if line.strip()]
    except OSError:
        return []


def is_bookmarked(path):
    return any(p == path for p, _ in read_bookmarks())


def add_bookmark(path, label=None):
    """Append a bookmark (other lines, including non-file:// ones, are preserved). -> True if added."""
    if is_bookmarked(path):
        return False
    uri = 'file://' + quote(path, safe='/')
    lines = _all_lines()
    lines.append(uri + (' ' + label if label else ''))
    try:
        _write_lines(lines)
        return True
    except OSError as exc:
        log_warn(f'cannot write bookmarks: {exc}')
        return False


def remove_bookmark(path):
    uri = 'file://' + quote(path, safe='/')
    lines = [line for line in _all_lines() if line.split(' ', 1)[0] != uri]
    try:
        _write_lines(lines)
        return True
    except OSError:
        return False


def _bookmark_line(lines, path):
    uri = 'file://' + quote(path, safe='/')
    return next((i for i, line in enumerate(lines) if line.split(' ', 1)[0] == uri), None), uri


def move_bookmark(path, delta):
    """Move a bookmark up (-1) or down (+1) among the file:// bookmarks (network lines keep their place). -> True if moved."""
    lines = _all_lines()
    index, _uri = _bookmark_line(lines, path)
    if index is None:
        return False
    step = 1 if delta > 0 else -1
    j = index + step
    while 0 <= j < len(lines) and not lines[j].startswith('file://'):
        j += step
    if not 0 <= j < len(lines):
        return False
    lines[index], lines[j] = lines[j], lines[index]
    try:
        _write_lines(lines)
        return True
    except OSError:
        return False


def reorder_bookmark(path, target_path):
    """Drag-and-drop in the sidebar: put the bookmark `path` where `target_path` is (before it when moving up, after it when
    moving down). Other lines keep their place. -> True if the file changed."""
    lines = _all_lines()
    source, _uri = _bookmark_line(lines, path)
    target, _uri2 = _bookmark_line(lines, target_path)
    if source is None or target is None or source == target:
        return False
    line = lines.pop(source)
    lines.insert(target, line)
    try:
        _write_lines(lines)
        return True
    except OSError:
        return False


def rename_bookmark(path, label):
    lines = _all_lines()
    index, uri = _bookmark_line(lines, path)
    if index is None:
        return False
    lines[index] = uri + (' ' + label.strip() if label.strip() else '')
    try:
        _write_lines(lines)
        return True
    except OSError:
        return False


def _is_system_mount(path):
    return path in ('/', '/boot', '/boot/efi', '/home', '/nix/store') or path.startswith(('/sys', '/proc', '/dev', '/run/user', '/snap'))


NETWORK_SCHEMES = ('smb', 'sftp', 'ftp', 'ftps', 'dav', 'davs', 'nfs', 'afp')


def normalize_uri(text):
    """'smb://host/share', 'ssh://user@host' (= sftp), 'host/share' is refused. -> (uri, '') or (None, error message)."""
    typed = (text or '').strip()
    if '://' not in typed:
        return None, 'Type a full address such as smb://server/share or sftp://user@host/folder'
    scheme, _, rest = typed.partition('://')
    scheme = scheme.lower()
    if scheme == 'ssh':
        scheme = 'sftp'
    if scheme not in NETWORK_SCHEMES:
        return None, 'Supported: ' + ', '.join(s + '://' for s in NETWORK_SCHEMES)
    if not rest.strip('/'):
        return None, 'The address needs a server name'
    return f'{scheme}://{rest}', ''


def read_network_bookmarks():
    """[(uri, label)] for the non-file:// lines of the GTK bookmarks file (shared with Nautilus / Thunar)."""
    out = []
    try:
        with open(bookmarks_file(), encoding='utf-8') as handle:
            lines = handle.read().splitlines()
    except OSError:
        return out
    for line in lines:
        uri, _, label = line.strip().partition(' ')
        scheme = uri.partition('://')[0].lower()
        if scheme in NETWORK_SCHEMES:
            out.append((uri, label.strip() or uri))
    return out


def add_network_bookmark(uri, label=None):
    if any(u == uri for u, _ in read_network_bookmarks()):
        return False
    lines = _all_lines()
    lines.append(uri + (' ' + label if label else ''))
    try:
        _write_lines(lines)
        return True
    except OSError:
        return False


def remove_network_bookmark(uri):
    lines = [line for line in _all_lines() if line.split(' ', 1)[0] != uri]
    try:
        _write_lines(lines)
        return True
    except OSError:
        return False


def connect_uri(uri, mount_operation, callback):
    """Mount a network location through GVFS. callback(ok, local_path_or_error_message)."""
    gfile = Gio.File.new_for_uri(uri)

    def finished(ok_or_error):
        path = gfile.get_path()
        if path and os.path.isdir(path):
            callback(True, path)
        elif path is None:
            callback(False, 'Connected, but this location has no folder on your computer (is gvfs-fuse installed?)')
        else:
            callback(False, 'Connected, but the folder cannot be read')

    def done(source, result):
        try:
            source.mount_enclosing_volume_finish(result)
        except GLib.Error as error:
            if not error.matches(Gio.io_error_quark(), Gio.IOErrorEnum.ALREADY_MOUNTED):
                hint = ' (install gvfs-backends for smb / sftp / ftp)' if error.matches(Gio.io_error_quark(), Gio.IOErrorEnum.NOT_SUPPORTED) else ''
                callback(False, error.message + hint)
                return
        finished(True)

    gfile.mount_enclosing_volume(Gio.MountMountFlags.NONE, mount_operation, None, done)


def list_drives(monitor=None):
    """Mounted local drives (mount point entries) and not-yet-mounted volumes (entries to mount). Network mounts are skipped."""
    monitor = monitor or Gio.VolumeMonitor.get()
    entries = []
    seen = set()
    devices = set()
    for mount in monitor.get_mounts():
        root = mount.get_root()
        path = root.get_path() if root is not None else None
        network = bool(path) and '/gvfs/' in path
        if path and mountinfo.is_cloud_path(path):
            continue                    # a cloud account is listed in the Cloud group, not a second time under Devices
        if not path or mount.is_shadowed() or (not network and _is_system_mount(path)):
            continue
        entry = FileEntry(mount.get_name() or os.path.basename(path), path, True, kind='network' if network else 'drive',
                          special='drive', subtitle=('Network location: ' if network else 'Mounted at ') + path)
        entry.ref = mount
        entries.append(entry)
        volume = mount.get_volume()
        if volume is not None:
            seen.add(volume.get_identifier('unix-device') or id(volume))
            devices.add(volume.get_identifier('unix-device') or '')
    for volume in monitor.get_volumes():
        devices.add(volume.get_identifier('unix-device') or '')
        if volume.get_mount() is not None or not volume.can_mount():
            continue
        key = volume.get_identifier('unix-device') or id(volume)
        if key in seen:
            continue
        entry = FileEntry(volume.get_name() or 'Drive', '', True, kind='drive', special='drive', subtitle='Not mounted — double-click to mount')
        entry.ref = volume
        entries.append(entry)
    try:
        from . import admin, diskmount
        entries.extend(diskmount.extra_entries(devices, include_mounted=admin.is_root()))
    except Exception as exc:     # lsblk missing or odd: the GVFS drives above are still shown
        log_warn(f'partition scan: {exc!r}')
    return entries


def admin_available():
    """True when an administrator window can be started (pkexec present, not already root)."""
    from . import admin
    return admin.available()


def recent_file():
    return os.path.join(GLib.get_user_data_dir(), 'recently-used.xbel')


def list_recent(limit=300, path=None):
    """Recently used files (freedesktop recently-used.xbel, shared with every GTK app), newest first, existing files only."""
    from .fs import entry_from_path
    bookmarks = GLib.BookmarkFile.new()
    try:
        bookmarks.load_from_file(path or recent_file())
    except GLib.Error:
        return []
    found = []
    for uri in bookmarks.get_uris():
        try:
            local = Gio.File.new_for_uri(uri).get_path()
            if not local or not os.path.exists(local):
                continue
            try:
                visited = bookmarks.get_visited_date_time(uri).to_unix()
            except Exception:
                visited = bookmarks.get_visited(uri)
            found.append((visited, local))
        except Exception as exc:
            log_warn(f'recent: {exc!r}')
    found.sort(reverse=True)
    entries = []
    for _visited, local in found[:limit]:
        entries.append(entry_from_path(local, subtitle=os.path.dirname(local)))
    return entries


def list_places(monitor=None, include_drives=True):
    """All entries of the Places view, in display order."""
    entries = []
    home = home_dir()
    entries.append(FileEntry('Home', home, True, kind='home', special='place'))
    entries.append(FileEntry('Recent', RECENT_LOCATION, True, kind='place', special='place', subtitle='Files you used lately'))
    for label, directory in _XDG:
        path = GLib.get_user_special_dir(directory)
        if path and quick_isdir(path) and os.path.normpath(path) != os.path.normpath(home):
            entries.append(FileEntry(label, path, True, kind='place', special='place'))
    listed = {e.path for e in entries}
    for path, label in read_bookmarks():
        if quick_isdir(path) and path not in listed:
            entries.append(FileEntry(label, path, True, kind='bookmark', special='bookmark'))
            listed.add(path)
    entries.append(FileEntry('File System', '/', True, kind='drive', special='place', subtitle='Root of this computer: /'))
    if include_drives and admin_available():
        entries.append(FileEntry('Administrator Root', '', True, kind='drive', special='admin', subtitle='Opens a window with full access to system files (asks for your password)'))
    if include_drives:
        try:
            entries.extend(list_drives(monitor))
        except Exception as exc:  # a broken volume monitor must not hide the other places
            log_warn(f'cannot list drives: {exc}')
        for uri, label in read_network_bookmarks():
            entry = FileEntry(label, '', True, kind='network', special='netbookmark', subtitle=uri)
            entry.ref = uri
            entries.append(entry)
        entries.append(FileEntry('Connect to Server…', '', True, kind='network', special='connect', subtitle='smb://, sftp://, ftp://, dav://, nfs://'))
    try:
        from .cloud import ui as cloud_ui
        entries.extend(cloud_ui.place_entries())      # cloud accounts: listed also while disconnected
    except Exception as exc:
        log_warn(f'cloud places: {exc!r}')
    entries.append(FileEntry('Trash', TRASH_LOCATION, True, kind='trash', special='place'))
    return entries


# ---- drive actions (async; callback(ok, error_message))
def mount_volume(volume, callback):
    from . import diskmount
    if isinstance(volume, dict):          # a partition found by lsblk (no GVFS volume behind it)
        diskmount.mount_device(volume['device'], callback)
        return
    device = volume.get_identifier('unix-device')

    def done(source, result):
        try:
            source.mount_finish(result)
            callback(True, '')
        except GLib.Error as error:
            if device:                    # GVFS refused (often "not authorized"): try udisksctl, then pkexec udisksctl
                diskmount.mount_device(device, callback)
            else:
                callback(False, error.message)
    volume.mount(Gio.MountMountFlags.NONE, Gtk_mount_operation(), None, done)


def Gtk_mount_operation():
    try:
        import gi
        gi.require_version('Gtk', '4.0')
        from gi.repository import Gtk
        return Gtk.MountOperation.new(None)
    except Exception:
        return None


def unmount(mount, callback, eject=False):
    from . import diskmount
    if isinstance(mount, dict):
        diskmount.unmount_device(mount['device'], callback, eject)
        return
    try:
        volume = mount.get_volume()
        device = volume.get_identifier('unix-device') if volume is not None else None
    except Exception:
        device = None

    def done(source, result):
        try:
            (source.eject_with_operation_finish if eject else source.unmount_with_operation_finish)(result)
            callback(True, '')
        except GLib.Error as error:
            if device:
                diskmount.unmount_device(device, callback, eject)
            else:
                callback(False, error.message)
    if eject and mount.can_eject():
        mount.eject_with_operation(Gio.MountUnmountFlags.NONE, None, None, done)
    else:
        mount.unmount_with_operation(Gio.MountUnmountFlags.NONE, None, None, done)
