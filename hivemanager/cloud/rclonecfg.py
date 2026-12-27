# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Hive's PRIVATE rclone configuration (~/.config/hive-manager/rclone.conf, mode 0600, always passed with --config): the user's own
# rclone remotes are never read or changed. Also: password obscuring through stdin and redaction of anything secret in log text.

import subprocess
import os
import re


from .. import config as hive_config

SECRET_KEYS = ('token', 'pass', 'password', 'client_secret', 'access_token', 'refresh_token', 'service_account_credentials', 'authorization')
_SECTION = re.compile(r'^\[([^\]]+)\]\s*$')


def config_file():
    return os.path.join(hive_config.config_dir(), 'rclone.conf')


def parse(text):
    """-> {section: {key: value}} (an rclone.conf is INI without interpolation; values are taken literally)."""
    sections, current = {}, None
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped[0] in '#;':
            continue
        match = _SECTION.match(stripped)
        if match:
            current = sections.setdefault(match.group(1), {})
        elif current is not None and '=' in stripped:
            key, _eq, value = stripped.partition('=')
            current[key.strip()] = value.strip()
    return sections


def dump(sections):
    out = []
    for name, values in sections.items():
        out.append(f'[{name}]')
        out.extend(f'{key} = {value}' for key, value in values.items())
        out.append('')
    return '\n'.join(out)


def _clean(value):
    value = str(value)
    if '\n' in value or '\r' in value or '\x00' in value:
        raise ValueError('a configuration value must be a single line')
    return value


def read(path=None):
    try:
        with open(path or config_file(), encoding='utf-8') as handle:
            return parse(handle.read())
    except OSError:
        return {}


def write(sections, path=None):
    """Atomic, 0600, folder 0700. A secret never touches the disk with wider permissions (the temp file is created 0600)."""
    target = path or config_file()
    os.makedirs(os.path.dirname(target), mode=0o700, exist_ok=True)
    tmp = f'{target}.{os.getpid()}.tmp'
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as handle:
        handle.write(dump(sections))
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, target)
    return target


def set_section(name, values, path=None):
    """Create / replace ONE section (other sections are kept)."""
    sections = read(path)
    sections[_clean(name)] = {_clean(k): _clean(v) for k, v in values.items() if v not in (None, '')}
    return write(sections, path)


def remove_section(name, path=None):
    sections = read(path)
    if sections.pop(name, None) is None:
        return False
    write(sections, path)
    return True


def has_token(name, path=None):
    section = read(path).get(name, {})
    return bool(section.get('token') or section.get('pass'))


def drive_section(client_id='', client_secret='', read_only=False):
    """The [remote] section for Google Drive BEFORE sign-in; the token from `rclone authorize` is added by the manager."""
    values = {'type': 'drive', 'scope': 'drive.readonly' if read_only else 'drive'}
    if client_id:
        values['client_id'] = client_id
    if client_secret:
        values['client_secret'] = client_secret
    return values


def oauth_section(rclone_type, client_id='', client_secret='', read_only=False):
    """The [remote] section of an OAuth provider BEFORE the token exists (the manager adds token and, for OneDrive, drive_id/drive_type)."""
    values = {'type': rclone_type}
    if rclone_type == 'drive':
        values['scope'] = 'drive.readonly' if read_only else 'drive'
    if client_id:
        values['client_id'] = client_id
    if client_secret:
        values['client_secret'] = client_secret
    return values


def fields_section(spec, values, obscured):
    """Section for a 'fields' provider: `values` {key: text}, `obscured` {key: obscured text} for the fields flagged 'obscured'.
    The bucket/root field is not part of the section (it is the account's root)."""
    section = {'type': spec['rclone_type']}
    for key, _label, kind, _required, _default in spec['fields']:
        if key == 'root':
            continue
        value = obscured.get(key) if kind == 'obscured' else values.get(key, '')
        if value not in (None, ''):
            section[key] = value
    if spec['rclone_type'] == 's3':
        section['env_auth'] = 'false'
    return section


def mega_section(email, obscured_password):
    """use_https: MEGA's default is plain-text HTTP for the (already encrypted) data; some ISPs throttle it badly and metadata is visible
    on the wire. HTTPS costs a little CPU and is the safer default."""
    return {'type': 'mega', 'user': email, 'pass': obscured_password, 'use_https': 'true'}


_TOKEN = re.compile(r'--->\s*(\{.*?\})\s*<---End paste', re.DOTALL)


def extract_token(text):
    """The OAuth token JSON that `rclone authorize` prints between "--->" and "<---End paste" -> a compact one-line JSON string,
    or '' when absent / not valid / without an access or refresh token."""
    import json
    match = _TOKEN.search(str(text or ''))
    if not match:
        return ''
    try:
        data = json.loads(match.group(1))
    except ValueError:
        return ''
    if not isinstance(data, dict) or not (data.get('access_token') or data.get('refresh_token')):
        return ''
    return json.dumps(data, separators=(',', ':'))


def obscure(rclone, password, run=subprocess.run):
    """rclone obscure (reversible, NOT encryption) with the password on stdin. -> the obscured text; raises RuntimeError on failure."""
    done = run([rclone, 'obscure', '-'], input=password, capture_output=True, text=True, timeout=15)
    if done.returncode != 0 or not (done.stdout or '').strip():
        raise RuntimeError('rclone obscure failed')
    return done.stdout.strip()


def redact(text, extra=()):
    """Remove secrets from text that may be logged or shown: JSON/INI values of secret keys, bearer tokens, and any literal in `extra`."""
    out = re.sub(r'(?i)(bearer\s+)[A-Za-z0-9._~+/-]+=*', r'\1***', str(text))
    for key in SECRET_KEYS:
        out = re.sub(rf'(?i)("?{key}"?\s*[:=]\s*)("[^"]*"|\S+)', r'\1"***"', out)
    for literal in extra:
        if literal and len(str(literal)) >= 4:
            out = out.replace(str(literal), '***')
    return out
