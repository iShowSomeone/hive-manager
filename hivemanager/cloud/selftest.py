# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Dummy end-to-end scenarios for EVERY curated provider against the fake rclone / MEGAcmd (fakes.py): add -> sign in -> connect ->
# disconnect -> remove, plus the failure paths (wrong password, two-factor code missing) and the "no secret on a command line" rule.
# Used by `hive-manager.py --selftest` (one step per scenario) and by the unit tests. GTK-free; each scenario takes about a second.
# What it proves: Hive's own logic and the exact commands it would run. What it cannot prove: that a real service accepts them.

import json
import os
import threading

from . import providers, rclonecfg
from .fakes import FakeCloud

SAMPLE = {
    'webdav': {'url': 'https://cloud.example.org/remote.php/dav/files/me', 'vendor': 'nextcloud', 'user': 'me', 'pass': 'S3cret-pass-1'},
    's3': {'provider': 'Wasabi', 'access_key_id': 'AKIAFAKEKEY', 'secret_access_key': 'fake-secret-key-2', 'endpoint': 's3.wasabisys.com',
           'region': '', 'root': 'my-bucket'},
    'b2': {'account': '0012345678', 'key': 'K001fakeapplicationkey3', 'root': 'my-bucket'},
}
SECRETS = ('S3cret-pass-1', 'fake-secret-key-2', 'K001fakeapplicationkey3', 'correct-horse', 'csecret-fake-4', 'Sup3rSecret-5')

# (scenario id, title, provider, engine)
SCENARIOS = [
    ('gdrive', 'Google Drive', 'gdrive', 'rclone'),
    ('onedrive', 'OneDrive', 'onedrive', 'rclone'),
    ('dropbox', 'Dropbox', 'dropbox', 'rclone'),
    ('box', 'Box', 'box', 'rclone'),
    ('mega', 'MEGA (rclone)', 'mega', 'rclone'),
    ('mega-cmd', 'MEGA (MEGAcmd, two-factor)', 'mega', 'megacmd'),
    ('webdav', 'Nextcloud / WebDAV', 'webdav', 'rclone'),
    ('s3', 'S3-compatible', 's3', 'rclone'),
    ('b2', 'Backblaze B2', 'b2', 'rclone'),
]


class Step:
    def __init__(self):
        self.done = threading.Event()
        self.result = None


def _wait(call, seconds=40):
    """Run an asynchronous manager call that takes on_done=...; -> its Result (or None on timeout)."""
    box = Step()

    def finished(result):
        box.result = result
        box.done.set()
    call(finished)
    box.done.wait(seconds)
    return box.result


def _wait_idle(mgr, account_id, seconds=40):
    import time
    end = time.time() + seconds
    while account_id in mgr._busy and time.time() < end:
        time.sleep(0.03)


def run_scenario(scenario_id):
    """-> (ok, text). text lists the steps that passed, or the first problem."""
    row = next(s for s in SCENARIOS if s[0] == scenario_id)
    _id, title, provider, engine = row
    spec = providers.PROVIDERS[provider]
    fake = FakeCloud()
    passed = []
    try:
        mgr = fake.manager()
        mount = os.path.join(fake.home, 'Cloud', title.replace('/', '-'))
        values = dict(SAMPLE.get(provider, {}))
        account, error = mgr.add(provider, title, engine=engine, mount=mount, root=values.pop('root', ''))
        assert account is not None, f'add: {error}'
        passed.append('add')
        # ---------------- sign in
        if spec['auth'] == 'oauth':
            outcome = Step()
            urls = []
            handle = mgr.sign_in_oauth(account, 'cid-fake' if provider == 'gdrive' else '', 'csecret-fake-4' if provider == 'gdrive' else '',
                                       on_url=urls.append, on_done=lambda r: (setattr(outcome, 'result', r), outcome.done.set()))
            assert outcome.done.wait(40), 'sign-in timed out'
            assert outcome.result.ok, f'sign-in: {outcome.result.message}'
            assert urls and urls[0].startswith('http://127.0.0.1:53682/auth'), 'no browser link was reported'
            section = rclonecfg.read(mgr.config_file())[account['remote']]
            assert json.loads(section['token'])['refresh_token'] == 'RRR', 'token not stored'
            assert section['type'] == spec['rclone_type'], section
            if provider == 'onedrive':
                assert section.get('drive_id') and section.get('drive_type'), 'OneDrive drive_id/drive_type missing'
            if provider == 'gdrive':
                assert section['client_id'] == 'cid-fake' and section['client_secret'] == 'csecret-fake-4', 'own client not stored'
            passed.append('browser sign-in')
        elif spec['auth'] == 'fields':
            fake.set(FAKE_CLOUD_MODE='bad_login')
            bad = _wait(lambda cb: mgr.sign_in_fields(account, values, on_done=cb))
            assert bad is not None and not bad.ok, 'wrong credentials were accepted'
            assert account['remote'] not in rclonecfg.read(mgr.config_file()), 'a failed sign-in left its secrets in the config'
            passed.append('wrong credentials refused and removed')
            fake.set(FAKE_CLOUD_MODE='ok')
            _wait_idle(mgr, account['id'])
            good = _wait(lambda cb: mgr.sign_in_fields(account, values, on_done=cb))
            assert good is not None and good.ok, f'sign-in: {good and good.message}'
            section = rclonecfg.read(mgr.config_file())[account['remote']]
            assert section['type'] == spec['rclone_type'], section
            for key, _label, kind, _required, _extra in spec['fields']:
                if kind == 'obscured':
                    assert section[key].startswith('OBSCURED_'), f'{key} not obscured'
            passed.append('form sign-in')
        elif engine == 'rclone':
            fake.set(FAKE_CLOUD_MODE='bad_login')
            bad = _wait(lambda cb: mgr.sign_in_mega(account, 'me@example.org', 'wrong', on_done=cb))
            assert bad is not None and not bad.ok and bad.code == 'bad_credentials', f'bad password: {bad}'
            fake.set(FAKE_CLOUD_MODE='ok')
            _wait_idle(mgr, account['id'])
            good = _wait(lambda cb: mgr.sign_in_mega(account, 'me@example.org', 'Sup3rSecret-5', on_done=cb))
            assert good is not None and good.ok, f'sign-in: {good and good.message}'
            assert rclonecfg.read(mgr.config_file())[account['remote']]['pass'].startswith('OBSCURED_'), 'password not obscured'
            passed.append('e-mail and password sign-in')
        else:
            fake.set(FAKE_MEGACMD_2FA='1')
            first = _wait(lambda cb: mgr.sign_in_megacmd(account, 'me@example.org', 'correct-horse', '', on_done=cb))
            assert first is not None and first.code == 'needs_code', f'missing two-factor code: {first}'
            _wait_idle(mgr, account['id'])
            wrong = _wait(lambda cb: mgr.sign_in_megacmd(account, 'me@example.org', 'correct-horse', '000000', on_done=cb))
            assert wrong is not None and not wrong.ok, 'a wrong code was accepted'
            _wait_idle(mgr, account['id'])
            right = _wait(lambda cb: mgr.sign_in_megacmd(account, 'me@example.org', 'correct-horse', '123456', on_done=cb))
            assert right is not None and right.ok, f'two-factor sign-in: {right and right.message}'
            passed.append('MEGAcmd two-factor sign-in (code asked for, wrong code refused, right code accepted)')
            _wait_idle(mgr, account['id'])
            other = _wait(lambda cb: mgr.sign_in_megacmd(account, 'someone-else@example.org', 'correct-horse', '123456', on_done=cb))
            assert other is not None and other.code == 'other_account', 'a different signed-in MEGA account was replaced silently'
            passed.append('other signed-in account is never replaced')
        _wait_idle(mgr, account['id'])
        # ---------------- connect / disconnect
        connected = _wait(lambda cb: mgr.connect(account['id'], cb))
        assert connected is not None and connected.ok, f'connect: {connected and connected.message}'
        assert mgr.status(account['id'])[0] == 'mounted', mgr.status(account['id'])
        assert fake.mounted(account['mount']), 'the fake mount did not appear'
        assert (os.stat(account['mount']).st_mode & 0o777) == 0o700, 'mount folder is not private'
        passed.append('connect')
        _wait_idle(mgr, account['id'])
        gone = _wait(lambda cb: mgr.disconnect(account['id'], cb))
        assert gone is not None and gone.ok, f'disconnect: {gone and gone.message}'
        assert not fake.mounted(account['mount']) and mgr.status(account['id'])[0] == 'idle', 'still mounted after disconnect'
        passed.append('disconnect')
        # ---------------- secrets
        text = fake.log_text()
        for secret in SECRETS:
            assert secret not in text, 'a secret appeared on a command line'
        with open(os.path.join(fake.root, 'cloud.json')) as handle:
            stored = handle.read()
        for secret in SECRETS:
            assert secret not in stored, 'a secret was saved in cloud.json'
        passed.append('no secret on any command line or in cloud.json')
        # ---------------- remove
        _wait_idle(mgr, account['id'])
        removed = _wait(lambda cb: mgr.remove(account['id'], cb))
        assert removed is not None and removed.ok, f'remove: {removed and removed.message}'
        assert not mgr.accounts and not os.path.exists(account['mount']), 'account or folder left behind'
        assert account['remote'] not in rclonecfg.read(mgr.config_file()), 'config section left behind'
        passed.append('remove')
        return True, ', '.join(passed)
    except AssertionError as exc:
        return False, f'{exc} (passed before: {", ".join(passed) or "nothing"})'
    except Exception as exc:                          # a crash is a failure too, with its type
        return False, f'{type(exc).__name__}: {exc} (passed before: {", ".join(passed) or "nothing"})'
    finally:
        fake.cleanup()


def run_filecache_scenario():
    """Hive's own file cache against a plain folder standing in for a mounted cloud account: fetch, hit, change detection, least-recently-used
    eviction, too-big refusal, cancel, privacy of the stored copies, clear. -> (ok, text)."""
    import shutil
    import tempfile
    from . import filecache
    root = tempfile.mkdtemp(prefix='hive-filecache-')
    passed = []
    try:
        remote = os.path.join(root, 'remote')
        os.makedirs(remote)

        def make(name, size, mtime=1700000000):
            path = os.path.join(remote, name)
            with open(path, 'wb') as handle:
                handle.write((name.encode() * (size // len(name) + 1))[:size])
            os.utime(path, (mtime, mtime))
            return path
        clock = [1000.0]
        cache = filecache.FileCache(os.path.join(root, 'cache'), limit_bytes=300 * 1024, clock=lambda: clock[0])
        a, b, c = make('a.jpg', 100 * 1024), make('b.jpg', 100 * 1024), make('c.jpg', 100 * 1024)
        seen = []
        first = cache.fetch('acc', 'a.jpg', a, progress=seen.append)
        assert os.path.basename(first) == 'a.jpg' and open(first, 'rb').read() == open(a, 'rb').read(), 'copy differs'
        assert seen and seen[-1] == 100 * 1024, 'no progress reported'
        assert (os.stat(first).st_mode & 0o777) == 0o400, 'copy is not read-only'
        assert (os.stat(os.path.dirname(first)).st_mode & 0o777) == 0o700, 'copy folder is not private'
        passed.append('fetch with progress, read-only private copy')
        assert cache.lookup('acc', 'a.jpg', 100 * 1024, 1700000000) == first, 'no hit'
        assert cache.fetch('acc', 'a.jpg', a) == first, 'second fetch downloaded again'
        assert cache.lookup('acc', 'a.jpg', 100 * 1024, 1700000999) is None, 'a changed file still hit'
        passed.append('hit, and a changed remote file is not served from the cache')
        clock[0] += 500
        cache.fetch('acc', 'b.jpg', b)
        clock[0] += 500
        cache.fetch('acc', 'c.jpg', c)
        clock[0] += 500
        cache.lookup('acc', 'a.jpg', 100 * 1024, 1700000000)          # a is now the most recently used, b the oldest
        d = make('d.jpg', 100 * 1024)
        clock[0] += 500
        cache.fetch('acc', 'd.jpg', d)
        assert cache.lookup('acc', 'b.jpg', 100 * 1024, 1700000000, touch=False) is None, 'the least recently used copy was kept'
        assert cache.lookup('acc', 'a.jpg', 100 * 1024, 1700000000, touch=False), 'a recently used copy was evicted'
        assert cache.usage()[0] <= 300 * 1024, 'over the limit'
        passed.append('least recently used copy evicted at the limit')
        try:
            cache.fetch('acc', 'big.bin', make('big.bin', 400 * 1024))
            raise AssertionError('a file bigger than the limit was cached')
        except filecache.CacheError as exc:
            assert exc.code == 'too_big', exc.code
        passed.append('file bigger than the limit refused')
        e = make('e.jpg', 200 * 1024)
        try:
            cache.fetch('acc', 'e.jpg', e, cancelled=lambda: True)
            raise AssertionError('cancel ignored')
        except filecache.CacheError as exc:
            assert exc.code == 'cancelled', exc.code
        leftovers = [n for folder in os.listdir(cache._files()) for n in os.listdir(os.path.join(cache._files(), folder)) if n.startswith('.part-')]
        assert not leftovers, 'a cancelled download left a partial file'
        passed.append('cancel leaves nothing behind')
        cache.set_limit(0)
        assert cache.usage() == (0, 0), 'switching the cache off did not empty it'
        try:
            cache.fetch('acc', 'a.jpg', a)
            raise AssertionError('fetch worked while off')
        except filecache.CacheError as exc:
            assert exc.code == 'off', exc.code
        passed.append('off empties and disables')
        cache.close()
        return True, ', '.join(passed)
    except AssertionError as exc:
        return False, f'{exc} (passed before: {", ".join(passed) or "nothing"})'
    except Exception as exc:
        return False, f'{type(exc).__name__}: {exc} (passed before: {", ".join(passed) or "nothing"})'
    finally:
        for dirpath, dirnames, filenames in os.walk(root):
            for name in filenames + dirnames:
                try:
                    os.chmod(os.path.join(dirpath, name), 0o700)
                except OSError:
                    pass
        shutil.rmtree(root, ignore_errors=True)
