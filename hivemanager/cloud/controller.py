# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# One controller per cloud account: connect / disconnect / health check. Blocking calls (the manager runs them in a worker thread).
# No GTK. Process spawning, mount detection and the clock are injectable, so tests run against a fake rclone without FUSE.
#
# States: idle -> starting -> mounted -> stopping -> idle ; failed (with a reason) ; mounted by an EARLIER Hive run is "adopted".

import os
import re
import signal
import subprocess
import time

from . import accounts, errors, mountinfo, providers
from .rclonecfg import redact

MOUNT_TIMEOUT = 120.0           # rclone logs in and loads the file list BEFORE the mount appears: big MEGA accounts take a while
STOP_TIMEOUT = 6.0
STATES = ('idle', 'starting', 'mounted', 'stopping', 'failed')


def clean_env(environ=None):
    """Environment for rclone: the user's RCLONE_* variables (another config, a config password, flags) must not change what Hive does."""
    return {k: v for k, v in (environ if environ is not None else os.environ).items() if not k.startswith('RCLONE_')}


def tail(path, lines=12, limit=4000):
    try:
        with open(path, 'rb') as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - limit))
            data = handle.read().decode('utf-8', 'replace')
    except OSError:
        return ''
    return '\n'.join(data.splitlines()[-lines:])


class Result:
    def __init__(self, ok, code='ok', message=''):
        self.ok, self.code, self.message = ok, code, message

    def __bool__(self):
        return self.ok

    def __repr__(self):
        return f'Result({self.ok}, {self.code!r})'


def find_mount_pid(mountpoint, proc_root='/proc'):
    """The pid of YOUR `rclone ... mount <remote> <mountpoint>` process, or None."""
    try:
        names = os.listdir(proc_root)
    except OSError:
        return None
    for name in names:
        if not name.isdigit():
            continue
        try:
            with open(os.path.join(proc_root, name, 'cmdline'), 'rb') as handle:
                argv = handle.read().decode('utf-8', 'replace').split('\0')
            if os.stat(os.path.join(proc_root, name)).st_uid != os.getuid():
                continue
        except OSError:
            continue
        if 'mount' in argv and mountpoint in argv and os.path.basename(argv[0]).startswith('rclone'):
            return int(name)
    return None


class MountController:
    """rclone engine."""

    def __init__(self, account, rclone, config, fusermount, state_dir, cache_dir, profile='balanced', popen=subprocess.Popen,
                 run=subprocess.run, mounted=None, other_mounts=(), clock=time.monotonic, sleep=time.sleep, environ=None, rclone_version=None, warm=True, home=None):
        self.account, self.rclone, self.config, self.fusermount = account, rclone, config, fusermount
        self.state_dir, self.cache_dir, self.profile = state_dir, cache_dir, profile
        self._popen, self._run, self._clock, self._sleep, self._environ = popen, run, clock, sleep, environ
        self._mounted = mounted or (lambda path: mountinfo.is_cloud_mount(path))
        self.other_mounts = other_mounts
        self.rclone_version, self.warm, self.home = rclone_version, warm, home
        self.connect_seconds = 0.0
        self.started = 0.0
        self.phase = ''                       # what the status bar says while connecting: preparing / spawned / waiting / megacmd_*
        self.proc = None
        self.state = 'idle'
        self.adopted = False
        self.problem = Result(True)

    # ------------------------------------------------------------------ paths
    @property
    def mountpoint(self):
        return self.account['mount']

    def log_file(self):
        return os.path.join(self.state_dir, self.account['id'] + '.log')

    def _err_file(self):
        return os.path.join(self.state_dir, self.account['id'] + '.err')

    # ------------------------------------------------------------------ connect
    def adopt(self):
        """Already mounted (Hive was closed / crashed with keep-connected on)? Then just remember it."""
        if self._mounted(self.mountpoint):
            self.state, self.adopted, self.problem = 'mounted', True, Result(True)
            return True
        return False

    def connect(self):
        if self.state == 'mounted' and self._mounted(self.mountpoint):
            return Result(True)
        if self.adopt():
            return Result(True)
        self.state = 'starting'
        self.started = self._clock()
        self.phase = 'preparing'
        check = accounts.prepare_mount_dir(self.mountpoint, home=self.home, other_mounts=self.other_mounts, is_mountpoint=lambda p: self._mounted(p))
        if not check:
            return self._fail(check.code, check.message)
        try:
            os.makedirs(self.state_dir, mode=0o700, exist_ok=True)
            os.makedirs(self.cache_dir, mode=0o700, exist_ok=True)
        except OSError as exc:
            return self._fail('state', 'Cannot create the working folders: %s' % exc.strerror)
        argv = providers.mount_argv(self.rclone, self.config, self.account, self.mountpoint, self.cache_dir, self.log_file(), self.profile, self.rclone_version)
        self.started = self._clock()
        self.phase = 'spawned'
        try:
            err = os.open(self._err_file(), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            try:
                self.proc = self._popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err, start_new_session=True,
                                        env=clean_env(self._environ), close_fds=True)
            finally:
                os.close(err)
        except OSError as exc:
            return self._fail('spawn', 'Cannot start rclone: %s' % exc.strerror)
        deadline = self._clock() + MOUNT_TIMEOUT
        self.phase = 'waiting'
        while self._clock() < deadline:
            if self.proc.poll() is not None:
                return self._fail_from_logs()
            if self._mounted(self.mountpoint):
                self.state, self.adopted, self.problem = 'mounted', False, Result(True)
                self.connect_seconds = self._clock() - self.started
                self._warm_root()
                return Result(True)
            self._sleep(0.25)
        self._kill()
        return self._fail('timeout', 'The mount did not appear in time. Check your connection and try again.')

    def _warm_root(self):
        """Read the top folder once in the background: rclone fetches and caches the listing, so the first click in Hive is instant."""
        from .. import runtime
        if not self.warm or not runtime.get('cloud_warm', True):
            return

        def read():
            try:
                with os.scandir(self.mountpoint) as entries:
                    for _entry in entries:
                        pass
            except OSError:
                pass
        import threading
        threading.Thread(target=read, daemon=True).start()

    def elapsed(self):
        """Seconds since connecting began (shown while 'Connecting')."""
        return max(0.0, self._clock() - self.started) if self.state == 'starting' and self.started else 0.0

    def _fail(self, code, message):
        self.state, self.problem = 'failed', Result(False, code, message)
        return self.problem

    def _fail_from_logs(self):
        text = tail(self._err_file()) + '\n' + tail(self.log_file())
        code, message = errors.explain(text)
        return self._fail(code, message)

    # ------------------------------------------------------------------ health
    def check(self):
        """Cheap, no network: has rclone died, has the mount vanished? Updates and returns the state."""
        if self.state != 'mounted':
            return self.state
        if self.proc is not None and self.proc.poll() is not None:
            self._fail_from_logs()
        elif not self._mounted(self.mountpoint):
            self._fail('gone', 'The cloud folder was unmounted.')
        return self.state

    # ------------------------------------------------------------------ refresh
    def forget_listings(self):
        """Reload pressed: make rclone drop its in-memory folder listings (SIGHUP, rclone's documented way), so the next listing is
        fetched from the provider instead of the cache. -> True when a signal was sent."""
        if self.state != 'mounted':
            return False
        try:
            if self.proc is not None:
                if self.proc.poll() is not None:
                    return False
                self.proc.send_signal(signal.SIGHUP)
                return True
            pid = find_mount_pid(self.mountpoint)            # adopted: mounted by an earlier run of Hive
            if pid is None:
                return False
            os.kill(pid, signal.SIGHUP)
            return True
        except OSError:
            return False

    # ------------------------------------------------------------------ disconnect
    def disconnect(self):
        """Unmount cleanly: SIGTERM (rclone unmounts itself), then `fusermount -u`, then lazy `-uz`, SIGKILL last. -> Result."""
        self.state = 'stopping'
        if self.proc is not None and self.proc.poll() is None:
            try:
                self.proc.send_signal(signal.SIGTERM)
            except OSError:
                pass
            self._wait(self.proc, STOP_TIMEOUT)
        if self._mounted(self.mountpoint):
            for lazy in (False, True):
                self._unmount(lazy)
                if not self._mounted(self.mountpoint):
                    break
        self._kill()
        if self._mounted(self.mountpoint):
            return self._fail('busy', 'Could not unmount: something is still using the folder. Close files from it and try again.')
        self.state, self.proc, self.adopted, self.problem = 'idle', None, False, Result(True)
        return Result(True)

    def _unmount(self, lazy):
        try:
            self._run(providers.unmount_argv(self.fusermount, self.mountpoint, lazy), capture_output=True, text=True, timeout=15)
        except (OSError, subprocess.SubprocessError):
            pass

    def _wait(self, proc, seconds):
        end = self._clock() + seconds
        while self._clock() < end:
            if proc.poll() is not None:
                return True
            self._sleep(0.1)
        return proc.poll() is not None

    def _kill(self):
        proc = self.proc
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass
            self._wait(proc, 2.0)


class MegaCmdController(MountController):
    """MEGAcmd engine (fallback for MEGA, e.g. accounts with two-factor sign-in). MEGAcmd keeps its own background server and its own
    login, so Hive only manages the FUSE mount: `mega-whoami` must already say we are logged in (sign in with `mega-login` in a
    terminal; Hive never passes a password on a command line). Command names: providers.MEGACMD. MEGAcmd's command set differs
    between releases: `diagnose()` reports what the installed one offers."""

    def forget_listings(self):
        return False                                     # MEGAcmd keeps its own tree up to date; there is no rclone to tell

    def connect(self):
        if self._mounted(self.mountpoint):
            self.state, self.adopted, self.problem = 'mounted', True, Result(True)
            return Result(True)
        self.state = 'starting'
        self.started = self._clock()
        self.phase = 'megacmd_check'
        check = accounts.prepare_mount_dir(self.mountpoint, home=self.home, other_mounts=self.other_mounts, is_mountpoint=lambda p: self._mounted(p))
        if not check:
            return self._fail(check.code, check.message)
        who = self._cmd(providers.megacmd_whoami_argv())
        if who is None:
            return self._fail('megacmd', 'MEGAcmd could not be started.')
        if who.returncode != 0 or 'not logged in' in (who.stdout + who.stderr).lower():
            return self._fail('needs_signin', 'MEGAcmd is not signed in. Open this account’s settings and choose “Sign in again…”.')
        remote = self.account.get('root') or ''
        self.phase = 'megacmd_mount'
        name = providers.megacmd_mount_name(self.mountpoint)
        # 1. add the mount under a name Hive chose (fuse-add also enables it unless --disabled); an existing one is fine
        added = self._cmd(providers.megacmd_add_argv(self.mountpoint, '/' + remote, name, bool(self.account.get('read_only'))))
        add_text = ((added.stdout or '') + (added.stderr or '')) if added else ''
        if added is None or (added.returncode != 0 and not re.search(r'already|exist', add_text, re.IGNORECASE)):
            return self._megacmd_failed('MEGAcmd refused to add the mount', add_text)
        # 2. enable it; "already enabled" / an identifier it does not know are not fatal: only the mount itself is proof
        enable_text = ''
        for identifier in (name, self.mountpoint):
            done = self._cmd(providers.megacmd_enable_argv(identifier))
            enable_text = ((done.stdout or '') + (done.stderr or '')) if done else ''
            if done is not None and done.returncode == 0:
                break
        deadline = self._clock() + MOUNT_TIMEOUT
        while self._clock() < deadline:
            if self._mounted(self.mountpoint):
                self.state, self.adopted, self.problem = 'mounted', False, Result(True)
                return Result(True)
            self._sleep(0.5)
        return self._megacmd_failed('The MEGAcmd mount did not appear', (add_text + '\n' + enable_text).strip(), show=True)

    def _megacmd_failed(self, head, text, show=False):
        """A failure with what MEGAcmd said (add / enable output, and `mega-fuse-show` when asked), secrets removed, so the problem can be
        understood from the status line alone."""
        said = redact(re.sub(r'\[\d{4}-\d\d-\d\d_[\d-]+\.\d+ cmd [A-Z]+\s*', '', text or '').strip())
        if show:
            shown = self._cmd(providers.MEGACMD['fuse_show'])
            if shown is not None and (shown.stdout or '').strip():
                said += ' | mounts known to MEGAcmd:' + ' ' + ' / '.join((shown.stdout or '').strip().splitlines()[-4:])
        code, message = errors.explain(said)
        if code in ('unknown', 'bad_credentials'):
            code, message = 'megacmd', head + ((': ' + said[-300:]) if said else '.')
        return self._fail(code, message)

    def check(self):
        if self.state == 'mounted' and not self._mounted(self.mountpoint):
            self._fail('gone', 'The cloud folder was unmounted.')
        return self.state

    def disconnect(self):
        self.state = 'stopping'
        self._cmd(providers.megacmd_disable_argv(providers.megacmd_mount_name(self.mountpoint)))
        if self._mounted(self.mountpoint):
            self._cmd(providers.megacmd_disable_argv(self.mountpoint))
        if self._mounted(self.mountpoint):
            for lazy in (False, True):
                self._unmount(lazy)
                if not self._mounted(self.mountpoint):
                    break
        if self._mounted(self.mountpoint):
            return self._fail('busy', 'Could not unmount: something is still using the folder.')
        self.state, self.adopted, self.problem = 'idle', False, Result(True)
        return Result(True)

    def _cmd(self, argv):
        try:
            return self._run(argv, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError):
            return None


def diagnose_megacmd(run=subprocess.run):
    """-> (ok, text): does the installed MEGAcmd offer the fuse commands Hive uses? (checks `mega-help`)."""
    try:
        done = run(providers.MEGACMD['help'], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as exc:
        return False, 'MEGAcmd could not be run: %s' % exc
    text = (done.stdout or '') + (done.stderr or '')
    missing = [name for name in ('fuse-add', 'fuse-enable', 'fuse-disable') if name not in text]
    if missing:
        return False, 'This MEGAcmd has no FUSE support (missing: %s). Update MEGAcmd or use rclone for MEGA.' % ', '.join(missing)
    return True, 'MEGAcmd FUSE commands are available.'


# ---------------------------------------------------------------------------------------------- MEGAcmd sign-in (with two-factor)
# A prompt is the LAST line of what MEGAcmd printed so far, while it waits for input. The code prompt must name a code / token or the
# authenticator app: a looser pattern also matched words like "auth" in ordinary output.
_PASSWORD_PROMPT = re.compile(r'pass(word|phrase)?[^\n]*[:?]\s*$', re.IGNORECASE)
_CODE_PROMPT = re.compile(r'((authentication|authenticator|verification|security|two.?factor|multi.?factor|\b2fa\b|\bmfa\b)[^\n]*(code|token|pin)'
                          r'|code generated|authentication app|authenticator app)[^\n]*[:?]?\s*$', re.IGNORECASE)
# MEGAcmd's own help text ("Usage: login [--auth-code=XXXX] email password | ...") mentions two-factor options for EVERY account, so that text alone
# must never be read as "this account needs a code".
_USAGE_LINE = re.compile(r'^.*(usage:|\[--auth-code|\[--auth-key|exportedfolderurl|passwordprotectedlink|--auth-code=X|for more information).*$',
                         re.IGNORECASE | re.MULTILINE)
# Only a real statement from MEGA that the account needs a second factor counts.
_NEEDS_2FA = re.compile(r'(two.?factor|multi.?factor|\b2fa\b|\bmfa\b)[^\n]*(required|needed|is enabled|enabled for)'
                        r'|EMFAREQUIRED|code generated by your authentication app', re.IGNORECASE)
_BAD_2FA = re.compile(r'(invalid|wrong|incorrect|failed)[^\n]*(code|token|pin)|EFAILED|ETOOMANY|EEXPIRED', re.IGNORECASE)


def strip_usage(text):
    """MEGAcmd's text without its help/usage lines (they mention --auth-code for every account)."""
    return _USAGE_LINE.sub('', str(text or ''))


def classify_megacmd_login(transcript, code, asked_password, asked_code, returncode):
    """-> (code, message) for a FAILED mega-login. 'no_prompt' = MEGAcmd never asked for the password (printed its usage instead);
    'needs_code' ONLY when MEGA said the account needs a second factor or asked for one; 'bad_code' when a code was given and refused."""
    body = str(transcript or '')
    if not asked_password and re.search(r'usage:\s*(mega-)?login', body, re.IGNORECASE):
        return 'no_prompt', 'MEGAcmd did not ask for the password.'
    clean = strip_usage(body)
    if asked_code or _NEEDS_2FA.search(clean):
        if not code:
            return 'needs_code', ('MEGA asks for a two-factor code for this account. Enter the current 6-digit code from your authenticator '
                                   'app and press Sign in again.')
        if _BAD_2FA.search(clean) or asked_code:
            return 'bad_code', 'MEGA did not accept the two-factor code. Codes change every 30 seconds: enter the current one.'
    return errors.explain(clean)


def megacmd_login(email, password, code='', popen=subprocess.Popen, timeout=90.0, clock=time.monotonic, argv_fallback=True):
    """Sign in to MEGAcmd without a terminal window. The order is the one a person sees: e-mail and password first; a two-factor code
    is used or asked for only when MEGA asks for it. -> Result with code 'needs_code' (MEGA wants a second factor that was not given),
    'bad_code', 'bad_credentials', 'timeout', 'megacmd'...

    `mega-login EMAIL` runs on a pseudo-terminal (echo off) and Hive types the password at MEGAcmd's prompt, so the password is not on a
    command line. Some MEGAcmd releases print their usage instead of asking: then (argv_fallback) Hive runs `mega-login EMAIL PASSWORD`
    once; the password is then visible to `ps` of the same user / root for the second or two the command runs. A code given in advance
    is passed with the documented --auth-code; when MEGAcmd asks for one interactively Hive types it or (no code) stops right there."""
    first = _megacmd_session(providers.megacmd_login_argv(email, code), password, code, popen, timeout, clock)
    if first.code == 'no_prompt' and argv_fallback:
        return _megacmd_session(providers.megacmd_login_argv(email, code, password=password), password, code, popen, timeout, clock,
                                password_given=True)
    return first


def _megacmd_session(argv, password, code, popen, timeout, clock, password_given=False):
    import pty
    import select
    import termios
    master, slave = pty.openpty()
    try:
        attrs = termios.tcgetattr(slave)
        attrs[3] &= ~termios.ECHO                      # the password must not be echoed into the transcript
        termios.tcsetattr(slave, termios.TCSANOW, attrs)
    except (termios.error, OSError):
        pass
    try:
        proc = popen(argv, stdin=slave, stdout=slave, stderr=slave, close_fds=True, start_new_session=True, env=os.environ.copy())
    except OSError as exc:
        os.close(master)
        os.close(slave)
        return Result(False, 'megacmd', 'MEGAcmd could not be started: %s' % (exc.strerror or exc))
    os.close(slave)
    transcript, since = '', 0
    sent_password, sent_code, asked_code, stopped = password_given, False, False, False
    deadline = clock() + timeout
    try:
        while True:
            ready, _w, _x = select.select([master], [], [], 0.2)
            if ready:
                try:
                    data = os.read(master, 4096)
                except OSError:
                    data = b''                         # the child closed its side
                if not data:
                    break
                transcript += data.decode('utf-8', 'replace')
            fresh = transcript[since:]
            last = fresh.rstrip('\r\n ').splitlines()[-1] if fresh.strip() else ''
            waiting = bool(last) and not fresh.endswith('\n')
            if waiting and not sent_password and _PASSWORD_PROMPT.search(last) and not _CODE_PROMPT.search(last):
                os.write(master, (password + '\n').encode('utf-8'))
                sent_password, since = True, len(transcript)
            elif waiting and _CODE_PROMPT.search(last) and not sent_code:
                asked_code = True
                if not code:                           # MEGA wants a second factor: stop and let the user type it
                    stopped = True
                    proc.kill()
                    break
                os.write(master, (code + '\n').encode('utf-8'))
                sent_code, since = True, len(transcript)
            elif waiting and sent_code and _CODE_PROMPT.search(last):
                stopped = True                         # asked again: the code was refused
                proc.kill()
                break
            if proc.poll() is not None and not ready:
                break
            if clock() > deadline:
                proc.kill()
                return Result(False, 'timeout', 'MEGAcmd did not answer in time.')
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
    finally:
        try:
            os.close(master)
        except OSError:
            pass
    clean = transcript
    for secret in (password, code):
        if secret:
            clean = clean.replace(secret, '***')
    if proc.returncode == 0 and not stopped:
        return Result(True)
    code_name, message = classify_megacmd_login(clean, code, sent_password, asked_code, proc.returncode)
    return Result(False, code_name, message)
