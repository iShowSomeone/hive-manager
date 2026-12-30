# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
# Distribution packages a plugin declares in plugin.json "deps": which are missing, and how to install them (pure: no GTK).

import re
import shutil
import subprocess

from ..cloud import detect, tools

FAMILIES = {'apt': 'debian', 'pacman': 'arch', 'dnf': 'fedora', 'rpm-ostree': 'fedora', 'zypper': 'suse'}
NAME_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9+._-]{0,99}$')
# apt only: fresh lists first; never remove anything to satisfy a plugin; a name is a name, never a pattern
APT_SCRIPT = ('export DEBIAN_FRONTEND=noninteractive; apt-get update || true; '
              'exec apt-get install -y --no-install-recommends --no-remove -o APT::Cmd::Pattern-Only=true -- "$@"')


def safe_name(name):
    """A plain package name: no options, paths, addresses or package files (these reach a root command)."""
    return bool(NAME_RE.match(name)) and not name.endswith(('-', '.deb', '.rpm', '.zst', '.xz'))


def manager():
    return tools.package_manager_for(detect.os_release(), shutil.which)


def wanted(plugin, mgr=None):
    """The package names declared for this distribution ([] when none are)."""
    return list(plugin.get('deps', {}).get(FAMILIES.get(mgr or manager(), ''), []))


def _output(argv):
    return subprocess.run(argv, capture_output=True, text=True, timeout=30)


def missing(plugin, mgr=None, run=_output):
    """Declared packages that are not installed. A failing query counts as "not missing": never nag by mistake."""
    if not plugin.get('deps'):
        return []
    mgr = mgr or manager()
    names = wanted(plugin, mgr)
    if not names:
        return []
    try:
        if mgr == 'apt':
            have = set()
            for line in run(['dpkg-query', '-W', '-f=${db:Status-Status}\t${Package}\t${Provides}\n']).stdout.splitlines():
                status, _, rest = line.partition('\t')
                if status == 'installed':
                    package, _, provides = rest.partition('\t')
                    have.add(package)
                    have.update(p.split()[0] for p in provides.split(',') if p.strip())
            return [n for n in names if n not in have]
        if mgr == 'pacman':
            unmet = set(run(['pacman', '-T', '--', *names]).stdout.split())
            return [n for n in names if n in unmet]
        return [n for n in names if run(['rpm', '-q', '--whatprovides', n]).returncode != 0]
    except (OSError, subprocess.SubprocessError):
        return []


def command(mgr, names, prefix):
    """The argv that installs `names` as root; `prefix` is pkexec / run0."""
    if not names or not all(safe_name(n) for n in names):
        raise ValueError('unsafe package name')
    if mgr == 'apt':
        return [*prefix, '/bin/sh', '-c', APT_SCRIPT, 'sh', *names]
    return [*prefix, *tools.MANAGERS[mgr]['install'], *names]


def terminal_command(mgr, names):
    shown = {'apt': 'sudo apt install', 'pacman': 'sudo pacman -S', 'dnf': 'sudo dnf install', 'zypper': 'sudo zypper install',
             'rpm-ostree': 'rpm-ostree install'}.get(mgr, '')
    return f'{shown} {" ".join(names)}' if shown else ''


def install(names, mgr=None, prefix=None, run=subprocess.run):
    """Blocking (call from a thread). -> (ok, message)."""
    mgr = mgr or manager()
    prefix = tools.elevation() if prefix is None else prefix
    if not prefix:
        return False, f'No password dialog is available. Run in a terminal: {terminal_command(mgr, names)}'
    try:
        done = run(command(mgr, names, prefix), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                   text=True, errors='replace')
    except (OSError, ValueError) as exc:
        return False, f'Could not install: {exc}'
    if done.returncode in (126, 127):
        return False, 'Not installed: the password was not entered, or permission was refused.'
    if done.returncode != 0:
        tail = ' '.join((done.stdout or '').strip().splitlines()[-2:])[-250:]
        return False, f'The package manager failed: {tail}'
    if mgr == 'rpm-ostree':
        return True, 'Installed. Restart the computer to apply.'
    return True, 'Done. Dependencies installed.'
