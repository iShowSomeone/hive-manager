# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Writing user data so that a logout, crash or power cut cannot leave half a file: write a temp file next to the target, flush it
# to the disk, rename it over the target, flush the folder entry. (Without the flushes the rename can reach the disk before the data
# does and the file comes back empty after an unclean end of the session.)

import os


def write_text(path, text, mode=None):
    os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
    temp = f'{path}.{os.getpid()}.tmp'
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    descriptor = os.open(temp, flags, mode if mode is not None else 0o644)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    except BaseException:
        try:
            os.remove(temp)
        except OSError:
            pass
        raise
    try:
        folder = os.open(os.path.dirname(path) or '.', os.O_RDONLY)
        try:
            os.fsync(folder)
        finally:
            os.close(folder)
    except OSError:
        pass
