# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Provider specs and the argv lists of every external command. PURE: nothing here starts a process. Secrets never appear in an argv
# (a command line is readable by every user through `ps`): client secrets and passwords go into Hive's private rclone.conf
# (mode 0600) or through stdin; see rclonecfg.py.

import os
import re


ENGINES = ('rclone', 'megacmd')
CACHE_LEVELS = ('auto', 'light', 'balanced', 'full')
THUMB_POLICIES = ('never', 'cached-only', 'always')
# where a provider puts files deleted through the mount (rclone's default for each; '' / missing = they are gone for good)
RECYCLE_BINS = {'gdrive': 'Google Drive’s trash', 'onedrive': 'the OneDrive recycle bin', 'dropbox': 'Dropbox’s deleted files',
                'box': 'the Box trash'}
REFRESH_LEVELS = ('auto', 'fresh', 'fast')     # how long a folder listing may be reused: 5-10 minutes / 1 minute / 24 hours
PREFETCH_LEVELS = ('auto', 'on', 'off')

# id -> spec. `rclone_type` is rclone's backend name; `auth` decides which form the Add dialog shows:
#   oauth          browser sign-in through `rclone authorize <type>` (token stored by Hive in its private config)
#   user_password  MEGA: e-mail + password (rclone) or MEGAcmd
#   fields         a form (`fields`) written into the private config; secrets marked 'obscure' go through `rclone obscure -`
#   existing_remote  a remote the user made themselves
# field = (key, label, kind, required, default/choices): kind text | secret | obscured | choice. Key 'root' is the sub-folder / bucket.
PROVIDERS = {
    'gdrive': {'title': 'Google Drive', 'rclone_type': 'drive', 'auth': 'oauth', 'engines': ('rclone',), 'own_client': True,
               'default_name': 'Google Drive', 'icon': 'folder-remote-symbolic'},
    'onedrive': {'title': 'Microsoft OneDrive', 'rclone_type': 'onedrive', 'auth': 'oauth', 'engines': ('rclone',), 'post': 'onedrive',
                 'default_name': 'OneDrive', 'icon': 'folder-remote-symbolic'},
    'dropbox': {'title': 'Dropbox', 'rclone_type': 'dropbox', 'auth': 'oauth', 'engines': ('rclone',),
                'default_name': 'Dropbox', 'icon': 'folder-remote-symbolic'},
    'box': {'title': 'Box', 'rclone_type': 'box', 'auth': 'oauth', 'engines': ('rclone',),
            'default_name': 'Box', 'icon': 'folder-remote-symbolic'},
    'mega': {'title': 'MEGA', 'rclone_type': 'mega', 'auth': 'user_password', 'engines': ('rclone', 'megacmd'),
             'default_name': 'MEGA', 'icon': 'folder-remote-symbolic'},
    'webdav': {'title': 'Nextcloud / ownCloud / WebDAV', 'rclone_type': 'webdav', 'auth': 'fields', 'engines': ('rclone',),
               'default_name': 'Nextcloud', 'icon': 'folder-remote-symbolic',
               'fields': (('url', 'Server address (https://…)', 'text', True, ''),
                          ('vendor', 'Server type', 'choice', True, ('nextcloud', 'owncloud', 'other')),
                          ('user', 'User name', 'text', True, ''),
                          ('pass', 'Password (an app password is best)', 'obscured', True, ''))},
    's3': {'title': 'S3-compatible storage (AWS, Wasabi, Cloudflare R2, MinIO…)', 'rclone_type': 's3', 'auth': 'fields', 'engines': ('rclone',),
           'default_name': 'S3', 'icon': 'folder-remote-symbolic',
           'fields': (('provider', 'Provider', 'choice', True, ('AWS', 'Wasabi', 'Cloudflare', 'Minio', 'Other')),
                      ('access_key_id', 'Access key ID', 'text', True, ''),
                      ('secret_access_key', 'Secret access key', 'secret', True, ''),
                      ('endpoint', 'Endpoint (not needed for AWS)', 'text', False, ''),
                      ('region', 'Region (optional)', 'text', False, ''),
                      ('root', 'Bucket (optional)', 'text', False, ''))},
    'b2': {'title': 'Backblaze B2', 'rclone_type': 'b2', 'auth': 'fields', 'engines': ('rclone',),
           'default_name': 'Backblaze B2', 'icon': 'folder-remote-symbolic',
           'fields': (('account', 'Application key ID', 'text', True, ''),
                      ('key', 'Application key', 'secret', True, ''),
                      ('root', 'Bucket (optional)', 'text', False, ''))},
    'custom': {'title': 'Other rclone remote (advanced)', 'rclone_type': '', 'auth': 'existing_remote', 'engines': ('rclone',),
               'default_name': 'Cloud', 'icon': 'folder-remote-symbolic'},
}
CURATED = ('gdrive', 'onedrive', 'dropbox', 'box', 'mega', 'webdav', 's3', 'b2')    # the Add dialog's buttons

MEMORY_PLANS = {            # rclone VFS cache per resource profile (resources.py): the cache lives on DISK, not in RAM
    'light': {'mode': 'minimal', 'max_size': '256M'},
    'balanced': {'mode': 'writes', 'max_size': '1G'},
    'full': {'mode': 'full', 'max_size': '2G'},
}

SAFE_REMOTE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$')


def remote_name(account_id):
    """The rclone section name for an account. Only [A-Za-z0-9_-]: it ends up in argv, in a file and in an environment name."""
    return 'hive-' + re.sub(r'[^A-Za-z0-9]', '', str(account_id))[:24]


def valid_remote(name):
    return bool(SAFE_REMOTE.match(str(name or '')))


def cache_plan(level, profile):
    """-> {'mode', 'max_size'} for the account's cache choice ('auto' follows the resource profile)."""
    key = profile if level in ('auto', '', None) else level
    return dict(MEMORY_PLANS.get(key, MEMORY_PLANS['balanced']))


def rclone_base(rclone, config):
    """Every rclone call uses OUR config file and never reads the user's own ~/.config/rclone/rclone.conf."""
    return [rclone, '--config', config]


def authorize_argv(rclone, backend='drive'):
    """rclone's OAuth flow WITHOUT any prompt: opens the browser, listens on 127.0.0.1:53682 and prints the token between
    "--->" and "<---End paste". (`config reconnect` asks y/n questions on the terminal, which fails with "Failed to read line: EOF"
    when nothing answers.) The token is stored by Hive in its private config. A custom client id/secret travel in the ENVIRONMENT, never in argv."""
    return [rclone, 'authorize', backend]


def authorize_env(client_id='', client_secret='', read_only=False, backend='drive'):
    prefix = 'RCLONE_' + re.sub(r'[^A-Za-z0-9]', '', backend).upper()
    env = {}
    if backend == 'drive':
        env['RCLONE_DRIVE_SCOPE'] = 'drive.readonly' if read_only else 'drive'
    if client_id:
        env[prefix + '_CLIENT_ID'] = client_id
    if client_secret:
        env[prefix + '_CLIENT_SECRET'] = client_secret
    return env


def check_argv(rclone, config, remote, root=''):
    """A cheap connectivity / credentials test: list the top level only, fail fast."""
    return rclone_base(rclone, config) + ['lsd', f'{remote}:{root}', '--max-depth', '1', '--contimeout', '20s', '--timeout', '30s',
                                          '--retries', '1', '--low-level-retries', '1']


def about_argv(rclone, config, remote):
    return rclone_base(rclone, config) + ['about', remote + ':', '--json', '--contimeout', '20s', '--timeout', '30s', '--retries', '1']


def obscure_argv(rclone):
    """`rclone obscure -` reads the password from STDIN (never pass it as an argument)."""
    return [rclone, 'obscure', '-']


def mount_argv(rclone, config, account, mountpoint, cache_dir, log_file, profile='balanced', version=None):
    """The `rclone mount` command for an account (a dict from accounts.py). Rules: never --allow-non-empty, never
    --no-check-certificate, --umask 077 (only the user can read the files), per-account cache directory (removable with the account),
    log level NOTICE (no file names, no tokens)."""
    plan = cache_plan(account.get('cache', 'auto'), profile)
    remote = account.get('remote', '')
    root = account.get('root', '') or ''
    argv = rclone_base(rclone, config) + [
        'mount', f'{remote}:{root}', mountpoint,
        '--vfs-cache-mode', plan['mode'], '--vfs-cache-max-size', plan['max_size'], '--vfs-cache-max-age', '1h',
        '--cache-dir', cache_dir, '--umask', '077',
        '--log-file', log_file, '--log-level', 'NOTICE', '--volname', str(account.get('name', 'Cloud'))[:40] or 'Cloud',
        '--attr-timeout', '5s']                          # the kernel may reuse file attributes for 5 s: far fewer round trips per folder
    if account.get('read_only'):
        argv.append('--read-only')
    if plan['mode'] == 'full':
        argv += ['--vfs-read-ahead', '32M']
    # A hung or lost connection must fail after seconds (and be retried on a fresh one), not after the 1 minute / 5 minute defaults:
    # the perf log showed 9-35 s stalls on folders with a handful of entries.
    argv += ['--contimeout', '15s', '--timeout', '60s']
    if account.get('provider') == 'gdrive':
        # NEVER let rclone list several Drive folders in one query ("ListR"): Google's answer to such a query can silently LEAVE FILES
        # OUT (user report 2026-12-14: 2 of 9 files shown; rclone only detects the case where NOTHING comes back). Hive used
        # --fast-list here before. --disable ListR also holds when --fast-list comes from somewhere else.
        # The default API pacer waits 100 ms between calls, which makes every folder listing slow: 10 ms is the well-known safe speed-up.
        argv += ['--disable', 'ListR', '--dir-cache-time', '5m', '--poll-interval', '1m', '--drive-pacer-min-sleep', '10ms',
                 '--drive-pacer-burst', '200', '--drive-chunk-size', '64M', '--drive-use-trash']   # deleting goes to Drive's trash
    elif account.get('provider') in ('onedrive', 'dropbox'):
        argv += ['--dir-cache-time', '5m', '--poll-interval', '1m']         # short: change polling does not report everything
    else:
        argv += ['--dir-cache-time', '10m']             # no change polling: refresh the cache sooner
    cache_time = {'fresh': '1m', 'fast': '24h'}.get(account.get('refresh', 'auto'))
    if cache_time:
        argv[argv.index('--dir-cache-time') + 1] = cache_time
    if wants_prefetch(account) and (version is None or tuple(version) >= (1, 64, 0)):
        # Read the whole folder tree into memory in the background after mounting: later clicks are answered from memory.
        argv += ['--vfs-refresh']                        # never with --fast-list (see above)
    return argv


def wants_prefetch(account):
    """Pre-load the folder tree? Only when asked ('on'): without the combined Drive queries (see mount_argv) it costs one request per folder."""
    choice = account.get('prefetch', 'auto')
    if choice in ('on', 'off'):
        return choice == 'on'
    return bool(PROVIDERS.get(account.get('provider'), {}).get('prefetch'))


def unmount_argv(fusermount, mountpoint, lazy=False):
    return [fusermount, '-uz' if lazy else '-u', mountpoint]


# ---- MEGAcmd adapter. The command names live in ONE table so a different MEGAcmd release only needs a change here;
# `megacmd.diagnose()` (engine.py) checks what the installed release really offers before Hive relies on any of it.
MEGACMD = {
    'whoami': ['mega-whoami'],
    'fuse_add': ['mega-fuse-add'],       # + local path, remote path
    'fuse_remove': ['mega-fuse-remove'],  # + local path
    'fuse_enable': ['mega-fuse-enable'],  # + local path
    'fuse_disable': ['mega-fuse-disable'],
    'fuse_show': ['mega-fuse-show'],
    'help': ['mega-help'],
    'login': ['mega-login'],
}


def megacmd_whoami_argv():
    return list(MEGACMD['whoami'])


def megacmd_login_argv(email, code='', password=None):
    """`mega-login [--auth-code=CODE] EMAIL`: normally the password is NOT an argument (a command line is visible through `ps`): Hive
    types it at MEGAcmd's own password prompt through a pseudo-terminal. `password` is only passed for MEGAcmd releases that print their
    usage instead of asking (controller.megacmd_login's fallback). The one-time two-factor code is a documented option of mega-login."""
    argv = list(MEGACMD['login'])
    if code:
        argv.append('--auth-code=' + code)
    argv.append(email)
    if password is not None:
        argv.append(password)
    return argv


def megacmd_mount_name(mountpoint):
    """A mount NAME for MEGAcmd (it identifies a mount by name or local path). Without --name MEGAcmd derives the name from the remote
    folder, which is empty for the account root: the following fuse-enable then answered 'Identifier ... does not correspond to a valid
    mount name or local path' (user report 2026-12-12, MEGAcmd engine beside an rclone account). Hive names its mounts itself."""
    base = re.sub(r'[^A-Za-z0-9_.-]+', '-', os.path.basename(str(mountpoint).rstrip('/')) or 'cloud').strip('-') or 'cloud'
    return 'hive-' + base[:40]


def megacmd_add_argv(mountpoint, remote_path='/', name='', read_only=False):
    argv = list(MEGACMD['fuse_add'])
    if name:
        argv.append('--name=' + name)
    if read_only:
        argv.append('--read-only')
    return argv + [mountpoint, remote_path or '/']


def megacmd_enable_argv(identifier):
    return MEGACMD['fuse_enable'] + [identifier]


def megacmd_disable_argv(identifier):
    return MEGACMD['fuse_disable'] + [identifier]


def mount_dir_name(display_name):
    """Display name -> a safe folder name ('Google Drive' stays, '../x' and slashes do not survive)."""
    cleaned = re.sub(r'[\x00-\x1f/\\:*?"<>|]', ' ', str(display_name or ''))
    words = [w for w in cleaned.split() if w.strip('.')]            # '..' and '.' alone can never survive as a name
    return ' '.join(words).strip('.')[:48] or 'Cloud'


def default_mount(display_name, home=None):
    return os.path.join(home or os.path.expanduser('~'), 'Cloud', mount_dir_name(display_name))
