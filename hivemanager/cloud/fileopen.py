# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Which cloud files Hive opens through its own file cache, and the glue that does it (path -> account/rel, option names, the rule
# "smart"). GTK-free except that the caller passes the window / ops manager.

import os

from .. import runtime
from . import filecache
from . import manager as manager_mod

SMART_MAX_BYTES = 200 * 1024 * 1024
VIEW_KINDS = ('image', 'audio', 'video')


def limit_bytes():
    choice = str(runtime.get('cloud_file_cache', '1024'))
    return 0 if choice == 'off' else int(choice) * 1024 * 1024 if choice.isdigit() else 1024 ** 3


def locate(path):
    """-> (account id, path relative to its mount) for a file of a CONNECTED cloud account, else None."""
    mgr = manager_mod.manager
    if mgr is None:
        return None
    account = mgr.account_for_path(path)
    if account is None:
        return None
    return account['id'], os.path.relpath(path, account['mount'])


def wants_cache(kind, content_type, size, name=''):
    """Open mode: smart (default) = pictures, sound, video and PDF up to 200 MB (things you look at, not edit); cached = every file
    (opens as a read-only copy); direct = never."""
    mode = runtime.get('cloud_open_mode', 'smart')
    if mode == 'direct' or limit_bytes() <= 0:
        return False
    if mode == 'cached':
        return True
    pdf = content_type in ('application/pdf', 'application/x-pdf') or str(name).lower().endswith('.pdf')
    return size <= SMART_MAX_BYTES and (kind in VIEW_KINDS or pdf)


def apply_limit():
    filecache.cache.limit = limit_bytes()


def cached_copy(path, mtime):
    """The local copy of a cloud file when Hive already holds one (no network): used for thumbnails and previews."""
    located = locate(path)
    if located is None:
        return None
    apply_limit()
    return filecache.cache.lookup_any(located[0], located[1], mtime)


def plan(path, kind, content_type, size, mtime):
    """-> ('direct', None) | ('cached', copy path) | ('download', (account, rel))."""
    located = locate(path)
    if located is None or not wants_cache(kind, content_type, size, path):
        return 'direct', None
    apply_limit()
    hit = filecache.cache.lookup(located[0], located[1], size, mtime)
    if hit:
        return 'cached', hit
    if size > filecache.cache.limit:
        return 'direct', None
    return 'download', located
