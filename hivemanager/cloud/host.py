# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Cloud features inside a Flatpak ("host mode").
#
# A cloud folder is a FUSE mount made by rclone, and a Flatpak sandbox cannot create mounts. The way out that other Flatpak apps use is
# to run the two tools (rclone, fusermount) and the tool installer on the user's own computer, outside the sandbox, through
# `flatpak-spawn --host`. That needs the permission `--talk-name=org.freedesktop.Flatpak` (it is in this app's Flatpak manifest) and
# the user's consent (the option `flatpak_cloud_host`, switched on from Preferences > Cloud or `hive-manager --set flatpak_cloud_host=true`).
#
# Everything here is a no-op outside a Flatpak or while the option is off: popen/run/which/exists behave exactly like
# subprocess.Popen / subprocess.run / shutil.which / os.path.exists. The rest of the Cloud code only needs these five functions as
# defaults, so it does not know whether it runs inside the sandbox.
#
# Files are shared by path: HOME is the real home folder inside the sandbox too, and the program's own folders (~/.var/app/<id>/...) are
# in it, so the config file, caches, logs and mount points that the Cloud code hands to rclone mean the same on both sides.

import os
import shutil
import subprocess
import time

from .. import runtime

OPTION = 'flatpak_cloud_host'
APP_ID = 'com.github.iShowSomeone.HiveManager'
PERMISSION = 'org.freedesktop.Flatpak'
OVERRIDE_COMMAND = f'flatpak override --user --talk-name={PERMISSION} {APP_ID}'
_FLATPAK_INFO = '/.flatpak-info'
_TTL = 20.0
_cache = {}


def in_flatpak(exists=os.path.exists):
    return bool(exists(_FLATPAK_INFO))


def enabled():
    """True when the Cloud code must run its programs on the host: inside a Flatpak, with the user's consent."""
    return in_flatpak() and bool(runtime.get(OPTION, False))


def configure_from_settings():
    """For code that runs without a window (the terminal commands): read the consent from the settings file."""
    from .. import config
    runtime.options.setdefault(OPTION, config.load()['options'].get(OPTION, False))


def forget():
    _cache.clear()


# ---- running a command on the host
def translate(argv, kwargs):
    """(argv, kwargs) for subprocess -> the same call through flatpak-spawn --host. The environment the caller built is passed as
    --env=KEY=VALUE for the variables that differ from this process's (the host command otherwise starts with the user session's
    own environment, which is what is wanted), and `cwd` becomes --directory."""
    kw = dict(kwargs)
    env = kw.pop('env', None)
    cwd = kw.pop('cwd', None)
    command = ['flatpak-spawn', '--host']
    if cwd:
        command.append(f'--directory={cwd}')
    for key, value in (env or {}).items():
        if os.environ.get(key) != value:
            command.append(f'--env={key}={value}')
    return command + [os.fspath(a) for a in argv], kw


def popen(argv, **kwargs):
    if enabled():
        argv, kwargs = translate(argv, kwargs)
    return subprocess.Popen(argv, **kwargs)


def run(argv, **kwargs):
    if enabled():
        argv, kwargs = translate(argv, kwargs)
    return subprocess.run(argv, **kwargs)


def _host_text(script, *args, timeout=10):
    try:
        done = subprocess.run(['flatpak-spawn', '--host', 'sh', '-c', script, 'sh', *args], capture_output=True, text=True,
                              timeout=timeout, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def _remembered(key, compute):
    now = time.monotonic()
    hit = _cache.get(key)
    if hit and now - hit[0] < _TTL:
        return hit[1]
    value = compute()
    _cache[key] = (now, value)
    return value


def which(name):
    """shutil.which, on the host when host mode is on."""
    if not enabled():
        return shutil.which(name)

    def look():
        text = _host_text('command -v "$1"', name)
        lines = (text or '').strip().splitlines()
        return lines[0] if lines else None
    return _remembered(('which', name), look)


def exists(path):
    """os.path.exists, on the host when host mode is on."""
    if not enabled():
        return os.path.exists(path)
    return _remembered(('exists', path), lambda: _host_text('test -e "$1" && echo yes', path) is not None)


def os_release():
    """The host's /etc/os-release text (inside the sandbox /etc/os-release describes the runtime, not the user's distribution)."""
    for path in ('/run/host/os-release', '/run/host/etc/os-release'):
        try:
            with open(path, encoding='utf-8') as handle:
                return handle.read()
        except OSError:
            pass
    text = _host_text('cat /etc/os-release')
    if text is None:
        raise OSError('the host os-release cannot be read')
    return text


# ---- can this Flatpak talk to the host?
class Status:
    def __init__(self, ok, code='', message=''):
        self.ok, self.code, self.message = ok, code, message


def check(timeout=8):
    """Run `true` on the host. code: '' (ok) | 'no_spawn' (flatpak-spawn missing) | 'denied' (the permission is missing) | 'failed'."""
    if not shutil.which('flatpak-spawn'):
        return Status(False, 'no_spawn', 'flatpak-spawn is not available in this sandbox.')
    try:
        done = subprocess.run(['flatpak-spawn', '--host', 'true'], capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return Status(False, 'failed', 'Your computer did not answer in time.')
    except OSError as exc:
        return Status(False, 'no_spawn', str(exc))
    if done.returncode == 0:
        return Status(True)
    return Status(False, 'denied', (done.stderr or '').strip()[:300] or 'The Flatpak was not allowed to start programs on your computer.')


def reachable():
    """check(), remembered for a short time (the Cloud page asks often)."""
    return _remembered(('check',), check)


# ---- where a helper may leave files that the host has to read
def shared_dir():
    """A folder both sides see at the same path (the sandbox's /tmp is private). None when not in host mode (the normal temp dir does)."""
    if not enabled():
        return None
    base = os.environ.get('XDG_CACHE_HOME') or os.path.join(os.path.expanduser('~'), '.cache')
    path = os.path.join(base, 'hive-manager', 'cloud', 'work')
    os.makedirs(path, exist_ok=True)
    return path
