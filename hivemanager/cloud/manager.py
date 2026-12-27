# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The cloud manager: owns the account list, one controller per account, and runs the blocking work in worker threads.
# GTK-free: the UI passes `notify` (a function that is called from any thread; the UI wraps it in GLib.idle_add).

import json
import os
import re
import shutil
import subprocess
import threading
import time

from . import accounts as acc
from . import controller, detect, errors, mountinfo, providers, rclonecfg

AUTH_URL = re.compile(r'https?://127\.0\.0\.1:\d+/auth\?[^\s"\'<>]+')


def extract_auth_url(text):
    """The browser link rclone prints during Google sign-in ('If your browser doesn't open automatically go to ...'), or ''."""
    match = AUTH_URL.search(text or '')
    return match.group(0) if match else ''


def state_dir():
    base = os.environ.get('XDG_STATE_HOME') or os.path.join(os.path.expanduser('~'), '.local', 'state')
    return os.path.join(base, 'hive-manager', 'cloud')


def cache_root():
    base = os.environ.get('XDG_CACHE_HOME') or os.path.join(os.path.expanduser('~'), '.cache')
    return os.path.join(base, 'hive-manager', 'cloud')


def onedrive_drive(token_json, urlopen=None):
    """(drive_id, drive_type) of the signed-in OneDrive account through Microsoft Graph (rclone needs both in its config)."""
    import urllib.request
    access = json.loads(token_json)['access_token']
    request = urllib.request.Request('https://graph.microsoft.com/v1.0/me/drive', headers={'Authorization': 'Bearer ' + access})
    with (urlopen or urllib.request.urlopen)(request, timeout=20) as reply:
        data = json.loads(reply.read().decode('utf-8'))
    return str(data['id']), str(data.get('driveType') or 'personal')


class SignIn:
    """A running sign-in (Google: rclone's browser flow). cancel() stops it and frees the port."""

    def __init__(self, proc):
        self.proc, self.url, self.done = proc, '', False

    def cancel(self):
        if self.proc is not None and self.proc.poll() is None:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=3)
            except (OSError, subprocess.SubprocessError):
                try:
                    self.proc.kill()
                except OSError:
                    pass


class CloudManager:
    def __init__(self, notify=None, profile_getter=None, env_getter=None, accounts_path=None, config_path=None, popen=subprocess.Popen,
                 run=subprocess.run, mounted=None, home=None, state_root=None, cache_base=None):
        self.home, self._state_root, self._cache_base = home, state_root, cache_base
        self.notify = notify or (lambda account_id: None)
        self._profile = profile_getter or (lambda: 'balanced')
        self._env_getter = env_getter or detect.environment
        self._accounts_path, self._config_path = accounts_path, config_path
        self._popen, self._run = popen, run
        self._mounted = mounted
        self._lock = threading.RLock()
        self.accounts = []
        self._controllers = {}
        self._busy = set()
        self._labels = {}
        self._signins = {}
        self._onedrive = onedrive_drive
        self._space_stamp = 0.0
        self.env = None
        self.reload()

    # ------------------------------------------------------------------ data
    def reload(self):
        with self._lock:
            self.accounts = acc.load(self._accounts_path)
            self._controllers = {k: v for k, v in self._controllers.items() if acc.find(self.accounts, k)}
        self._publish()

    def _publish(self):
        from . import policy
        mountinfo.paths.register(a['mount'] for a in self.accounts)
        policy.set_overrides({mountinfo.canonical(a['mount']): a['thumbnails'] for a in self.accounts})

    def _save(self):
        acc.save(self.accounts, self._accounts_path)
        self._publish()

    def check_environment(self):
        """'Check again': look for rclone / FUSE / MEGAcmd now."""
        self.env = self._env_getter()
        return self.env

    def tools_changed(self):
        """After "Install missing tools": look again and forget controllers that are not connected, so the next connect uses the new
        rclone (Hive's own copy is preferred) or the new MEGAcmd. A running mount keeps its controller until it is disconnected."""
        env = self.check_environment()
        with self._lock:
            for key, ctl in list(self._controllers.items()):
                if getattr(ctl, 'state', 'idle') in ('idle', 'failed'):
                    del self._controllers[key]
        self.notify(None)
        return env

    def config_file(self):
        return self._config_path or rclonecfg.config_file()

    def _controller(self, account):
        with self._lock:
            ctl = self._controllers.get(account['id'])
            if ctl is not None and ctl.account is not account:
                ctl.account = account
            if ctl is None:
                env = self.env or self.check_environment()
                kind = controller.MegaCmdController if account['engine'] == 'megacmd' else controller.MountController
                mounted = self._mounted or (mountinfo.is_mountpoint if account['engine'] == 'megacmd' else None)
                others = [a['mount'] for a in self.accounts if a['id'] != account['id']]
                ctl = kind(account, env.rclone, self.config_file(), env.fusermount, self._state_root or state_dir(),
                           os.path.join(self._cache_base or cache_root(), account['id']),
                           self._profile(), popen=self._popen, run=self._run, mounted=mounted, other_mounts=others,
                           rclone_version=env.rclone_version, home=self.home)
                self._controllers[account['id']] = ctl
            return ctl

    def status(self, account_id):
        """-> (state, message). 'unconfigured' when an rclone account has no token / password yet."""
        account = acc.find(self.accounts, account_id)
        if account is None:
            return 'gone', ''
        with self._lock:
            ctl = self._controllers.get(account_id)
        if account_id in self._busy and (ctl is None or ctl.state in ('idle', 'starting', 'failed', 'mounted')):
            return (ctl.state if ctl and ctl.state in ('starting', 'stopping') else 'starting'), ''
        if ctl is not None:
            return ctl.state, ('' if ctl.problem.ok else ctl.problem.message)
        if account['engine'] == 'rclone' and account['provider'] != 'custom' and not rclonecfg.has_token(account['remote'], self.config_file()):
            return 'unconfigured', ''
        return 'idle', ''

    def account_for_path(self, path):
        """The CONNECTED account whose mount contains `path` (longest match), or None."""
        best = None
        for account in self.accounts:
            root = account['mount']
            if (path == root or str(path).startswith(root.rstrip('/') + '/')) and self.status(account['id'])[0] == 'mounted':
                if best is None or len(root) > len(best['mount']):
                    best = account
        return best

    def refresh_space(self, account):
        """Free/total space of a connected account (rclone about), kept for the status bar. statvfs on the mount blocks the window for
        hundreds of ms (perf.log), so the number comes from here, from a worker thread."""
        env = self.env or self.check_environment()
        if account['engine'] != 'rclone' or not env.rclone:
            return

        def job():
            from . import policy
            try:
                done = self._run(providers.about_argv(env.rclone, self.config_file(), account['remote']), capture_output=True, text=True,
                                 timeout=60, stdin=subprocess.DEVNULL, env=controller.clean_env())
                data = json.loads(done.stdout or '{}') if done.returncode == 0 else {}
            except (OSError, subprocess.SubprocessError, ValueError):
                return
            total = data.get('total')
            free = data.get('free')
            if free is None and total is not None and data.get('used') is not None:
                free = total - data['used']
            if total and free is not None:
                policy.set_space(mountinfo.canonical(account['mount']), int(free), int(total))
                self.notify(account['id'])
        threading.Thread(target=job, daemon=True).start()

    # ------------------------------------------------------------------ threads
    def _work(self, account_id, job, on_done=None, label=''):
        if account_id in self._busy:
            return False
        self._busy.add(account_id)
        self._labels[account_id] = label

        def run():
            try:
                result = job()
            except Exception as exc:                       # never let a worker thread die silently
                result = controller.Result(False, 'internal', 'Unexpected error: %s' % rclonecfg.redact(repr(exc))[:160])
            finally:
                self._busy.discard(account_id)
                self._labels.pop(account_id, None)
            self.notify(account_id)
            if on_done is not None:
                on_done(result)
        threading.Thread(target=run, daemon=True).start()
        self.notify(account_id)
        return True

    def connect(self, account_id, on_done=None):
        account = acc.find(self.accounts, account_id)
        if account is None:
            return False
        env = self.check_environment() if self.env is None else self.env
        problems = env.problems(account['engine'], provider=account.get('provider', ''))
        if problems:
            if on_done:
                on_done(controller.Result(False, problems[0], detect.install_hint(problems[0], env.distro)))
            return False

        def job():
            result = self._controller(account).connect()
            if result.ok:
                self.refresh_space(account)
            return result
        return self._work(account_id, job, on_done, 'connect')

    def disconnect(self, account_id, on_done=None):
        account = acc.find(self.accounts, account_id)
        if account is None:
            return False
        return self._work(account_id, lambda: self._controller(account).disconnect(), on_done, 'disconnect')

    def forget_listings(self, path):
        """The user pressed Reload inside a connected cloud folder. -> True when the engine was told to drop its cached listings."""
        account = self.account_for_path(path)
        if account is None:
            return False
        return self._controller(account).forget_listings()

    # ------------------------------------------------------------------ lifecycle
    def start(self):
        """At Hive start: adopt mounts left from an earlier run (keep-connected) and connect the accounts set to connect on start."""
        for account in list(self.accounts):
            try:
                ctl = self._controller(account)
            except Exception:
                continue
            if ctl.adopt():
                self.notify(account['id'])
            elif account['connect_on_start'] and self.status(account['id'])[0] == 'idle':
                self.connect(account['id'])

    def health_check(self):
        """Called by a timer: marks vanished mounts. -> list of ids whose state changed."""
        changed = []
        now = time.monotonic()
        if now - self._space_stamp > 600:
            self._space_stamp = now
            for account in self.accounts:
                if self.status(account['id'])[0] == 'mounted':
                    self.refresh_space(account)
        with self._lock:
            controllers = list(self._controllers.items())
        for account_id, ctl in controllers:
            before = ctl.state
            if account_id not in self._busy and ctl.check() != before:
                changed.append(account_id)
        return changed

    def shutdown(self):
        """Hive is quitting: unmount everything Hive mounted unless the account keeps its mount (keep_connected). Blocking, bounded."""
        threads = []
        for account in list(self.accounts):
            with self._lock:
                ctl = self._controllers.get(account['id'])
            if ctl is None or ctl.state not in ('mounted', 'starting') or account['keep_connected']:
                continue
            thread = threading.Thread(target=ctl.disconnect, daemon=True)
            thread.start()
            threads.append(thread)
        for thread in threads:
            thread.join(timeout=controller.STOP_TIMEOUT + 8)

    # ------------------------------------------------------------------ accounts
    def add(self, provider, name, engine='rclone', mount='', read_only=False, remote='', root='', **extra):
        """Validate and store a new account (no sign-in yet). -> (account, None) or (None, message)."""
        raw = {'provider': provider, 'engine': engine, 'name': name, 'mount': mount, 'read_only': read_only, 'remote': remote, 'root': root}
        raw.update(extra)
        raw['id'] = acc.new_id({a['id'] for a in self.accounts})
        account = acc.sanitize_account(raw, {a['id'] for a in self.accounts})
        if account is None:
            return None, 'This account could not be created (check the remote name).'
        if len(self.accounts) >= acc.MAX_ACCOUNTS:
            return None, 'Too many cloud accounts.'
        if any(a['name'].casefold() == account['name'].casefold() for a in self.accounts):
            return None, 'Another account already has this name.'
        check = acc.check_mount_dir(account['mount'], home=self.home, other_mounts=[a['mount'] for a in self.accounts])
        if not check:
            return None, check.message
        self.accounts.append(account)
        self._save()
        return account, None

    def update(self, account_id, **changes):
        """Change settings of an account (not while mounted: the new values apply on the next connect)."""
        account = acc.find(self.accounts, account_id)
        if account is None:
            return None
        merged = dict(account)
        merged.update(changes)
        clean = acc.sanitize_account(merged)
        if clean is None:
            return None
        clean['id'] = account['id']
        clean['remote'] = account['remote']
        if clean['engine'] != account['engine']:
            with self._lock:
                self._controllers.pop(account['id'], None)       # the other engine needs another controller
        account.clear()
        account.update(clean)
        self._save()
        return account

    def remove(self, account_id, on_done=None):
        """Disconnect, then forget the account: its rclone section, its cache and log files; the (empty) mount folder is removed."""
        account = acc.find(self.accounts, account_id)
        if account is None:
            return False

        def job():
            ctl = self._controller(account)
            if ctl.state == 'mounted' or self._is_mounted(account):
                result = ctl.disconnect()
                if not result:
                    return result
            if account['provider'] != 'custom':
                rclonecfg.remove_section(account['remote'], self.config_file())
            shutil.rmtree(os.path.join(self._cache_base or cache_root(), account['id']), ignore_errors=True)
            from . import filecache, metacache
            metacache.cache.clear(account['id'])
            filecache.cache.clear(account['id'])
            for suffix in ('.log', '.err'):
                try:
                    os.unlink(os.path.join(self._state_root or state_dir(), account['id'] + suffix))
                except OSError:
                    pass
            try:
                os.rmdir(account['mount'])          # only succeeds when empty
            except OSError:
                pass
            with self._lock:
                self.accounts[:] = [a for a in self.accounts if a['id'] != account_id]
                self._controllers.pop(account_id, None)
                self._save()
            return controller.Result(True)
        return self._work(account_id, job, on_done, 'remove')

    def _is_mounted(self, account):
        return (self._mounted or mountinfo.is_cloud_mount)(account['mount'])

    # ------------------------------------------------------------------ sign-in
    def sign_in_oauth(self, account, client_id='', client_secret='', on_url=None, on_done=None):
        """Browser sign-in (Google Drive, OneDrive, Dropbox, Box) through `rclone authorize <backend>` (no questions asked on a terminal).
        The browser opens; the token comes back on stdout and is stored by Hive in its private 0600 config. A custom client id/secret go
        through the environment, not argv. -> SignIn handle."""
        env = self.env or self.check_environment()
        spec = providers.PROVIDERS[account['provider']]
        backend = spec['rclone_type']
        read_only = account.get('read_only', False)
        rclonecfg.set_section(account['remote'], rclonecfg.oauth_section(backend, client_id, client_secret, read_only), self.config_file())
        child_env = controller.clean_env()
        child_env.update(providers.authorize_env(client_id, client_secret, read_only, backend))
        proc = self._popen(providers.authorize_argv(env.rclone, backend), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           text=True, env=child_env, start_new_session=True)
        handle = SignIn(proc)
        self._signins[account['id']] = handle

        def read():
            collected = []
            for line in proc.stdout:
                collected.append(line)
                url = extract_auth_url(line)
                if url and not handle.url:
                    handle.url = url
                    if on_url:
                        on_url(url)
            code = proc.wait()
            text = ''.join(collected)
            token = rclonecfg.extract_token(text)
            if code == 0 and token:
                result = self._finish_oauth(account, spec, token, client_id, client_secret, read_only)
            elif code < 0:
                result = controller.Result(False, 'cancelled', 'Sign-in cancelled.')
            else:
                code_name, message = errors.explain(text.replace(token, '') if token else text)    # explain() redacts what it shows
                result = controller.Result(False, code_name, message)
            handle.done = True              # only now: the token is stored, so whoever sees `done` also sees the finished account
            self._signins.pop(account['id'], None)
            if on_done:
                on_done(result)
            self.notify(account['id'])
        threading.Thread(target=read, daemon=True).start()
        return handle

    sign_in_google = sign_in_oauth

    def _finish_oauth(self, account, spec, token, client_id, client_secret, read_only):
        sections = rclonecfg.read(self.config_file())
        section = sections.get(account['remote'], rclonecfg.oauth_section(spec['rclone_type'], client_id, client_secret, read_only))
        section['token'] = token
        if spec.get('post') == 'onedrive':
            try:
                info = self._onedrive(token)
            except (OSError, ValueError, KeyError) as exc:
                return controller.Result(False, 'onedrive', 'Signed in, but OneDrive did not tell which drive to use (%s).' % rclonecfg.redact(str(exc))[:80])
            section['drive_id'], section['drive_type'] = info
        sections[account['remote']] = section
        rclonecfg.write(sections, self.config_file())
        return controller.Result(True)

    def sign_in_fields(self, account, values, on_done=None):
        """Providers with a form (Nextcloud/WebDAV, S3, B2): secrets flagged 'obscured' go through `rclone obscure -` (stdin); everything is
        written to the private 0600 config and the connection is tested (`rclone lsd`) before the account counts as signed in."""
        env = self.env or self.check_environment()
        spec = providers.PROVIDERS[account['provider']]

        def job():
            hidden = {}
            for key, _label, kind, _required, _default in spec['fields']:
                if kind == 'obscured' and values.get(key):
                    try:
                        hidden[key] = rclonecfg.obscure(env.rclone, values[key], self._run)
                    except (RuntimeError, OSError, subprocess.SubprocessError):
                        return controller.Result(False, 'obscure', 'rclone could not process the password.')
            rclonecfg.set_section(account['remote'], rclonecfg.fields_section(spec, values, hidden), self.config_file())
            try:
                done = self._run(providers.check_argv(env.rclone, self.config_file(), account['remote'], account.get('root', '')),
                                 capture_output=True, text=True, timeout=90, stdin=subprocess.DEVNULL, env=controller.clean_env())
            except (OSError, subprocess.SubprocessError):
                rclonecfg.remove_section(account['remote'], self.config_file())
                return controller.Result(False, 'timeout', 'The test timed out. Check the address and your connection.')
            if done.returncode != 0:
                rclonecfg.remove_section(account['remote'], self.config_file())
                code, message = errors.explain((done.stderr or '') + (done.stdout or ''))
                if code == 'needs_signin':
                    code, message = 'bad_credentials', 'The server refused the user name or password.'
                return controller.Result(False, code, message)
            return controller.Result(True)
        return self._work(account['id'], job, on_done, 'signin')

    def sign_in_mega(self, account, email, password, on_done=None):
        """MEGA through rclone: the password reaches rclone through STDIN only (`rclone obscure -`) and is stored obscured in the private
        0600 config; the connection is tested before the account counts as signed in. The plain password is not kept anywhere."""
        env = self.env or self.check_environment()

        def job():
            try:
                hidden = rclonecfg.obscure(env.rclone, password, self._run)
            except (RuntimeError, OSError, subprocess.SubprocessError):
                return controller.Result(False, 'obscure', 'rclone could not process the password.')
            rclonecfg.set_section(account['remote'], rclonecfg.mega_section(email, hidden), self.config_file())
            try:
                done = self._run(providers.check_argv(env.rclone, self.config_file(), account['remote']), capture_output=True, text=True,
                                 timeout=90, stdin=subprocess.DEVNULL, env=controller.clean_env())
            except (OSError, subprocess.SubprocessError):
                rclonecfg.remove_section(account['remote'], self.config_file())
                return controller.Result(False, 'timeout', 'The sign-in timed out. Check your connection.')
            if done.returncode != 0:
                rclonecfg.remove_section(account['remote'], self.config_file())
                code, message = errors.explain((done.stderr or '') + (done.stdout or ''))
                return controller.Result(False, code, message)
            return controller.Result(True)
        return self._work(account['id'], job, on_done, 'signin')

    def known_google_client(self):
        """(client_id, client_secret) of an existing Drive account in the private config: a second account does not need retyping it."""
        sections = rclonecfg.read(self.config_file())
        for account in self.accounts:
            section = sections.get(account['remote'], {})
            if account['provider'] == 'gdrive' and section.get('client_id'):
                return section.get('client_id', ''), section.get('client_secret', '')
        return '', ''

    def check_megacmd(self, on_done):
        """Is MEGAcmd usable? (FUSE commands present, signed in?) -> on_done(Result) from a worker thread."""
        def job():
            ok, text = controller.diagnose_megacmd(self._run)
            if ok:
                try:
                    who = self._run(providers.megacmd_whoami_argv(), capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
                    body = ((who.stdout or '') + (who.stderr or '')).strip()
                    if who.returncode != 0 or 'not logged in' in body.lower():
                        ok, text = False, 'MEGAcmd works but is not signed in yet: enter your e-mail and password and press Sign in.'
                    else:
                        text = 'MEGAcmd is ready. ' + body.splitlines()[-1][:80] if body else 'MEGAcmd is ready.'
                except (OSError, subprocess.SubprocessError):
                    ok, text = False, 'MEGAcmd could not be started.'
            self.notify(None)
            on_done(controller.Result(ok, 'ok' if ok else 'megacmd', text))
        threading.Thread(target=job, daemon=True).start()

    def sign_in_megacmd(self, account, email, password, code='', on_done=None):
        """MEGAcmd sign-in inside Hive, two-factor included (no terminal): a MEGAcmd session that is already signed in as the same
        e-mail is reused; a different account is never silently replaced."""
        def job():
            who = self._run(providers.megacmd_whoami_argv(), capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
            body = ((who.stdout or '') + (who.stderr or '')).strip()
            current = re.search(r'[\w.+-]+@[\w-]+\.[\w.-]+', body) if who.returncode == 0 and 'not logged in' not in body.lower() else None
            if current:
                if current.group(0).lower() == email.strip().lower():
                    return controller.Result(True)
                return controller.Result(False, 'other_account', 'MEGAcmd is already signed in as %s. Sign out of it first (mega-logout) or use that e-mail.' % current.group(0))
            result = controller.megacmd_login(email.strip(), password, code.strip(), popen=self._popen)
            if not result.ok:
                return result
            who = self._run(providers.megacmd_whoami_argv(), capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
            if who.returncode != 0 or 'not logged in' in ((who.stdout or '') + (who.stderr or '')).lower():
                return controller.Result(False, 'megacmd', 'MEGAcmd did not accept the sign-in.')
            return controller.Result(True)
        return self._work(account['id'], job, on_done, 'signin')

    def activities(self):
        """What is going on right now, for the status bar: [(account name, kind, seconds, phase)] with kind connect / disconnect / signin /
        browser / test / remove."""
        found = []
        for account in self.accounts:
            account_id = account['id']
            handle = self._signins.get(account_id)
            if handle is not None and not handle.done:
                found.append((account['name'], 'browser', 0.0, ''))
                continue
            if account_id not in self._busy:
                continue
            with self._lock:
                ctl = self._controllers.get(account_id)
            kind = self._labels.get(account_id) or 'connect'
            found.append((account['name'], kind, ctl.elapsed() if ctl is not None and kind == 'connect' else 0.0,
                          ctl.phase if ctl is not None and kind == 'connect' else ''))
        return found

    def test_connection(self, account_id, on_done=None):
        """Re-run the cheap check (rclone lsd) for an account: used by 'Test' in the account settings."""
        account = acc.find(self.accounts, account_id)
        env = self.env or self.check_environment()
        if account is None or account['engine'] != 'rclone':
            return False

        def job():
            began = time.monotonic()
            try:
                done = self._run(providers.check_argv(env.rclone, self.config_file(), account['remote'], account.get('root', '')),
                                 capture_output=True, text=True, timeout=90, stdin=subprocess.DEVNULL, env=controller.clean_env())
            except (OSError, subprocess.SubprocessError):
                return controller.Result(False, 'timeout', 'The test timed out.')
            if done.returncode == 0:
                return controller.Result(True, 'ok', 'The connection works (%.1f s to list the top folder).' % (time.monotonic() - began))
            code, message = errors.explain((done.stderr or '') + (done.stdout or ''))
            return controller.Result(False, code, message)
        return self._work(account_id, job, on_done, 'test')


manager = None


def get(notify=None, profile_getter=None):
    """The process-wide manager (created on first use)."""
    global manager
    if manager is None:
        manager = CloudManager(notify=notify, profile_getter=profile_getter)
    elif notify is not None:
        manager.notify = notify
    return manager


def recycle_bin(path):
    """Where deleting `path` on a cloud mount sends it: the provider's own bin (its name), or '' when it is gone for good."""
    account = manager.account_for_path(path) if manager is not None else None
    return providers.RECYCLE_BINS.get(account.get('provider'), '') if account else ''
