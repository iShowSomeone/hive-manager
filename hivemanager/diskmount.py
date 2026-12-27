# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Mounting partitions that GVFS does not offer or refuses: lsblk lists the block devices, `udisksctl` mounts / unmounts them
# (polkit asks for a password when the system requires one) and, when that is refused, the same command is retried through
# pkexec. Used by the places sidebar for partitions without a GVFS volume and in the administrator window, which has no
# session bus and therefore no GVFS volume monitor.

import json
import os
import re
import subprocess

from . import workers
from .log import log_warn

SKIP_FS = {'', 'swap', 'crypto_LUKS', 'LVM2_member', 'linux_raid_member', 'zfs_member', 'ext_member', 'bcache'}
AUTH_WORDS = ('not authorized', 'not authorised', 'authentication', 'permission denied', 'polkit', 'not permitted', 'must be root')


def parse_lsblk(text):
    """lsblk -J output -> [{'device', 'name', 'label', 'fstype', 'size', 'mountpoint', 'removable'}] for mountable file systems."""
    try:
        data = json.loads(text)
    except ValueError:
        return []
    found = []

    def walk(nodes):
        for node in nodes or []:
            kind = node.get('type') or ''
            fstype = node.get('fstype') or ''
            if kind in ('part', 'disk', 'rom', 'lvm', 'crypt') and fstype not in SKIP_FS:
                points = node.get('mountpoints')
                mount = next((p for p in (points or []) if p), None) if points is not None else (node.get('mountpoint') or None)
                device = node.get('path') or ('/dev/' + (node.get('name') or ''))
                found.append({'device': device, 'name': node.get('label') or node.get('name') or os.path.basename(device),
                              'label': node.get('label') or '', 'fstype': fstype, 'size': int(node.get('size') or 0),
                              'mountpoint': mount or '', 'removable': bool(node.get('rm'))})
            walk(node.get('children'))
    walk(data.get('blockdevices'))
    return found


def list_partitions():
    for columns in ('NAME,PATH,LABEL,FSTYPE,SIZE,MOUNTPOINTS,RM,TYPE', 'NAME,PATH,LABEL,FSTYPE,SIZE,MOUNTPOINT,RM,TYPE'):
        try:
            out = subprocess.run(['lsblk', '-J', '-b', '-o', columns], capture_output=True, text=True, timeout=5)
        except (OSError, subprocess.SubprocessError) as exc:
            log_warn(f'lsblk: {exc!r}')
            return []
        if out.returncode == 0:
            return parse_lsblk(out.stdout)
    return []


# `lsblk` takes over a second on a busy disk and used to run on the main thread at every sidebar refresh (user's perf.log: 1.4 s
# stall). Its last answer is kept; the sidebar asks for a new one on a thread.
_CACHE = {'parts': None, 'scanning': False}


def partitions():
    """The last scan (scanning now only if there has never been one)."""
    if _CACHE['parts'] is None:
        _CACHE['parts'] = list_partitions()
    return _CACHE['parts']


def rescan_async(done):
    """Scan on a worker thread; done() is called on the main loop only when the answer CHANGED. -> False when a scan is running."""
    if _CACHE['scanning']:
        return False
    _CACHE['scanning'] = True
    from gi.repository import GLib

    def work():
        try:
            found = list_partitions()
        finally:
            _CACHE['scanning'] = False
        if found != _CACHE['parts']:
            _CACHE['parts'] = found
            GLib.idle_add(lambda: (done(), False)[1])
    workers.submit(work)
    return True


def needs_auth(text):
    low = (text or '').lower()
    return any(word in low for word in AUTH_WORDS)


def mounted_path(output):
    """'Mounted /dev/sdb1 at /run/media/me/DATA' -> '/run/media/me/DATA'."""
    match = re.search(r' at (/.*?)\.?\s*$', (output or '').strip())
    return match.group(1) if match else ''


def run_async(argv, callback):
    """Run a command without blocking the interface. callback(returncode, stdout, stderr) on the main loop."""
    from gi.repository import Gio, GLib
    try:
        process = Gio.Subprocess.new(argv, Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_PIPE)
    except GLib.Error as error:
        callback(127, '', error.message)
        return

    def finished(source, result):
        try:
            _ok, out, err = source.communicate_utf8_finish(result)
        except GLib.Error as error:
            callback(1, '', error.message)
            return
        callback(source.get_exit_status(), out or '', err or '')
    process.communicate_utf8_async(None, None, finished)


def _command(action, device, elevate):
    argv = ['udisksctl', action, '-b', device]
    return ['pkexec'] + argv if elevate else argv


def _elevation_possible():
    from . import admin
    return admin.available()


def mount_device(device, callback):
    """Mount a block device. callback(ok, mountpoint_or_error)."""
    def attempt(elevate):
        def done(code, out, err):
            if code == 0:
                callback(True, mounted_path(out))
            elif not elevate and needs_auth(err + out) and _elevation_possible():
                attempt(True)
            else:
                callback(False, (err or out).strip() or f'udisksctl exited with {code}')
        run_async(_command('mount', device, elevate), done)
    attempt(False)


def unmount_device(device, callback, eject=False):
    def attempt(elevate):
        def done(code, out, err):
            if code == 0:
                if eject:
                    run_async(_command('power-off', device, elevate), lambda *_a: callback(True, ''))
                else:
                    callback(True, '')
            elif not elevate and needs_auth(err + out) and _elevation_possible():
                attempt(True)
            else:
                callback(False, (err or out).strip() or f'udisksctl exited with {code}')
        run_async(_command('unmount', device, elevate), done)
    attempt(False)


def extra_entries(known_devices, include_mounted=False):
    """Sidebar entries for partitions GVFS did not list (and, in the administrator window, mounted ones too)."""
    from .fs import FileEntry
    from .places import _is_system_mount
    from .foldertools import format_size
    entries = []
    for part in partitions():
        if part['device'] in known_devices:
            continue
        mount = part['mountpoint']
        if mount:
            if not include_mounted or _is_system_mount(mount) or mount == '/':
                continue
        label = part['name'] + (f" ({format_size(part['size'])})" if part['size'] and not part['label'] else '')
        subtitle = f'Mounted at {mount}' if mount else f"Not mounted — click to mount ({part['device']})"
        entry = FileEntry(label, mount, True, kind='drive', special='drive', subtitle=subtitle)
        entry.ref = {'device': part['device'], 'mountpoint': mount}
        entries.append(entry)
    return entries
