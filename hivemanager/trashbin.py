# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The freedesktop.org Trash of the user's home volume ($XDG_DATA_HOME/Trash: files/ + info/*.trashinfo), read and managed
# directly so it works on every desktop without a GVFS trash daemon. Items trashed on other volumes (.Trash-UID) are not
# listed in v1.

import os
import shutil
from urllib.parse import quote, unquote

from .fs import entry_from_path
from .log import log_warn


def data_home():
    return os.environ.get('XDG_DATA_HOME') or os.path.join(os.path.expanduser('~'), '.local', 'share')


def trash_dir():
    return os.path.join(data_home(), 'Trash')


def files_dir():
    return os.path.join(trash_dir(), 'files')


def info_dir():
    return os.path.join(trash_dir(), 'info')


def parse_info(text):
    """-> (original_path or None, deletion_date string or '') from the text of a .trashinfo file."""
    original = ''
    date = ''
    for line in text.splitlines():
        if line.startswith('Path='):
            original = unquote(line[5:].strip())
        elif line.startswith('DeletionDate='):
            date = line[13:].strip()
    return (original or None), date


def info_text(original, date):
    return f'[Trash Info]\nPath={quote(original, safe="/")}\nDeletionDate={date}\n'


def read_info(name):
    try:
        with open(os.path.join(info_dir(), name + '.trashinfo'), encoding='utf-8', errors='replace') as handle:
            return parse_info(handle.read())
    except OSError:
        return None, ''


def list_trash():
    """FileEntry list for everything in the trash. entry.orig = original path, entry.subtitle = where it came from."""
    entries = []
    try:
        names = os.listdir(files_dir())
    except OSError:
        return entries
    for name in names:
        path = os.path.join(files_dir(), name)
        original, date = read_info(name)
        entry = entry_from_path(path, name=os.path.basename(original) if original else name,
                                subtitle=('from ' + os.path.dirname(original)) if original else '')
        entry.special = 'trashed'
        entry.orig = original
        entry.hidden = False
        entries.append(entry)
    return entries


def find_trashed(original):
    """Newest trashed item whose original path is `original` -> name in files/, or None."""
    best = None
    best_date = ''
    try:
        infos = os.listdir(info_dir())
    except OSError:
        return None
    for info in infos:
        if not info.endswith('.trashinfo'):
            continue
        name = info[:-len('.trashinfo')]
        path, date = read_info(name)
        if path == original and os.path.lexists(os.path.join(files_dir(), name)) and (best is None or date >= best_date):
            best, best_date = name, date
    return best


def restore(name):
    """Move files/<name> back to its original place (never overwriting). -> (ok, new_path_or_error)."""
    original, _ = read_info(name)
    source = os.path.join(files_dir(), name)
    if not original:
        return False, 'The original location of this item is unknown'
    destination = original
    os.makedirs(os.path.dirname(destination), exist_ok=True)
    if os.path.lexists(destination):
        from .fs import unique_name
        destination = os.path.join(os.path.dirname(original), unique_name(os.path.dirname(original), os.path.basename(original)))
    try:
        shutil.move(source, destination)
        os.remove(os.path.join(info_dir(), name + '.trashinfo'))
        return True, destination
    except OSError as exc:
        return False, str(exc)


def delete_forever(name):
    path = os.path.join(files_dir(), name)
    try:
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path)
        else:
            os.remove(path)
    except OSError as exc:
        return False, str(exc)
    try:
        os.remove(os.path.join(info_dir(), name + '.trashinfo'))
    except OSError:
        pass
    return True, ''


def empty():
    """Delete everything in the trash. -> (count, [errors])."""
    count, errors = 0, []
    try:
        names = os.listdir(files_dir())
    except OSError:
        names = []
    for name in names:
        ok, error = delete_forever(name)
        if ok:
            count += 1
        else:
            errors.append(f'{name}: {error}')
    try:
        for info in os.listdir(info_dir()):  # orphaned info files
            if not os.path.lexists(os.path.join(files_dir(), info[:-len('.trashinfo')])):
                os.remove(os.path.join(info_dir(), info))
    except OSError as exc:
        log_warn(f'trash cleanup: {exc}')
    return count, errors
