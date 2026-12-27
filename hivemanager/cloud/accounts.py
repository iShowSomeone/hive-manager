# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The list of cloud accounts (~/.config/hive-manager/cloud.json, mode 0600) and the rules for a mount folder.
# NO secrets in this file: tokens and (obscured) passwords live in rclone.conf (rclonecfg.py).

import json
import os
import secrets
import stat

from .. import config as hive_config
from . import providers

FIELDS = {'id': str, 'provider': str, 'engine': str, 'name': str, 'remote': str, 'mount': str, 'root': str, 'cache': str,
          'thumbnails': str, 'refresh': str, 'prefetch': str, 'read_only': bool, 'keep_connected': bool, 'connect_on_start': bool}
DEFAULTS = {'provider': 'gdrive', 'engine': 'rclone', 'name': '', 'remote': '', 'mount': '', 'root': '', 'cache': 'auto',
            'thumbnails': 'default', 'refresh': 'auto', 'prefetch': 'auto', 'read_only': False, 'keep_connected': False, 'connect_on_start': False}
MAX_ACCOUNTS = 24

# Directories that must never become a mount folder (compared after realpath).
SYSTEM_DIRS = ('/', '/bin', '/boot', '/dev', '/etc', '/home', '/lib', '/lib32', '/lib64', '/media', '/mnt', '/opt', '/proc', '/root',
               '/run', '/sbin', '/srv', '/sys', '/tmp', '/usr', '/var', '/snap')


def cloud_path():
    return os.path.join(hive_config.config_dir(), 'cloud.json')


def new_id(existing=()):
    while True:
        value = secrets.token_hex(4)
        if value not in existing:
            return value


def sanitize_account(raw, taken_ids=()):
    """-> a clean account dict or None. Unknown keys are dropped, wrong types fall back to the default, names/paths are cleaned."""
    if not isinstance(raw, dict):
        return None
    out = dict(DEFAULTS)
    for key, kind in FIELDS.items():
        if key in raw and isinstance(raw[key], kind) and not (kind is str and '\x00' in raw[key]):
            out[key] = raw[key]
    account_id = str(out.get('id', ''))
    if not account_id.isalnum() or len(account_id) > 16 or account_id in taken_ids:
        account_id = new_id(taken_ids)
    out['id'] = account_id
    if out['provider'] not in providers.PROVIDERS:
        return None
    if out['engine'] not in providers.PROVIDERS[out['provider']]['engines']:
        out['engine'] = providers.PROVIDERS[out['provider']]['engines'][0]
    if out['cache'] not in providers.CACHE_LEVELS:
        out['cache'] = 'auto'
    if out['refresh'] not in providers.REFRESH_LEVELS:
        out['refresh'] = 'auto'
    if out['prefetch'] not in providers.PREFETCH_LEVELS:
        out['prefetch'] = 'auto'
    if out['thumbnails'] not in ('default',) + providers.THUMB_POLICIES:
        out['thumbnails'] = 'default'
    out['name'] = providers.mount_dir_name(out['name'] or providers.PROVIDERS[out['provider']]['default_name'])
    if out['provider'] == 'custom':
        if not providers.valid_remote(out['remote']):
            return None                           # an existing rclone remote must have a plain name
    else:
        out['remote'] = providers.remote_name(account_id)
    out['root'] = out['root'].strip().strip('/')[:200] if '..' not in out['root'].split('/') else ''
    out['mount'] = os.path.abspath(os.path.expanduser(out['mount'])) if out['mount'] else providers.default_mount(out['name'])
    return out


def load(path=None):
    """-> list of accounts ([] when the file is missing or broken)."""
    try:
        with open(path or cloud_path(), encoding='utf-8') as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return []
    items = data.get('accounts') if isinstance(data, dict) else None
    result, ids = [], set()
    for raw in (items if isinstance(items, list) else [])[:MAX_ACCOUNTS]:
        account = sanitize_account(raw, ids)
        if account is not None:
            ids.add(account['id'])
            result.append(account)
    return result


def save(accounts, path=None):
    """Atomic write, mode 0600, folder 0700."""
    target = path or cloud_path()
    folder = os.path.dirname(target)
    os.makedirs(folder, mode=0o700, exist_ok=True)
    tmp = f'{target}.{os.getpid()}.tmp'
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as handle:
        json.dump({'version': 1, 'accounts': accounts}, handle, indent=2)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, target)
    return target


def find(accounts, account_id):
    for account in accounts:
        if account['id'] == account_id:
            return account
    return None


# ---------------------------------------------------------------- mount folder rules
class PathCheck:
    """ok / message (for the dialog) / code (for tests)."""

    def __init__(self, ok, code='ok', message=''):
        self.ok, self.code, self.message = ok, code, message

    def __bool__(self):
        return self.ok

    def __repr__(self):
        return f'PathCheck({self.ok}, {self.code!r})'


def _protected(real, home):
    """Folders that are never acceptable: the system directories, the home folder itself, its parents and the standard user folders."""
    if real in SYSTEM_DIRS or real == home or home.startswith(real.rstrip('/') + '/'):
        return True
    for name in ('Desktop', 'Documents', 'Downloads', 'Music', 'Pictures', 'Videos', 'Public', 'Templates', '.config', '.local', '.cache', '.ssh', '.gnupg'):
        if real == os.path.join(home, name) or real.startswith(os.path.join(home, name) + '/'):
            return True
    return False


def check_mount_dir(path, home=None, other_mounts=(), is_mountpoint=None):
    """May Hive mount here? Refuses: system / protected folders, the home folder, symlinks, files, non-empty folders, folders that
    are already a mount point, folders inside (or containing) another Hive cloud mount, folders that are not ours. A missing folder is
    fine when its parent exists and is writable (it is created with mode 0700 by `prepare_mount_dir`)."""
    home = os.path.realpath(home or os.path.expanduser('~'))
    is_mountpoint = is_mountpoint or os.path.ismount
    if not path or not str(path).strip():
        return PathCheck(False, 'empty', 'Choose a folder for the mount.')
    raw = os.path.abspath(os.path.expanduser(str(path)))
    if os.path.islink(raw):
        return PathCheck(False, 'symlink', 'The mount folder must not be a symbolic link.')
    real = os.path.realpath(raw)
    if _protected(real, home):
        return PathCheck(False, 'system', 'This folder is not allowed (system or personal folder). Use something like ~/Cloud/Name.')
    for other in other_mounts:
        other = os.path.realpath(other)
        if real == other or real.startswith(other + '/') or other.startswith(real + '/'):
            return PathCheck(False, 'overlap', 'Another cloud account already uses this folder.')
    if os.path.lexists(real):
        if not os.path.isdir(real):
            return PathCheck(False, 'notdir', 'This path is a file, not a folder.')
        if is_mountpoint(real):
            return PathCheck(False, 'mounted', 'Something is already mounted here.')
        try:
            owner_ok = os.stat(real).st_uid == os.getuid()
            if os.listdir(real):
                return PathCheck(False, 'nonempty', 'This folder is not empty. Choose an empty folder or a new name.')
        except OSError as exc:
            return PathCheck(False, 'unreadable', 'Cannot read this folder: %s' % exc.strerror)
        if not owner_ok:
            return PathCheck(False, 'owner', 'This folder belongs to another user.')
        if not os.access(real, os.W_OK | os.X_OK):
            return PathCheck(False, 'readonly', 'You cannot write to this folder.')
        return PathCheck(True)
    parent = os.path.dirname(real)
    if not os.path.isdir(parent):
        # ~/Cloud itself may be created; anything deeper needs an existing parent
        if os.path.dirname(parent) != home:
            return PathCheck(False, 'noparent', 'The parent folder does not exist.')
    elif not os.access(parent, os.W_OK | os.X_OK):
        return PathCheck(False, 'readonly', 'You cannot create a folder here.')
    return PathCheck(True)


def prepare_mount_dir(path, home=None, other_mounts=(), is_mountpoint=None):
    """Create the folder (0700, also ~/Cloud) when missing, after re-checking. -> PathCheck."""
    result = check_mount_dir(path, home, other_mounts, is_mountpoint)
    if not result:
        return result
    real = os.path.realpath(os.path.abspath(os.path.expanduser(path)))
    try:
        if not os.path.isdir(real):
            os.makedirs(os.path.dirname(real), mode=0o700, exist_ok=True)
            os.mkdir(real, 0o700)
        elif stat.S_IMODE(os.stat(real).st_mode) & 0o077:
            os.chmod(real, 0o700)
    except OSError as exc:
        return PathCheck(False, 'mkdir', 'Cannot create the folder: %s' % (exc.strerror or exc))
    return PathCheck(True)
