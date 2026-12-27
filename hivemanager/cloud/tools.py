# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# "Install missing tools": rclone, FUSE 3 and MEGAcmd without a terminal, on any distribution.
#
#   rclone   -> the OFFICIAL build from downloads.rclone.org, checked against its SHA256SUMS, unpacked into Hive's own folder
#               (detect.HIVE_BIN). No password: nothing outside the user's home changes. Distribution packages are not used because
#               they can be old and may leave backends out (Debian/Ubuntu build rclone without MEGA: "didn't find backend called mega").
#   FUSE 3   -> the distribution's package through its package manager, as root through pkexec (or run0): ONE password prompt.
#   MEGAcmd  -> (1) the distribution's own package when its repositories have one (Debian 13+/Ubuntu 25.10+ ship `megacmd`); else
#               (2) MEGA's official package for exactly this release, downloaded once and installed as a local file. Hive never adds
#               MEGA's software source; a source the package itself adds is removed again, because a MEGA source for the wrong release
#               breaks every later system update (what the user's apt did). (3) No matching package (Arch derivatives on new libs,
#               NixOS, immutable systems, a release MEGA has no build for): Hive says so and recommends rclone for MEGA.
#
# Everything that touches the system is injectable (run, popen, fetch, finder, exists), so the plan, the root script and the download
# checks are tested without network or root. The root script is plain POSIX sh with every value shell-quoted.

import hashlib
import os
import platform
import re
import shlex
import shutil
import subprocess
import tempfile
import threading
import zipfile

from . import detect, host

RCLONE_BASE = 'https://downloads.rclone.org'
MEGA_BASE = 'https://mega.nz/linux/repo'
USER_AGENT = 'HiveManager-ToolInstaller'
MARK = '[hive] '                 # lines of the root script that Hive shows as progress

# --------------------------------------------------------------------------------------------- package managers
# id -> spec. ids: /etc/os-release ID / ID_LIKE values that select it. names: logical tool -> package. install / local: argv prefixes.
# refresh: run first (failure tolerated). query: argv prefix to ask (no root) whether the repositories have a package.
MANAGERS = {
    'apt': {'bin': 'apt-get', 'ids': {'debian', 'ubuntu', 'linuxmint', 'pop', 'pika', 'pikaos', 'elementary', 'zorin', 'kali', 'raspbian',
                                      'neon', 'devuan', 'mx', 'deepin', 'parrot', 'pureos', 'tuxedo', 'vanilla', 'bodhi', 'peppermint'},
            'install': ['apt-get', 'install', '-y', '--no-install-recommends'], 'local': ['apt-get', 'install', '-y', '--no-install-recommends'],
            'refresh': ['apt-get', 'update'], 'query': ['apt-cache', 'policy'], 'repos': '/etc/apt/sources.list.d', 'pkg': 'deb',
            'names': {'fuse': 'fuse3', 'rclone': 'rclone', 'megacmd': 'megacmd'}},
    'rpm-ostree': {'bin': 'rpm-ostree', 'ids': set(), 'install': ['rpm-ostree', 'install', '--idempotent', '--allow-inactive'],
                   'local': ['rpm-ostree', 'install', '--idempotent'], 'refresh': None, 'query': None, 'repos': '/etc/yum.repos.d', 'pkg': 'rpm',
                   'names': {'fuse': 'fuse3', 'rclone': 'rclone', 'megacmd': 'megacmd'}, 'reboot': True},
    'dnf': {'bin': 'dnf', 'ids': {'fedora', 'rhel', 'centos', 'rocky', 'almalinux', 'ol', 'nobara', 'ultramarine', 'openmandriva'},
            'install': ['dnf', 'install', '-y'], 'local': ['dnf', 'install', '-y'], 'refresh': None, 'query': ['dnf', '-q', 'repoquery'],
            'repos': '/etc/yum.repos.d', 'pkg': 'rpm', 'names': {'fuse': 'fuse3', 'rclone': 'rclone', 'megacmd': 'megacmd'}},
    'zypper': {'bin': 'zypper', 'ids': {'opensuse', 'suse', 'opensuse-tumbleweed', 'opensuse-leap', 'opensuse-slowroll', 'sles', 'opensuse-microos'},
               'install': ['zypper', '--non-interactive', 'install', '--no-recommends'],
               'local': ['zypper', '--non-interactive', 'install', '--no-recommends'], 'refresh': None,
               'query': ['zypper', '--non-interactive', '--quiet', 'search', '-x'], 'repos': '/etc/zypp/repos.d', 'pkg': 'rpm',
               'names': {'fuse': 'fuse3', 'rclone': 'rclone', 'megacmd': 'megacmd'}},
    'pacman': {'bin': 'pacman', 'ids': {'arch', 'manjaro', 'endeavouros', 'cachyos', 'garuda', 'artix', 'arcolinux', 'steamos', 'rebornos'},
               'install': ['pacman', '-S', '--needed', '--noconfirm'], 'local': ['pacman', '-U', '--needed', '--noconfirm'], 'refresh': None,
               'query': ['pacman', '-Si'], 'repos': '', 'pkg': 'pacman', 'names': {'fuse': 'fuse3', 'rclone': 'rclone', 'megacmd': 'megacmd'}},
    'xbps': {'bin': 'xbps-install', 'ids': {'void'}, 'install': ['xbps-install', '-Sy'], 'local': None, 'refresh': None,
             'query': ['xbps-query', '-R'], 'repos': '', 'pkg': '', 'names': {'fuse': 'fuse3', 'rclone': 'rclone', 'megacmd': 'megacmd'}},
    'apk': {'bin': 'apk', 'ids': {'alpine', 'postmarketos'}, 'install': ['apk', 'add'], 'local': None, 'refresh': None,
            'query': ['apk', 'search', '-x'], 'repos': '', 'pkg': '', 'names': {'fuse': 'fuse3', 'rclone': 'rclone', 'megacmd': 'megacmd'}},
    'emerge': {'bin': 'emerge', 'ids': {'gentoo', 'funtoo', 'calculate'}, 'install': ['emerge', '--ask=n', '--noreplace'], 'local': None,
               'refresh': None, 'query': None, 'repos': '', 'pkg': '', 'names': {'fuse': 'sys-fs/fuse:3', 'rclone': 'net-misc/rclone'}},
    'eopkg': {'bin': 'eopkg', 'ids': {'solus'}, 'install': ['eopkg', 'install', '-y'], 'local': None, 'refresh': None, 'query': None,
              'repos': '', 'pkg': '', 'names': {'fuse': 'fuse3', 'rclone': 'rclone'}},
    'urpmi': {'bin': 'urpmi', 'ids': {'mageia'}, 'install': ['urpmi', '--auto'], 'local': None, 'refresh': None, 'query': None,
              'repos': '', 'pkg': '', 'names': {'fuse': 'fuse3', 'rclone': 'rclone'}},
}
FALLBACK_ORDER = ('apt', 'dnf', 'zypper', 'pacman', 'xbps', 'apk', 'emerge', 'eopkg', 'urpmi')
UNSUPPORTED_IDS = {'nixos': 'nixos'}

# Ubuntu codenames -> version, for derivatives (Mint, Pop, Zorin, elementary...) that only report UBUNTU_CODENAME
UBUNTU_CODENAMES = {'focal': '20.04', 'jammy': '22.04', 'mantic': '23.10', 'noble': '24.04', 'oracular': '24.10', 'plucky': '25.04',
                    'questing': '25.10', 'resolute': '26.04'}
DEBIAN_CODENAMES = {'bullseye': '11', 'bookworm': '12', 'trixie': '13', 'forky': '14'}


def package_manager_for(ids, finder=None, exists=host.exists):
    """-> manager key for these os-release ids ('' when unknown). `finder` (shutil.which) also confirms the binary and is used to
    guess on an unknown distribution; an ostree system (Silverblue, Kinoite, Bazzite...) uses rpm-ostree, never dnf."""
    ids = {str(i).lower() for i in (ids or ())}
    if ids & set(UNSUPPORTED_IDS):
        return ''
    if exists('/run/ostree-booted') and (finder is None or finder('rpm-ostree')):
        return 'rpm-ostree'
    for key in FALLBACK_ORDER:
        if ids & MANAGERS[key]['ids'] and (finder is None or finder(MANAGERS[key]['bin'])):
            return key
    if finder is not None:
        for key in FALLBACK_ORDER:
            if finder(MANAGERS[key]['bin']):
                return key
    return ''


def manual_command(manager, tools):
    """'sudo apt-get install -y ... fuse3' for people who prefer a terminal ('' when unknown)."""
    spec = MANAGERS.get(manager)
    if not spec:
        return ''
    names = [spec['names'][t] for t in tools if t in spec['names']]
    shown = {'apt': ['apt', 'install'], 'dnf': ['dnf', 'install'], 'zypper': ['zypper', 'install'], 'pacman': ['pacman', '-S']}.get(manager, spec['install'])
    return ('sudo ' + ' '.join(shown + names)) if names else ''


def machine_arch(machine=None):
    """uname machine -> (rclone arch, deb arch, rpm arch) or None for an unknown CPU."""
    m = (machine or platform.machine() or '').lower()
    table = {'x86_64': ('amd64', 'amd64', 'x86_64'), 'amd64': ('amd64', 'amd64', 'x86_64'), 'aarch64': ('arm64', 'arm64', 'aarch64'),
             'arm64': ('arm64', 'arm64', 'aarch64'), 'armv7l': ('arm-v7', 'armhf', 'armv7hl'), 'armv6l': ('arm-v6', 'armhf', ''),
             'i686': ('386', 'i386', 'i686'), 'i386': ('386', 'i386', 'i686')}
    return table.get(m)


def elevation(finder=host.which):
    """-> argv prefix that runs a command as root with a graphical password prompt: pkexec (polkit) or run0 (systemd >= 256);
    [] when neither exists (then Hive only shows the terminal command)."""
    for name, prefix in (('pkexec', ['pkexec']), ('run0', ['run0', '--background='])):
        path = finder(name)
        if path:
            return [path] + prefix[1:]
    return []


# --------------------------------------------------------------------------------------------- plan
class Step:
    """One thing to install. method: official (rclone into Hive's folder) / package (distribution package, root) / local (a package
    file from MEGA, root) / clean (remove MEGA software sources, root) / unavailable / manual. `chosen` is what the dialog's switch says."""

    def __init__(self, tool, method, title, detail, root=False, package='', url='', sha256='', chosen=True, key_url=''):
        self.tool, self.method, self.title, self.detail, self.root = tool, method, title, detail, root
        self.package, self.url, self.sha256, self.chosen, self.key_url = package, url, sha256, chosen, key_url

    def __repr__(self):
        return f'Step({self.tool!r}, {self.method!r}, package={self.package!r}, url={self.url!r})'


def needed_tools(env, engine='rclone', provider='', want_megacmd=False):
    """-> ['rclone', 'fuse', 'megacmd'] subset that is missing or unusable for this engine/provider. With no engine context (Cloud page)
    rclone + FUSE are checked; MEGAcmd only when asked for (`want_megacmd`) or when the engine is megacmd."""
    found = []
    if getattr(env, 'flatpak', False) and not getattr(env, 'host_mode', False):
        return found                                  # Cloud features are off in this Flatpak: nothing to install until the user turns them on
    problems = set(env.problems('rclone', provider=provider if engine == 'rclone' else ''))
    if engine == 'rclone' and problems & {'rclone', 'rclone_old', 'rclone_backend'}:
        found.append('rclone')
    if not env.fusermount or not env.dev_fuse:
        found.append('fuse')
    if (engine == 'megacmd' or want_megacmd) and not env.megacmd:
        found.append('megacmd')
    return found


def plan(env, tools, megacmd_source=None, finder=host.which, exists=host.exists, machine=None, mega_sources=None):
    """-> [Step] for the missing `tools`. `megacmd_source` is the result of resolve_megacmd() (it needs the network and the package
    manager, so the dialog computes it in a worker first); `mega_sources` = existing MEGA software source files (for the clean step)."""
    manager = package_manager_for(env.distro, finder, exists)
    spec = MANAGERS.get(manager)
    steps = []
    if 'rclone' in tools:
        arch = machine_arch(machine)
        if arch:
            steps.append(Step('rclone', 'official', 'rclone (official build)',
                              ('Downloaded from rclone.org, checked against its published checksum and kept in Hive Manager’s own folder. '
                                'It includes every service (also MEGA) and needs no password.')))
        else:
            steps.append(Step('rclone', 'manual', 'rclone', 'There is no official rclone for this processor (%s).' % (machine or platform.machine()),
                              chosen=False))
    if 'fuse' in tools:
        if spec and 'fuse' in spec['names']:
            steps.append(Step('fuse', 'package', 'FUSE 3', 'From your distribution (%s package “%s”). Asks for your password.' % (manager, spec['names']['fuse']),
                              root=True, package=spec['names']['fuse']))
        elif env.distro & set(UNSUPPORTED_IDS):
            steps.append(Step('fuse', 'manual', 'FUSE 3', 'On NixOS add fuse3 to your configuration (programs.fuse) and rebuild.', chosen=False))
        else:
            steps.append(Step('fuse', 'manual', 'FUSE 3', 'Your package manager was not recognised. Install FUSE 3 (fuse3) with it.', chosen=False))
    if 'megacmd' in tools:
        source = megacmd_source or ('unavailable', '', '', '')
        kind, package, url, sha = source[0], source[1], source[2], source[3] if len(source) > 3 else ''
        key_url = source[4] if len(source) > 4 else ''
        if kind == 'distro' and spec:
            steps.append(Step('megacmd', 'package', 'MEGAcmd', 'From your distribution’s own repositories (package “%s”). Asks for your password.' % package,
                              root=True, package=package))
        elif kind == 'mega' and spec and spec.get('local'):
            steps.append(Step('megacmd', 'local', 'MEGAcmd',
                              ('MEGA’s official package for this release (%s). Installed as a single file: MEGA’s software source is NOT added, '
                                'and one the package adds is removed again (it can break system updates). Asks for your password.') % package,
                              root=True, package=package, url=url, sha256=sha, key_url=key_url))
        else:
            steps.append(Step('megacmd', 'unavailable', 'MEGAcmd',
                              ('No MEGAcmd package fits this system (%s). Use rclone for MEGA instead (two-factor accounts excepted), or get '
                                'MEGAcmd from https://mega.io/cmd.') % (env.release.get('PRETTY_NAME') or ', '.join(sorted(env.distro)) or 'unknown'),
                              chosen=False))
    if mega_sources and spec and spec.get('repos'):
        steps.append(Step('clean', 'clean', 'Remove MEGA’s software source',
                          'Found: %s. A MEGA source for another release makes “apt update” / system updates fail. Turn on to remove it.'
                          % ', '.join(os.path.basename(p) for p in mega_sources), root=True, chosen=False, package=' '.join(mega_sources)))
    return steps


def existing_mega_sources(env, finder=host.which, exists=host.exists, lister=os.listdir, reader=None):
    """Software-source files of the package manager that point at mega.nz (added earlier by MEGA's packages or by hand)."""
    spec = MANAGERS.get(package_manager_for(env.distro, finder, exists))
    folder = spec.get('repos') if spec else ''
    if not folder:
        return []
    try:
        names = sorted(lister(folder))
    except OSError:
        return []
    found = []
    for name in names:
        path = os.path.join(folder, name)
        try:
            text = reader(path) if reader else open(path, encoding='utf-8', errors='replace').read()
        except OSError:
            continue
        if 'mega.nz' in text or 'mega.io' in text:
            found.append(path)
    return found


# --------------------------------------------------------------------------------------------- MEGAcmd source
def mega_release_dirs(release):
    """os-release fields -> MEGA repository folder names to try, most exact first ([] when MEGA has no build family for it)."""
    rid = release.get('ID', '').lower()
    like = set(release.get('ID_LIKE', '').lower().split()) | {rid}
    version = release.get('VERSION_ID', '')
    if rid == 'raspbian':
        return [f'Raspbian_{version.split(".")[0]}'] if version else []
    if rid == 'ubuntu' and version:
        return [f'xUbuntu_{version}']
    codename = release.get('UBUNTU_CODENAME', '').lower()
    if codename in UBUNTU_CODENAMES:
        return [f'xUbuntu_{UBUNTU_CODENAMES[codename]}']
    if 'ubuntu' in like and rid != 'ubuntu':
        return []                                   # an Ubuntu derivative that does not say which Ubuntu: do not guess
    if rid == 'debian' or 'debian' in like:
        major = version.split('.')[0] if version and rid == 'debian' else ''
        code = release.get('VERSION_CODENAME', '').lower()
        if not major and code in DEBIAN_CODENAMES:
            major = DEBIAN_CODENAMES[code]
        if major:
            return [f'Debian_{major}']
        if code in ('sid', 'unstable', 'testing') or rid == 'debian':
            return ['Debian_testing']
        return []
    if rid == 'fedora' or 'fedora' in like:
        if rid == 'fedora' and version.isdigit():
            return [f'Fedora_{version}']
        return []
    if rid in ('opensuse-tumbleweed', 'opensuse-slowroll'):
        return ['openSUSE_Tumbleweed']
    if rid == 'opensuse-leap' and version:
        return [f'openSUSE_Leap_{version}']
    if rid == 'arch' or 'arch' in like:
        return ['Arch_Extra']
    return []


def parse_deb_packages(text, name, arch):
    """Debian 'Packages' index -> (Filename, SHA256, Version) of `name` for `arch` (or 'all'); None when absent."""
    best = None
    for stanza in re.split(r'\n\s*\n', text or ''):
        fields = {}
        for line in stanza.splitlines():
            key, sep, value = line.partition(':')
            if sep and not line.startswith(' '):
                fields[key.strip()] = value.strip()
        if fields.get('Package') == name and fields.get('Architecture') in (arch, 'all') and fields.get('Filename'):
            best = (fields['Filename'], fields.get('SHA256', ''), fields.get('Version', ''))
    return best


def resolve_megacmd(env, run=host.run, fetch=None, head=None, finder=host.which, exists=host.exists, machine=None):
    """Where MEGAcmd can come from: ('distro', package, '', '') / ('mega', file name, url, sha256, key url) / ('unavailable', reason, '', '').
    Asks the package manager first (no root), then MEGA's repository for exactly this release."""
    fetch = fetch or fetch_bytes
    head = head or url_exists
    manager = package_manager_for(env.distro, finder, exists)
    spec = MANAGERS.get(manager)
    if spec is None:
        return ('unavailable', 'no package manager', '', '')
    if distro_has(manager, 'megacmd', run):
        return ('distro', spec['names'].get('megacmd', 'megacmd'), '', '')
    arch = machine_arch(machine)
    if not arch or not spec.get('local'):
        return ('unavailable', 'no MEGA build', '', '')
    _rclone_arch, deb_arch, rpm_arch = arch
    for folder in mega_release_dirs(env.release):
        base = f'{MEGA_BASE}/{folder}'
        if spec['pkg'] == 'deb':
            try:
                index = fetch(f'{base}/Packages').decode('utf-8', 'replace')
            except Exception:
                index = ''
            found = parse_deb_packages(index, 'megacmd', deb_arch)
            if found:
                filename, sha, _version = found
                url = f'{base}/{filename[2:] if filename.startswith("./") else filename}'
                return ('mega', os.path.basename(filename), url, sha, '')
            guess = f'{base}/{deb_arch}/megacmd-{folder}_{deb_arch}.deb'
            if head(guess):
                return ('mega', os.path.basename(guess), guess, '', '')
        elif spec['pkg'] == 'rpm' and rpm_arch:
            listing = ''
            try:
                listing = fetch(f'{base}/{rpm_arch}/').decode('utf-8', 'replace')
            except Exception:
                pass
            names = sorted(set(re.findall(r'href="(megacmd-[^"/]+\.' + re.escape(rpm_arch) + r'\.rpm)"', listing)))
            candidates = [f'{base}/{rpm_arch}/{n}' for n in names[-1:]] + [f'{base}/{rpm_arch}/megacmd-{folder}.{rpm_arch}.rpm']
            for url in candidates:
                if head(url):
                    return ('mega', os.path.basename(url), url, '', f'{base}/repodata/repomd.xml.key')
        elif spec['pkg'] == 'pacman' and rpm_arch == 'x86_64':
            listing = ''
            try:
                listing = fetch(f'{base}/x86_64/').decode('utf-8', 'replace')
            except Exception:
                pass
            names = sorted(set(re.findall(r'href="(megacmd-[^"/]+\.pkg\.tar\.(?:zst|xz))"', listing)))
            for url in [f'{base}/x86_64/{n}' for n in names[-1:]] + [f'{base}/x86_64/megacmd-x86_64.pkg.tar.zst']:
                if head(url):
                    return ('mega', os.path.basename(url), url, '', '')
    return ('unavailable', 'no MEGA build for this release', '', '')


def distro_has(manager, tool, run=host.run):
    """Do the distribution's repositories offer `tool`? (asked without root; False when the manager cannot tell)."""
    spec = MANAGERS.get(manager)
    if not spec or not spec.get('query') or tool not in spec['names']:
        return False
    try:
        done = run(spec['query'] + [spec['names'][tool]], capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return False
    out = (done.stdout or '').strip()
    if manager == 'apt':
        match = re.search(r'Candidate:\s*(\S+)', out)
        return bool(match) and match.group(1) != '(none)'
    if manager in ('dnf', 'apk'):
        return done.returncode == 0 and bool(out)
    return done.returncode == 0


# --------------------------------------------------------------------------------------------- network
def _https_opener():
    """An opener that follows redirects only to https addresses: urllib would also follow https -> http, which would hand a download
    that is about to be installed to anyone on the network."""
    import urllib.error
    import urllib.request

    class HttpsOnly(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            if not newurl.lower().startswith('https://'):
                raise urllib.error.URLError('refusing a redirect to a non-https address')
            return super().redirect_request(req, fp, code, msg, headers, newurl)
    return urllib.request.build_opener(HttpsOnly)


def fetch_bytes(url, timeout=30, limit=8 * 1024 * 1024):
    import urllib.request
    if not url.startswith('https://'):
        raise ValueError('only https downloads')
    request = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
    with _https_opener().open(request, timeout=timeout) as response:
        return response.read(limit)


def url_exists(url, timeout=20):
    import urllib.error
    import urllib.request
    if not url.startswith('https://'):
        return False
    try:
        request = urllib.request.Request(url, method='HEAD', headers={'User-Agent': USER_AGENT})
        with _https_opener().open(request, timeout=timeout) as response:
            return 200 <= response.status < 300
    except (urllib.error.URLError, OSError, ValueError):
        return False


def download(url, path, progress=None, cancel=None, timeout=60):
    """Stream `url` (https only) into `path`; progress(done bytes, total or 0). -> sha256 hex. Raises on errors / cancel."""
    import urllib.request
    if not url.startswith('https://'):
        raise ValueError('only https downloads')
    digest = hashlib.sha256()
    request = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
    with _https_opener().open(request, timeout=timeout) as response, open(path, 'wb') as out:
        total = int(response.headers.get('Content-Length') or 0)
        done = 0
        while True:
            if cancel is not None and cancel.is_set():
                raise InstallError('cancelled', 'Cancelled.')
            chunk = response.read(256 * 1024)
            if not chunk:
                break
            out.write(chunk)
            digest.update(chunk)
            done += len(chunk)
            if progress:
                progress(done, total)
    return digest.hexdigest()


class InstallError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code, self.message = code, message


# --------------------------------------------------------------------------------------------- official rclone
def parse_rclone_version(text):
    """'rclone v1.68.2' -> '1.68.2'."""
    match = re.search(r'v(\d+\.\d+\.\d+)', text or '')
    return match.group(1) if match else ''


def parse_sha256sums(text, name):
    """SHA256SUMS (possibly PGP clear-signed) -> hex digest of `name` ('' when absent)."""
    for line in (text or '').splitlines():
        parts = line.strip().split()
        if len(parts) == 2 and parts[1].lstrip('*') == name and re.fullmatch(r'[0-9a-f]{64}', parts[0]):
            return parts[0]
    return ''


def latest_rclone_version(fetch=None):
    """-> (1, 76, 1) from rclone.org/version.txt, or None when it cannot be reached."""
    fetch = fetch or fetch_bytes
    try:
        text = parse_rclone_version(fetch(f'{RCLONE_BASE}/version.txt').decode('utf-8', 'replace'))
    except Exception:
        return None
    return tuple(int(n) for n in text.split('.')) if text else None


def install_official_rclone(dest=None, machine=None, fetch=None, downloader=None, run=host.run, progress=None, cancel=None, say=None):
    """Download the current official rclone for this CPU, verify the zip against rclone's SHA256SUMS, unpack the binary into `dest`
    (detect.HIVE_BIN) atomically and check that it runs. -> version string. Raises InstallError."""
    dest = dest or detect.HIVE_BIN
    fetch = fetch or fetch_bytes
    downloader = downloader or download
    say = say or (lambda text: None)
    arch = machine_arch(machine)
    if not arch:
        raise InstallError('arch', 'There is no official rclone for this processor.')
    say('Asking rclone.org for the current version…')
    try:
        version = parse_rclone_version(fetch(f'{RCLONE_BASE}/version.txt').decode('utf-8', 'replace'))
    except Exception as exc:
        raise InstallError('offline', 'rclone.org could not be reached: %s' % exc)
    if not version:
        raise InstallError('version', 'rclone.org did not say which version is current.')
    name = f'rclone-v{version}-linux-{arch[0]}.zip'
    try:
        sums = fetch(f'{RCLONE_BASE}/v{version}/SHA256SUMS').decode('utf-8', 'replace')
    except Exception as exc:
        raise InstallError('offline', 'The rclone checksum list could not be downloaded: %s' % exc)
    expected = parse_sha256sums(sums, name)
    if not expected:
        raise InstallError('checksum', 'rclone.org lists no checksum for %s.' % name)
    os.makedirs(dest, mode=0o755, exist_ok=True)
    work = tempfile.mkdtemp(prefix='.hive-rclone-', dir=dest)
    try:
        archive = os.path.join(work, name)
        say('Downloading rclone %s…' % version)
        got = downloader(f'{RCLONE_BASE}/v{version}/{name}', archive, progress, cancel)
        if got != expected:
            raise InstallError('checksum', 'The download does not match rclone’s published checksum; nothing was installed.')
        say('Unpacking…')
        member = f'rclone-v{version}-linux-{arch[0]}/rclone'
        with zipfile.ZipFile(archive) as bundle:
            try:
                data = bundle.read(member)
            except KeyError:
                raise InstallError('archive', 'The rclone archive has an unexpected layout.')
        staged = os.path.join(work, 'rclone')
        with open(staged, 'wb') as handle:
            handle.write(data)
        os.chmod(staged, 0o755)
        try:
            check = run([staged, 'version'], capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.SubprocessError) as exc:
            raise InstallError('broken', 'The new rclone does not start: %s' % exc)
        if check.returncode != 0 or version not in (check.stdout or ''):
            raise InstallError('broken', 'The new rclone does not start on this system.')
        os.replace(staged, os.path.join(dest, 'rclone'))
        return version
    finally:
        shutil.rmtree(work, ignore_errors=True)


# --------------------------------------------------------------------------------------------- root script
def root_script(manager, packages=(), local_files=(), key_urls=(), remove=(), clean_new_mega=True, load_fuse=True):
    """One POSIX sh script, run once as root (one password prompt): refresh lists (apt), install `packages` and the downloaded
    `local_files`, then delete MEGA software-source files the install added, plus any in `remove` (chosen by the user). Every value
    is shell-quoted. Progress lines start with MARK."""
    spec = MANAGERS[manager]
    q = shlex.quote
    lines = ['set -u', 'export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin', 'export LC_ALL=C']
    if manager == 'apt':
        lines.append('export DEBIAN_FRONTEND=noninteractive')
    repos = spec.get('repos') or ''
    if repos:
        lines.append(f'REPOS={q(repos)}')
        lines.append('BEFORE=$(ls -1 "$REPOS" 2>/dev/null || true)')
    for path in remove:
        lines.append(f'rm -f -- {q(path)} && echo {q(MARK + "removed ")}{q(path)}')
    if spec.get('refresh') and (packages or local_files):
        lines.append(f'echo {q(MARK + "step refresh")}')
        lines.append(' '.join(q(a) for a in spec['refresh']) + f' || echo {q(MARK + "warning refresh")}')
    for url in key_urls:
        lines.append(f'rpm --import {q(url)} || echo {q(MARK + "warning key")}')
    status = []
    if packages:
        lines.append(f'echo {q(MARK + "step packages " + " ".join(packages))}')
        lines.append(' '.join(q(a) for a in spec['install'] + list(packages)) + ' || FAILED=1')
        status.append('packages')
    if local_files:
        lines.append(f'echo {q(MARK + "step local")}')
        argv = list(spec['local'])
        if manager == 'zypper':
            argv = argv[:2] + ['--no-gpg-checks'] + argv[2:]
        lines.append(' '.join(q(a) for a in argv + list(local_files)) + ' || FAILED=1')
        status.append('local')
    if status:
        lines.insert(3, 'FAILED=0')
    if repos and clean_new_mega and local_files:
        lines += ['for f in $(ls -1 "$REPOS" 2>/dev/null); do',
                  '  if ! printf "%s\\n" "$BEFORE" | grep -qxF -- "$f" && grep -qsE "mega\\.(nz|io)" "$REPOS/$f"; then',
                  f'    rm -f -- "$REPOS/$f" && echo {q(MARK + "removed ")}"$REPOS/$f"',
                  '  fi',
                  'done']
    if load_fuse and packages and any('fuse' in p for p in packages):
        lines.append('[ -e /dev/fuse ] || modprobe fuse 2>/dev/null || true')
    if status:
        lines.append(f'if [ "$FAILED" = 1 ]; then echo {q(MARK + "failed")}; exit 10; fi')
    lines.append(f'echo {q(MARK + "done")}')
    return '\n'.join(lines) + '\n'


# --------------------------------------------------------------------------------------------- run everything
class Installer:
    """Runs a plan in a worker thread. on_line(text) receives human-readable progress (main-thread marshalling is the caller's job);
    on_done(ok, message, details) at the end. Root steps are batched into ONE elevated call."""

    def __init__(self, env, steps, run=host.run, popen=host.popen, finder=host.which, exists=host.exists, machine=None,
                 downloader=None, fetch=None, dest=None):
        self.env, self.steps = env, [s for s in steps if s.chosen and s.method in ('official', 'package', 'local', 'clean')]
        self._run, self._popen, self._finder, self._exists, self._machine = run, popen, finder, exists, machine
        self._downloader, self._fetch, self._dest = downloader, fetch, dest
        self.cancel = threading.Event()
        self.log = []
        self.proc = None

    def start(self, on_line, on_done):
        def work():
            try:
                ok, message = self._work(on_line)
            except InstallError as exc:
                ok, message = False, exc.message
            except Exception as exc:                     # never leave the dialog waiting
                ok, message = False, 'Installing failed: %s' % exc
            on_done(ok, message, '\n'.join(self.log[-40:]))
        threading.Thread(target=work, daemon=True).start()

    def _work(self, on_line):
        def say(text):
            self.log.append(text)
            on_line(text)
        notes = []
        for step in self.steps:
            if step.method == 'official':
                last = [-1]

                def progress(done, total):
                    if total:
                        percent = int(done * 100 / total)
                        if percent // 10 != last[0] // 10:
                            last[0] = percent
                            on_line('Downloading rclone… %d %%' % percent)
                version = install_official_rclone(self._dest, self._machine, self._fetch, self._downloader, self._run, progress, self.cancel, say)
                notes.append('rclone %s installed in Hive Manager’s folder.' % version)
        root = [s for s in self.steps if s.root]
        if root:
            ok, text = self._run_root(root, say)
            if not ok:
                return False, text
            notes.append(text)
        return True, ' '.join(n for n in notes if n)

    def _run_root(self, steps, say):
        manager = package_manager_for(self.env.distro, self._finder, self._exists)
        if not manager:
            raise InstallError('manager', 'Your package manager was not recognised.')
        prefix = elevation(self._finder)
        if not prefix:
            cmd = manual_command(manager, [s.tool for s in steps if s.method == 'package'])
            raise InstallError('no_pkexec', 'No password dialog is available (pkexec / run0 are missing). Run in a terminal: ' + cmd)
        work = tempfile.mkdtemp(prefix='hive-tools-', dir=host.shared_dir())      # (in a Flatpak the host must be able to read it)
        try:
            os.chmod(work, 0o755)                        # apt's _apt user must be able to read a local .deb
            local, keys = [], []
            for step in steps:
                if step.method != 'local':
                    continue
                target = os.path.join(work, os.path.basename(step.package) or 'megacmd.pkg')
                say('Downloading %s…' % step.package)
                got = (self._downloader or download)(step.url, target, None, self.cancel)
                if step.sha256 and got != step.sha256:
                    raise InstallError('checksum', 'The MEGAcmd download does not match MEGA’s published checksum; nothing was installed.')
                os.chmod(target, 0o644)
                local.append(target)
                if step.key_url:
                    keys.append(step.key_url)
            packages = [s.package for s in steps if s.method == 'package']
            remove = [p for s in steps if s.method == 'clean' for p in s.package.split()]
            script = root_script(manager, packages, local, keys, remove)
            say('Waiting for your password…')
            argv = prefix + ['/bin/sh', '-c', script]
            try:
                self.proc = self._popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
            except OSError as exc:
                raise InstallError('start', 'The password dialog could not be started: %s' % exc)
            removed = []
            for line in self.proc.stdout:
                line = line.rstrip()
                if not line:
                    continue
                self.log.append(line)
                if line.startswith(MARK):
                    what = line[len(MARK):]
                    if what == 'step refresh':
                        say('Refreshing the package lists…')
                    elif what.startswith('step packages'):
                        say('Installing %s…' % what[len('step packages '):])
                    elif what == 'step local':
                        say('Installing MEGAcmd…')
                    elif what.startswith('removed '):
                        removed.append(what[len('removed '):])
                    elif what == 'warning refresh':
                        say('Refreshing the package lists failed (a broken software source?); trying anyway.')
                else:
                    tail = line[-140:]
                    if tail.strip():
                        self._last_output = tail
            code = self.proc.wait()
            if code in (126, 127) and not any(l.startswith(MARK) for l in self.log):
                return False, 'Not installed: the password was not entered or the permission was refused.'
            if code != 0:
                return False, 'The package manager reported an error (exit %d). See the details below.' % code
            text = 'System packages installed.'
            if removed:
                text += ' ' + 'Removed MEGA software source: %s.' % ', '.join(removed)
            if MANAGERS[manager].get('reboot'):
                text += ' rpm-ostree applies packages after a restart of the computer.'
            return True, text
        finally:
            shutil.rmtree(work, ignore_errors=True)
