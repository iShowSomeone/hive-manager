# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Glue between the pane and the permanent listing cache (metacache.py): which paths are cached, FileEntry <-> rows.
# Only folders of a CONNECTED cloud account are cached or served from the cache: an unmounted ~/Cloud/X is an empty local folder and
# must never be "revived" from old data.

import os

from .. import runtime, workers
from . import manager as manager_mod
from . import metacache


def limit_bytes():
    choice = str(runtime.get('cloud_meta_cache', '100'))
    return 0 if choice == 'off' else int(choice) * 1024 * 1024 if choice.isdigit() else 100 * 1024 * 1024


def _locate(path):
    """-> (account id, path relative to the account's mount) or None."""
    mgr = manager_mod.manager
    if mgr is None or limit_bytes() <= 0:
        return None
    account = mgr.account_for_path(path)
    if account is None:
        return None
    rel = os.path.relpath(path, account['mount'])
    return account['id'], ('' if rel == '.' else rel)


def to_rows(entries):
    return [[e.name, bool(e.is_dir), e.content_type, int(e.size or 0), int(e.mtime or 0), bool(e.hidden), bool(e.symlink)]
            for e in entries if not e.special]


def signature(rows):
    return [tuple(r[:5]) for r in rows]


def cached_entries(path):
    """FileEntry list for `path` from the cache, or None (not cached / not a connected cloud folder / cache off)."""
    from ..fs import FileEntry, listed_type
    located = _locate(path)
    if located is None:
        return None
    metacache.cache.limit = limit_bytes()
    rows = metacache.cache.get(*located, touch=False)
    if rows is None:
        return None
    workers.submit(metacache.cache.touch, *located)
    try:
        return [FileEntry(r[0], os.path.join(path, r[0]), bool(r[1]), r[2] if r[1] else listed_type(r[0], r[2]), r[3], r[4], bool(r[5]), bool(r[6]))
                for r in rows]
    except (IndexError, TypeError, ValueError):
        return None


def store(path, entries):
    """Remember a REAL listing (the lister's result). Returns the rows when stored, else None."""
    located = _locate(path)
    if located is None:
        return None
    metacache.cache.limit = limit_bytes()
    rows = to_rows(entries)
    metacache.cache.put(*located, rows)
    return rows


def same_as_cached(path, entries):
    """True when the fresh listing equals what the cache just showed (then the view needs no redraw)."""
    located = _locate(path)
    if located is None:
        return False
    rows = metacache.cache.get(*located, touch=False)
    return rows is not None and signature(rows) == signature(to_rows(entries))
