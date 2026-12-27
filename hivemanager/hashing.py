# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Hashes that are NOT used for security: the freedesktop thumbnail file names (MD5 of the URI, fixed by the specification), a stable
# colour per tag name, cache keys, and the checksums the inspector shows. On a system in FIPS mode (some RHEL / Fedora / Ubuntu Pro
# setups) hashlib refuses MD5 and SHA-1 unless the caller says the digest is not for security; this says so.

import hashlib


def new(name, data=b''):
    """hashlib.new(name, data) that also works under FIPS mode (Python 3.9+ takes `usedforsecurity`; older versions do not need it)."""
    try:
        return hashlib.new(name, data, usedforsecurity=False)      # novermin
    except TypeError:
        return hashlib.new(name, data)
