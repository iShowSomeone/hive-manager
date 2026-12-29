# What kind of file a cloud file is, asked from the provider. A mounted folder only hands on NAMES, so a Google Drive file called
# "Physics [EV]" (no ".pdf") had no type, although Drive knows it is a PDF. `rclone lsjson` reports the provider's own type without
# downloading anything. GTK-free; fetch() runs on a worker thread.
import json
import os
import subprocess

from ..filetypes import classify
from ..log import log_warn
from . import controller, providers
from . import manager as manager_mod

_UNKNOWN = ('', 'application/octet-stream', 'application/x-zerosize')
_known = {}                     # path -> content type ('' = asked, the provider does not know either)


def learn(entries):
    """Remember the types of a listing that has them (the permanent listing cache), so the next fresh one needs no question."""
    for entry in entries or ():
        if not entry.is_dir and entry.content_type not in _UNKNOWN:
            _known[entry.path] = entry.content_type


def apply(entries):
    """Fill in remembered types. -> True when some file is still without a type and has not been asked about."""
    missing = False
    for entry in entries:
        if entry.is_dir or entry.content_type not in _UNKNOWN:
            continue
        found = _known.get(entry.path)
        if found:
            entry.content_type = found
            entry.kind = classify(found, entry.name, False)
        elif found is None:
            missing = True
    return missing


def lsjson_argv(rclone, config, account, folder):
    relative = os.path.relpath(folder, account['mount'])
    parts = [p for p in (account.get('root') or '', '' if relative == '.' else relative) if p]
    return providers.rclone_base(rclone, config) + ['lsjson', f"{account['remote']}:{'/'.join(parts)}", '--files-only', '--no-modtime',
                                                    '--contimeout', '20s', '--timeout', '30s', '--retries', '1']


def fetch(folder, paths, run=subprocess.run):
    """Ask the provider about the files of `folder`; `paths` are the ones without a type. -> True when something was learnt."""
    mgr = manager_mod.manager
    account = mgr.account_for_path(folder) if mgr is not None else None
    if account is None or account.get('engine') != 'rclone':
        return False
    env = mgr.env or mgr.check_environment()
    if not env.rclone:
        return False
    try:
        done = run(lsjson_argv(env.rclone, mgr.config_file(), account, folder), capture_output=True, text=True, timeout=60,
                   stdin=subprocess.DEVNULL, env=controller.clean_env())
        if done.returncode != 0:
            log_warn(f'cloud types: rclone lsjson failed ({done.returncode})')
            return False
        rows = json.loads(done.stdout or '[]')
        types = {os.path.join(folder, row['Name']): row.get('MimeType') or '' for row in rows}
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as exc:
        log_warn(f'cloud types: {type(exc).__name__}')
        return False
    learnt = False
    for path in paths:
        mime = types.get(path, '').split(';')[0].strip()
        _known[path] = '' if mime in _UNKNOWN else mime
        learnt = learnt or bool(_known[path])
    return learnt
