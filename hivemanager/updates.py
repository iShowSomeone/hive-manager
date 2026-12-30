# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
# "Check for Updates": asks GitHub which release is the latest. Runs only when the user clicks (pure: no GTK).

import urllib.request

from . import __version__
from .plugins.manifest import version_tuple

REPO_URL = 'https://github.com/iShowSomeone/hive-manager'
LATEST_URL = REPO_URL + '/releases/latest'      # redirects to .../releases/tag/vX.Y.Z (no API rate limit)


def tag_from_url(url):
    return url.rsplit('/releases/tag/', 1)[1].strip('/') if '/releases/tag/' in url else ''


def _final_url(url):
    request = urllib.request.Request(url, method='HEAD', headers={'User-Agent': f'hive-manager/{__version__}'})
    with urllib.request.urlopen(request, timeout=10) as response:
        return response.geturl()


def check(current=__version__, final_url=_final_url):
    """-> (state, text, release page) with state 'new' | 'current' | 'ahead' | 'error'."""
    try:
        address = final_url(LATEST_URL)
    except Exception as exc:                  # also http.client errors: the button must always come back
        return 'error', f'Could not check: {getattr(exc, "reason", exc)}', REPO_URL
    tag = tag_from_url(address)
    if not tag:
        return 'error', 'Could not check: no published release was found', REPO_URL
    latest, mine = version_tuple(tag), version_tuple(current)
    if latest > mine:
        return 'new', f'Version {tag.lstrip("v")} is available (you have {current}).', address
    if latest < mine:
        return 'ahead', f'You have {current}, which is newer than the latest release ({tag.lstrip("v")}).', address
    return 'current', f'You have the latest version ({current}).', address
