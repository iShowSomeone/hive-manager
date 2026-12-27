# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# rclone / MEGAcmd error text -> a code + a sentence a person can act on. Patterns come from the messages the tools print; unknown
# text falls back to a generic message with the (redacted) last line.

import re

from .rclonecfg import redact

# (code, regex, message factory). The first match wins; order = most specific first.
_RULES = [
    ('needs_code', r'(two.?factor|multi.?factor|\b2fa\b|\bmfa\b)[^\n]*(required|needed|is enabled)|EMFAREQUIRED',
     lambda: 'This account uses two-factor sign-in: enter the current 6-digit code from your authenticator app and sign in again.'),
    ('backend_missing', r"didn.t find backend called", lambda: ('This rclone was built without support for this service (Debian and Ubuntu '
     'leave MEGA out of their rclone package). Use “Install missing tools” to get the official rclone, or choose MEGAcmd.')),
    ('oauth_limit', r'rate_limit_exceeded|access blocked|this app has reached its sign-in rate limit',
     lambda: 'Google blocked the shared rclone sign-in key (rate limit). Create your own free Google client ID and enter it under “Use my own Google client”.'),
    ('port_busy', r'address already in use|bind: .*in use', lambda: 'Sign-in port 53682 is busy. Close other rclone sign-in windows and try again.'),
    ('needs_signin', r'invalid_grant|token has been expired or revoked|couldn.t fetch token|oauth2: cannot fetch token|401 unauthorized|failed to get oauth token|no token|token.*expired',
     lambda: 'The sign-in expired or was revoked. Use “Sign in again”.'),
    ('bad_credentials', r"couldn.t login|wrong (e-?mail|password)|object \(typically, node or user\) not found|login failed|invalid (user|password)|EACCESS|invalidaccesskeyid|signaturedoesnotmatch|bad_auth_token|invalid application key",
     lambda: 'Wrong e-mail or password (or the account needs two-factor sign-in: choose MEGAcmd for such accounts).'),
    ('blocked', r'EBLOCKED|account.*blocked|suspended', lambda: 'The provider has blocked this account.'),
    ('over_quota', r'EOVERQUOTA|storagequotaexceeded|over quota|quota exceeded', lambda: 'The cloud storage is full or over its transfer quota.'),
    ('rate_limited', r'ratelimitexceeded|too many requests|\b429\b|EAGAIN', lambda: 'The provider is limiting requests. Wait a few minutes.'),
    ('offline', r'no such host|dial tcp|network is unreachable|i/o timeout|temporary failure in name resolution|connection refused|context deadline exceeded|timeout awaiting',
     lambda: 'No connection to the provider. Check your internet connection.'),
    ('not_empty', r'directory already mounted|mountpoint is not empty|not empty', lambda: 'The mount folder is not empty or already in use.'),
    ('fuse_denied', r'operation not permitted|fusermount.*(permission|denied|not found)|/dev/fuse|fuse: device not found|failed to mount FUSE',
     lambda: 'FUSE is not usable: check that FUSE 3 is installed and /dev/fuse is accessible to you.'),
    ('stale', r'transport endpoint is not connected|input/output error', lambda: 'The mount stopped responding. Reconnect it.'),
    ('no_remote', r"didn.t find section in config file|section .* not found", lambda: 'The account is not configured in rclone (sign in again).'),
]


def explain(text):
    """-> (code, message). `text` is stderr / a log tail; the message never contains secrets."""
    body = str(text or '')
    for code, pattern, factory in _RULES:
        if re.search(pattern, body, re.IGNORECASE):
            return code, factory()
    last = ''
    for line in reversed(body.strip().splitlines()):
        if line.strip():
            last = line.strip()
            break
    last = redact(re.sub(r'^\S+\s+\S+\s+(ERROR|NOTICE|CRITICAL)\s*:?\s*', '', last))[:200]
    return 'unknown', 'Something went wrong.' + (f' ({last})' if last else '')
