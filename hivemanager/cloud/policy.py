# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# How the rest of Hive Manager treats paths inside a cloud mount ("slow locations"): a thumbnail would DOWNLOAD the whole file, a
# folder statistic would list the whole tree over the network. Defaults are conservative: thumbnails `never`, no folder scans.

from .. import runtime
from . import mountinfo, providers

OVERRIDES = {}              # real mount path -> 'never' | 'cached-only' | 'always' (per-account choice), set by the manager


def set_overrides(mapping):
    OVERRIDES.clear()
    OVERRIDES.update({k: v for k, v in mapping.items() if v in providers.THUMB_POLICIES})


def thumbnail_mode(path):
    """'always' for ordinary paths; for a cloud path the account's choice, else the global option `cloud_thumbnails` (default never)."""
    if not mountinfo.is_cloud_path(path):
        return 'always'
    best, mode = -1, None
    for root, value in OVERRIDES.items():
        if (path == root or str(path).startswith(root + '/')) and len(root) > best:
            best, mode = len(root), value
    mode = mode or runtime.get('cloud_thumbnails', 'never')
    return mode if mode in providers.THUMB_POLICIES else 'never'


def skip_folder_scan(path):
    """Folder item counts / statistics / recursive sizes must not walk a remote tree (option `cloud_folder_info`, default off)."""
    return mountinfo.is_cloud_path(path) and not runtime.get('cloud_folder_info', False)


SMALL_PREVIEW_BYTES = 1024 * 1024


def preview_allowed(path, size=0, kind=''):
    """May the inspector / Miller preview READ this file? Ordinary paths: always. Cloud paths: `cloud_previews` = never (default) /
    small (images and text up to 1 MB, no PDF) / always. A preview downloads the file."""
    if not mountinfo.is_cloud_path(path):
        return True
    mode = runtime.get('cloud_previews', 'never')
    if mode == 'always':
        return True
    if mode == 'small':
        return kind != 'pdf' and 0 <= size <= SMALL_PREVIEW_BYTES
    return False


def search_is_flat(path):
    """Searching a cloud folder walks every sub-folder over the network: with `cloud_search` = folder (default) only the folder itself."""
    return mountinfo.is_cloud_path(path) and runtime.get('cloud_search', 'folder') == 'folder'


def skip_git(path):
    return mountinfo.is_cloud_path(path)


SPACE = {}                  # real mount path -> (free, total, when): filled by the manager from `rclone about`


def set_space(root, free, total):
    import time
    SPACE[root] = (free, total, time.monotonic())


def cached_space(path):
    """(free, total) for a path inside a cloud mount from the cache, or None. NEVER asks the filesystem: statvfs on a FUSE cloud mount
    is a network call that froze the whole window for 350 ms (perf.log)."""
    best = None
    for root, value in SPACE.items():
        if (path == root or str(path).startswith(root + '/')) and (best is None or len(root) > len(best[0])):
            best = (root, value)
    return (best[1][0], best[1][1]) if best else None
