#!/usr/bin/env python3
# A stand-in for rclone used by the cloud tests (no network, no FUSE). Behaviour is chosen with FAKE_RCLONE_MODE:
#   ok (default) | bad_login | offline | die | hang | token_expired
# `mount` creates <mountpoint>/../.hive-fake-mounted-<name> marker (the tests treat it as "mounted"), runs until SIGTERM, removes it.
# It records every argv in $FAKE_RCLONE_LOG (one JSON line per call) so tests can assert that no secret was on a command line.
import json, os, signal, sys, time

args = sys.argv[1:]
log = os.environ.get('FAKE_RCLONE_LOG')
if log:
    with open(log, 'a') as handle:
        handle.write(json.dumps({'argv': args, 'stdin': None, 'env_rclone': sorted(k for k in os.environ if k.startswith('RCLONE_'))}) + '\n')
mode = os.environ.get('FAKE_RCLONE_MODE', 'ok')
rest = [a for a in args if a != '--config']
if '--config' in args:
    config = args[args.index('--config') + 1]
    rest = [a for a in args if a not in ('--config', config)]
cmd = rest[0] if rest else ''

if cmd == 'version':
    print('rclone v1.66.0\n- os/version: fake')
elif cmd == 'obscure':
    print('OBSCURED_' + sys.stdin.read().strip()[::-1])
elif cmd == 'lsd':
    if mode == 'bad_login':
        sys.stderr.write("ERROR : Failed to create file system: couldn't login: Object (typically, node or user) not found\n"); sys.exit(1)
    if mode == 'offline':
        sys.stderr.write('ERROR : dial tcp: lookup mega.nz: no such host\n'); sys.exit(1)
    print('          -1 2026-01-01 00:00:00        -1 Documents')
elif cmd == 'authorize':
    # the real one prints the link as a NOTICE and the token between the markers; it never asks anything on the terminal
    print('2026/12/09 NOTICE: If your browser doesn\'t open automatically go to the following link: http://127.0.0.1:53682/auth?state=abc123')
    sys.stdout.flush()
    if mode == 'token_expired':
        sys.stderr.write('Failed to configure token: invalid_grant\n'); sys.exit(1)
    if mode == 'prompt':
        sys.stderr.write('y/n> 2026/12/09 CRITICAL: Failed to read line: EOF\n'); sys.exit(1)
    print('Paste the following into your remote machine --->\n{"access_token":"AAA","token_type":"Bearer","refresh_token":"RRR","expiry":"2026-12-09T12:00:00Z"}\n<---End paste')
elif cmd == 'mount':
    mountpoint = rest[2]
    marker = os.path.join(os.path.dirname(mountpoint), '.hive-fake-mounted-' + os.path.basename(mountpoint))
    if mode == 'bad_login':
        sys.stderr.write("Failed to create file system for \"x:\": couldn't login: Object (typically, node or user) not found\n"); sys.exit(1)
    if mode == 'die':
        sys.stderr.write('Fatal error: mount helper error: fusermount3: mount failed: Operation not permitted\n'); sys.exit(1)
    if mode == 'hang':
        time.sleep(60); sys.exit(0)

    def stop(*_a):
        try: os.unlink(marker)
        except OSError: pass
        sys.exit(0)
    signal.signal(signal.SIGTERM, stop)
    open(marker, 'w').write('1')
    while True:
        time.sleep(0.2)
else:
    sys.stderr.write('fake rclone: unknown command %r\n' % rest); sys.exit(2)
