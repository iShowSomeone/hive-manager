# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# What is installed? (rclone, FUSE 3, MEGAcmd) + the text the Cloud page shows. The "Install missing tools" button
# (tools.py) can install them; Hive's OWN rclone copy (official build, ~/.local/share/hive-manager/bin) is preferred over the system one,
# because distribution builds may leave backends out (Debian/Ubuntu: no MEGA). All system access is injectable for tests.

import os
import re
import shutil
import subprocess


MIN_RCLONE = (1, 60, 0)
HIVE_BIN = os.path.join(os.environ.get('XDG_DATA_HOME') or os.path.expanduser('~/.local/share'), 'hive-manager', 'bin')
EXTRA_DIRS = ('/usr/local/bin', '/usr/bin', '/bin', '/opt/homebrew/bin', os.path.expanduser('~/.local/bin'), os.path.expanduser('~/bin'))


def which(name, finder=shutil.which, extra=EXTRA_DIRS, own=None):
    """Hive's own copy (`own` folder, only rclone is ever put there), else a binary on PATH, else the usual places (a desktop launcher
    often has a short PATH)."""
    if own:
        candidate = os.path.join(own, name)
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    found = finder(name)
    if found:
        return found
    for folder in extra:
        candidate = os.path.join(folder, name)
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return ''


def parse_version(text):
    """'rclone v1.65.0\\n- os/version: ...' -> (1, 65, 0); beta suffixes are ignored; None when not found."""
    match = re.search(r'v?(\d+)\.(\d+)(?:\.(\d+))?', str(text or ''))
    if not match:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3) or 0)


def rclone_version(path, run=subprocess.run):
    try:
        done = run([path, 'version'], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return parse_version((done.stdout or '').splitlines()[0] if done.stdout else '')


def rclone_backends(path, run=subprocess.run):
    """-> set of backend names this rclone was BUILT with (`rclone help backends`), or None when it cannot be asked. Distribution
    packages may leave some out (Debian/Ubuntu build rclone without MEGA: "didn't find backend called mega")."""
    try:
        done = run([path, 'help', 'backends'], capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    names = set()
    for line in (done.stdout or '').splitlines():
        match = re.match(r'^\s{1,4}([a-z0-9][a-z0-9_-]*)\s{2,}\S', line)
        if match:
            names.add(match.group(1))
    return names or None


def os_release_fields(reader=None):
    """-> {KEY: value} of /etc/os-release (values unquoted); {} when unreadable."""
    try:
        if reader:
            text = reader()
        else:
            with open('/etc/os-release', encoding='utf-8') as handle:
                text = handle.read()
    except OSError:
        return {}
    fields = {}
    for line in text.splitlines():
        key, eq, value = line.partition('=')
        if eq and key.strip() and not key.startswith('#'):
            fields[key.strip()] = value.strip().strip('"\'')
    return fields


def os_release(reader=None):
    """-> set of lower-case ids from /etc/os-release (ID and ID_LIKE)."""
    fields = os_release_fields(reader)
    ids = set()
    for key in ('ID', 'ID_LIKE'):
        ids.update(fields.get(key, '').lower().split())
    return ids


class Environment:
    """What the Cloud page needs to know. `problems(engine)` lists what is missing for an engine, in plain codes."""

    def __init__(self, rclone='', rclone_ver=None, fusermount='', dev_fuse=False, megacmd='', distro=(), backends=None,
                 own_rclone=False, release=None):
        self.rclone, self.rclone_version, self.fusermount, self.dev_fuse = rclone, rclone_ver, fusermount, dev_fuse
        self.megacmd, self.distro = megacmd, set(distro)
        self.backends = set(backends) if backends else None       # None = unknown (never blocks)
        self.own_rclone, self.release = own_rclone, dict(release or {})

    def has_backend(self, name):
        return not name or self.backends is None or name in self.backends

    def problems(self, engine='rclone', provider=''):
        """Missing pieces for an engine (and, for rclone, for one provider's backend) as codes: rclone, rclone_old,
        rclone_backend, megacmd, fuse, dev_fuse."""
        found = []
        if engine == 'rclone':
            if not self.rclone:
                found.append('rclone')
            elif self.rclone_version is not None and self.rclone_version < MIN_RCLONE:
                found.append('rclone_old')
            elif provider and not self.has_backend(_backend_of(provider)):
                found.append('rclone_backend')
        else:
            if not self.megacmd:
                found.append('megacmd')
        if not self.fusermount:
            found.append('fuse')
        elif not self.dev_fuse:
            found.append('dev_fuse')
        return found

    def ready(self, engine='rclone'):
        return not self.problems(engine)


def _backend_of(provider):
    from .providers import PROVIDERS
    return PROVIDERS.get(provider, {}).get('rclone_type', '')


def environment(finder=shutil.which, exists=os.path.exists, run=subprocess.run, os_reader=None, own=None):
    own = HIVE_BIN if own is None else own
    rclone = which('rclone', finder, own=own)
    release = os_release_fields(os_reader)
    return Environment(
        rclone=rclone, rclone_ver=rclone_version(rclone, run) if rclone else None,
        fusermount=which('fusermount3', finder) or which('fusermount', finder), dev_fuse=exists('/dev/fuse'),
        megacmd=which('mega-cmd', finder) or which('mega-whoami', finder), distro=os_release(lambda: '\n'.join(f'{k}={v}' for k, v in release.items())), backends=rclone_backends(rclone, run) if rclone else None,
        own_rclone=bool(own) and rclone == os.path.join(own, 'rclone'), release=release)


def install_hint(problem, distro=()):
    """One sentence for one missing piece. The "Install missing tools…" button (tools.py) does the work; the command for a terminal is
    only mentioned for people who prefer it."""
    from . import tools
    manager = tools.package_manager_for(set(distro))
    cmd = tools.manual_command(manager, ['rclone', 'fuse']) if manager else ''
    if problem in ('rclone', 'rclone_old'):
        head = ('rclone is not installed.' if problem == 'rclone'
                else 'Your rclone is older than 1.60.')
        return (head + ' ' + 'Press “Install missing tools…”: Hive Manager puts the official rclone in its own folder (no password needed).'
                + ((' Terminal:' + ' ' + cmd) if cmd and problem == 'rclone' else ''))
    if problem == 'rclone_backend':
        return ('The installed rclone was built without this service (Debian and Ubuntu leave MEGA out of their rclone). Press “Install '
                 'missing tools…” to get the official rclone in Hive Manager’s own folder, or choose MEGAcmd.')
    if problem in ('fuse', 'dev_fuse'):
        head = ('FUSE 3 is missing (fusermount3 was not found).' if problem == 'fuse'
                else '/dev/fuse is not available: the fuse kernel module or permissions are missing.')
        return head + ' ' + 'Press “Install missing tools…” (asks for your password).' + ((' Terminal:' + ' ' + cmd) if cmd and problem == 'fuse' else '')
    if problem == 'megacmd':
        return ('MEGAcmd is not installed. Press “Install missing tools…”: it uses your distribution’s package or MEGA’s official one, '
                 'without adding MEGA’s software source.')
    return ''


def hints(env):
    """-> [(problem code, text)] for the engine-independent view: everything missing for rclone (the primary engine)."""
    return [(code, install_hint(code, env.distro)) for code in env.problems('rclone')]
