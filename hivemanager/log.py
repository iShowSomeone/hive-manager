# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Port of log.js. Each distinct error is printed once per session (a failing frame callback would otherwise repeat
# itself 60 times a second) and at most MAX_ERRORS in total. Warnings / info only appear with HIVE_MANAGER_DEBUG set.

import os
import sys

PREFIX = '[hive-manager]'
MAX_ERRORS = 20
_debug = os.environ.get('HIVE_MANAGER_DEBUG') is not None
_seen = set()


def log_error(message):
    if len(_seen) >= MAX_ERRORS or message in _seen:
        return
    _seen.add(message)
    sys.stderr.write(f'{PREFIX} {message}\n')


def log_warn(message):
    if _debug:
        sys.stderr.write(f'{PREFIX} warning: {message}\n')


def log_info(message):
    if _debug:
        sys.stderr.write(f'{PREFIX} {message}\n')
