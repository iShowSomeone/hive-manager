# Stands in for the GTK window in the bus test: records its arguments; as a dialog it answers like the real one, or stays open (E2E_HOLD).
import json
import os
import sys
import time

args = sys.argv[1:]
with open(os.environ['E2E_LOG'], 'a') as handle:
    handle.write(json.dumps({'args': args, 'starter_vars': sorted(v for v in os.environ if v.startswith('DBUS_STARTER'))}) + '\n')
if '--chooser-request' in args:
    request = json.loads(sys.stdin.read())
    if os.environ.get('E2E_HOLD') or request.get('kind') == 'save':
        time.sleep(30)
    print('(hive-manager:1): Gtk-WARNING **: noise that is not JSON')
    print(json.dumps({'response': 0, 'results': {'uris': ['file:///tmp/x%20y.png'], 'writable': True, 'current_filter': ['Images', [[0, '*.png']]]}}))
