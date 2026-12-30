# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
# Install a plugin from a folder, a .zip or a GitHub address; remove it; read the official catalogue (pure: no GTK).

import http.client
import io
import json
import os
import re
import shutil
import stat
import tempfile
import urllib.request
import zipfile

from .. import __version__
from . import manifest, registry

CATALOG_URL = 'https://raw.githubusercontent.com/iShowSomeone/hive-manager-plugins/main/index.json'
MAX_BYTES = 30 * 1024 * 1024
MAX_FILES = 2000
GITHUB_RE = re.compile(r'^https://github\.com/([\w.-]+)/([\w.-]+?)(?:\.git)?(?:/tree/([\w.-]+)(?:/(.+?))?)?/?$')


class InstallError(Exception):
    pass


def fetch(url, limit=MAX_BYTES):
    if not url.startswith('https://'):
        raise InstallError('Only https addresses are allowed')
    request = urllib.request.Request(url, headers={'User-Agent': f'hive-manager/{__version__}'})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            data = response.read(limit + 1)
    except (OSError, http.client.HTTPException) as exc:
        raise InstallError(f'Download failed: {exc}')
    if len(data) > limit:
        raise InstallError('The download is too large')
    return data


def github_zip_url(url):
    """'https://github.com/o/r[/tree/ref[/sub]]' -> (zip address, sub folder) or None."""
    match = GITHUB_RE.match(url.strip())
    if not match:
        return None
    owner, repo, ref, sub = match.groups()
    return f'https://github.com/{owner}/{repo}/archive/{ref or "HEAD"}.zip', (sub or '').strip('/')


def extract_zip(source, target, sub=''):
    """Unpack, refusing links, paths that leave the folder, and oversized archives."""
    try:
        with zipfile.ZipFile(source) as archive:
            infos = archive.infolist()
            if sub:       # one plugin of a repository that holds many: only its files count (GitHub wraps all in one folder)
                infos = [i for i in infos if i.filename.partition('/')[2].startswith(sub + '/')]
                if not infos:
                    raise InstallError('That folder is not in the repository')
            if len(infos) > MAX_FILES or sum(i.file_size for i in infos) > MAX_BYTES:
                raise InstallError('The archive is too large for a plugin')
            for info in infos:
                parts = info.filename.replace('\\', '/').split('/')
                if info.filename.startswith(('/', '\\')) or '..' in parts or stat.S_ISLNK(info.external_attr >> 16):
                    raise InstallError(f'Unsafe entry in the archive: {info.filename}')
            archive.extractall(target, infos)
    except (zipfile.BadZipFile, OSError) as exc:
        raise InstallError(f'Cannot read the archive: {exc}')


def _plugin_root(folder, sub=''):
    """The folder holding plugin.json: the top, or inside one wrapping folder (GitHub zips), then `sub`."""
    entries = os.listdir(folder)
    if not os.path.isfile(os.path.join(folder, 'plugin.json')) and len(entries) == 1 and os.path.isdir(os.path.join(folder, entries[0])):
        folder = os.path.join(folder, entries[0])
    root = os.path.realpath(os.path.join(folder, sub))
    if not (root + os.sep).startswith(os.path.realpath(folder) + os.sep) or not os.path.isfile(os.path.join(root, 'plugin.json')):
        raise InstallError('No plugin.json found there')
    return root


def install_folder(source):
    """Copy a plugin folder into place. It is left switched OFF, also when it replaces an older copy. -> manifest."""
    try:
        plugin = manifest.load(source, __version__)
    except manifest.ManifestError as exc:
        raise InstallError(str(exc))
    total = count = 0
    for base, dirs, files in os.walk(source):
        for name in dirs + files:
            path = os.path.join(base, name)
            if os.path.islink(path):
                raise InstallError(f'Links are not allowed in a plugin: {name}')
            count += 1
            total += os.path.getsize(path) if name in files else 0
        if count > MAX_FILES or total > MAX_BYTES:
            raise InstallError('The folder is too large for a plugin')
    home = registry.plugins_dir()
    target = os.path.join(home, plugin['id'])
    if os.path.realpath(source) == os.path.realpath(target):
        raise InstallError('That plugin is already in the plugins folder')
    os.makedirs(home, exist_ok=True)
    stage = tempfile.mkdtemp(prefix='.new-', dir=home)
    try:
        shutil.copytree(source, stage, dirs_exist_ok=True, ignore=shutil.ignore_patterns('__pycache__', '.git'))
        shutil.rmtree(target, ignore_errors=True)
        os.rename(stage, target)
    except OSError as exc:
        raise InstallError(f'Could not copy the plugin: {exc}')
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    registry.set_value('enabled', plugin['id'], False)
    registry.set_value('errors', plugin['id'], '')
    return plugin


def install(source):
    """`source`: a folder, a .zip file, or a GitHub address."""
    source = source.strip()
    with tempfile.TemporaryDirectory() as temp:
        if source.startswith('https://'):
            parsed = github_zip_url(source)
            if not parsed:
                raise InstallError('Use the address of a GitHub repository (or a folder inside it)')
            extract_zip(io.BytesIO(fetch(parsed[0])), temp, parsed[1])
            return install_folder(_plugin_root(temp, parsed[1]))
        path = os.path.expanduser(source)
        if os.path.isdir(path):
            return install_folder(path)
        if os.path.isfile(path) and zipfile.is_zipfile(path):
            extract_zip(path, temp)
            return install_folder(_plugin_root(temp))
    raise InstallError('Not a plugin folder, .zip file or GitHub address')


def remove(plugin):
    """Delete an installed plugin (its saved data stays). Plugins from HIVE_PLUGIN_PATH are never deleted."""
    home = os.path.realpath(registry.plugins_dir())
    folder = plugin['folder']
    if os.path.dirname(os.path.realpath(folder)) != home:
        raise InstallError('This plugin is not in the plugins folder; delete it yourself')
    if os.path.islink(folder):
        os.unlink(folder)
    else:
        shutil.rmtree(folder)
    for key in ('enabled', 'double_click', 'errors'):
        registry.set_value(key, plugin['id'], None)


def catalog(url=CATALOG_URL):
    """The official list -> [{id, name, version, description, url}], bad rows dropped."""
    try:
        data = json.loads(fetch(url, 512 * 1024).decode('utf-8'))
        rows = data['plugins']
    except (ValueError, KeyError, TypeError):
        raise InstallError('The catalogue could not be read')
    keys = ('id', 'name', 'version', 'description', 'url')
    return [{k: r[k] for k in keys} for r in rows if isinstance(r, dict) and all(isinstance(r.get(k), str) for k in keys)
            and github_zip_url(r['url'])]
