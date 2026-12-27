# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Git repository summary for the inspector (uses the `git` command when installed; silent otherwise).

import os
import shutil
import subprocess


def parse_status(text):
    """Parse `git status --porcelain=v1 -b` -> {'branch', 'upstream', 'ahead', 'behind', 'modified', 'added', 'deleted', 'untracked', 'conflicts'}."""
    info = {'branch': '', 'upstream': '', 'ahead': 0, 'behind': 0, 'modified': 0, 'added': 0, 'deleted': 0, 'untracked': 0, 'conflicts': 0}
    for line in text.splitlines():
        if line.startswith('## '):
            head = line[3:]
            if head.startswith('No commits yet on '):
                info['branch'] = head[len('No commits yet on '):]
                continue
            if head.startswith('HEAD (no branch)'):
                info['branch'] = 'detached HEAD'
                continue
            branch, _, rest = head.partition('...')
            info['branch'] = branch
            if rest:
                upstream, _, tracking = rest.partition(' ')
                info['upstream'] = upstream
                for part in tracking.strip('[]').split(','):
                    part = part.strip()
                    if part.startswith('ahead '):
                        info['ahead'] = int(part[6:])
                    elif part.startswith('behind '):
                        info['behind'] = int(part[7:])
            continue
        code = line[:2]
        if code == '??':
            info['untracked'] += 1
        elif 'U' in code or code in ('AA', 'DD'):
            info['conflicts'] += 1
        elif 'D' in code:
            info['deleted'] += 1
        elif 'A' in code:
            info['added'] += 1
        elif code.strip():
            info['modified'] += 1
    return info


# A folder the user merely selects may belong to a repository they did not create (an unpacked download, a clone of a
# stranger's project). git runs programs named in that repository's own config, so this module neutralises the two
# settings that would run something during the read-only commands used here: `core.fsmonitor` (`git status` runs it)
# and `log.showSignature` (`git log` would start gpg). GIT_OPTIONAL_LOCKS=0 stops `git status` from refreshing the index,
# which would otherwise make the user's own `git commit` fail with "index.lock exists" while the inspector is open.
_GUARD = ['-c', 'core.fsmonitor=false', '-c', 'log.showSignature=false']


def _environment():
    env = dict(os.environ)
    env.update(GIT_OPTIONAL_LOCKS='0', GIT_TERMINAL_PROMPT='0', GIT_PAGER='cat')
    return env


def _run(path, *args, timeout=3):
    return subprocess.run(['git', *_GUARD, '-C', path, *args], capture_output=True, text=True, timeout=timeout, check=False,
                          stdin=subprocess.DEVNULL, env=_environment())


def read(path):
    """-> dict (see parse_status plus 'root', 'last', 'remote', 'clean') when `path` is inside a git work tree, else None."""
    if not shutil.which('git'):
        return None
    try:
        top = _run(path, 'rev-parse', '--show-toplevel')
        if top.returncode != 0:
            return None
        info = parse_status(_run(path, 'status', '--porcelain=v1', '-b').stdout)
        info['root'] = top.stdout.strip()
        log = _run(path, 'log', '-1', '--pretty=%h%x09%s%x09%cr')
        info['last'] = log.stdout.strip().split('\t') if log.returncode == 0 and log.stdout.strip() else []
        remote = _run(path, 'remote', 'get-url', 'origin')
        info['remote'] = remote.stdout.strip() if remote.returncode == 0 else ''
        info['clean'] = not any(info[k] for k in ('modified', 'added', 'deleted', 'untracked', 'conflicts'))
        return info
    except (OSError, subprocess.SubprocessError):
        return None
