# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# /proc/self/mountinfo: is a folder a mount point, which filesystem is under a path, and is a path "in the cloud" (slow, remote)?
# is_cloud_path() is called per thumbnail request, so the table is cached for a few seconds.

import os
import re
import time

CLOUD_FSTYPES = ('fuse.rclone', 'fuse.mega', 'fuse.megacmd')
_OCTAL = re.compile(r'\\([0-7]{3})')


def canonical(path):
    """An absolute path with the symbolic links of its FOLDER resolved, without touching `path` itself. os.path.realpath() does an
    lstat() on the last component, and for a cloud mount point that lstat goes through FUSE to rclone and waits whenever rclone is
    busy: on the main thread (CloudPaths.roots() runs every few seconds) that froze the whole window."""
    path = os.path.abspath(os.fspath(path))
    folder, name = os.path.split(path)
    return os.path.join(os.path.realpath(folder), name) if name else path


def _unescape(text):
    return _OCTAL.sub(lambda m: chr(int(m.group(1), 8)), text)


def parse(text):
    """-> [(mountpoint, fstype, source)] from mountinfo text (octal escapes such as \\040 are decoded)."""
    result = []
    for line in text.splitlines():
        left, sep, right = line.partition(' - ')
        fields = left.split()
        rest = right.split()
        if not sep or len(fields) < 5 or len(rest) < 2:
            continue
        result.append((_unescape(fields[4]), rest[0], _unescape(rest[1])))
    return result


def read(path='/proc/self/mountinfo'):
    try:
        with open(path, encoding='utf-8', errors='replace') as handle:
            return parse(handle.read())
    except OSError:
        return []


def is_mountpoint(path, table=None):
    real = canonical(path)
    return any(os.path.normpath(mp) == real for mp, _t, _s in (table if table is not None else read()))


def is_cloud_mount(path, table=None):
    """True when `path` is exactly a mount point of a cloud filesystem (rclone / MEGAcmd FUSE)."""
    real = canonical(path)
    return any(fstype in CLOUD_FSTYPES and os.path.normpath(mp) == real for mp, fstype, _s in (table if table is not None else read()))


class CloudPaths:
    """Cached answer to 'is this path inside a cloud mount?' (mount points known to Hive plus every fuse.rclone mount)."""
    TTL = 5.0

    def __init__(self, reader=read, clock=time.monotonic):
        self._reader, self._clock = reader, clock
        self._roots, self._stamp, self._extra = (), -1e9, set()

    def register(self, mountpoints):
        self._extra = {canonical(p) for p in mountpoints if p}
        self._stamp = -1e9

    def roots(self):
        now = self._clock()
        if now - self._stamp > self.TTL:
            found = {os.path.normpath(mp) for mp, fstype, _s in self._reader() if fstype in CLOUD_FSTYPES}      # the kernel's paths are real already
            self._roots = tuple(sorted(found | self._extra))
            self._stamp = now
        return self._roots

    def contains(self, path):
        if not path:
            return False
        target = str(path)
        for root in self.roots():
            if target == root or target.startswith(root + '/'):
                return True
        return False


paths = CloudPaths()


def is_cloud_path(path):
    return paths.contains(path)
