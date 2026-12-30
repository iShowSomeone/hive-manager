# Plugin manifest / registry / install / update-check tests (no GTK needed).
import io
import json
import os
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from hivemanager import updates  # noqa: E402
from hivemanager.plugins import deps, extensions, install, manifest, registry  # noqa: E402


def make(folder, pid='demo', body='', **extra):
    os.makedirs(folder, exist_ok=True)
    data = {'api': 1, 'id': pid, 'name': pid, 'version': '1.0.0', 'entry': 'main.py', 'opens': {'extensions': ['.TXT']}, **extra}
    with open(os.path.join(folder, 'plugin.json'), 'w') as handle:
        json.dump(data, handle)
    with open(os.path.join(folder, 'main.py'), 'w') as handle:
        handle.write(body)
    return folder


class Plugins(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = temp.name
        env = mock.patch.dict(os.environ, {'XDG_DATA_HOME': self.tmp + '/data', 'XDG_CONFIG_HOME': self.tmp + '/config'})
        env.start()
        self.addCleanup(env.stop)
        for key in ('HIVE_PLUGIN_PATH', 'HIVE_NO_PLUGINS', 'HIVE_ADMIN'):
            os.environ.pop(key, None)

    def test_manifest_rejects_bad_input(self):
        folder = make(self.tmp + '/p')
        self.assertEqual(manifest.load(folder)['extensions'], ['txt'])
        for extra in ({'api': 2}, {'id': '../x'}, {'entry': '../main.py'}, {'runtime': 'magic'}, {'runtime': 'command'},
                      {'min_app': '9.0.0'}, {'opens': []}):
            make(folder, **extra)
            with self.assertRaises(manifest.ManifestError, msg=extra):
                manifest.load(folder, '1.1.1')

    def test_install_starts_disabled_and_remove(self):
        plugin = install.install(make(self.tmp + '/src'))
        self.assertEqual(registry.enabled_plugins(), [])
        registry.set_value('enabled', 'demo', True)
        self.assertEqual([p['id'] for p in registry.openers('/a/B.Txt')], ['demo'])
        install.install(self.tmp + '/src')                        # an update switches it off again
        self.assertEqual(registry.enabled_plugins(), [])
        install.remove(registry.discover()[0])
        self.assertEqual(registry.discover(), [])
        self.assertEqual(plugin['id'], 'demo')

    def test_zip_traversal_and_links_are_refused(self):
        for name, attr in (('../evil', 0), ('/evil', 0), ('link', 0o120777 << 16)):
            data = io.BytesIO()
            with zipfile.ZipFile(data, 'w') as archive:
                info = zipfile.ZipInfo(name)
                info.external_attr = attr
                archive.writestr(info, 'x')
            data.seek(0)
            with self.assertRaises(install.InstallError, msg=name):
                install.extract_zip(data, self.tmp + '/out')

    def test_github_install_from_a_sub_folder(self):
        data = io.BytesIO()
        with zipfile.ZipFile(data, 'w') as archive:
            archive.writestr('repo-main/demo/plugin.json', json.dumps({'api': 1, 'id': 'demo', 'name': 'D', 'version': '1'}))
            archive.writestr('repo-main/demo/main.py', '')
        with mock.patch.object(install, 'fetch', return_value=data.getvalue()) as fetch:
            install.install('https://github.com/me/repo/tree/main/demo')
        fetch.assert_called_with('https://github.com/me/repo/archive/main.zip')
        self.assertEqual(registry.discover()[0]['id'], 'demo')
        self.assertIsNone(install.github_zip_url('https://example.com/x'))

    def test_one_plugin_from_a_large_repository(self):
        data = io.BytesIO()
        with zipfile.ZipFile(data, 'w') as archive:
            archive.writestr('r-main/demo/plugin.json', '{}')
            archive.writestr('r-main/other/big.bin', 'x' * 100)
        with mock.patch.object(install, 'MAX_BYTES', 50):
            install.extract_zip(data, self.tmp + '/out', 'demo')
        self.assertEqual(os.listdir(self.tmp + '/out/r-main'), ['demo'])

    def test_command_argv_uses_no_shell(self):
        plugin = {'runtime': 'command', 'command': 'view %F'}
        self.assertEqual(registry.build_argv(plugin, ['/a b;rm', '/c'], '/'), ['view', '/a b;rm', '/c'])

    def test_safe_mode(self):
        install.install(make(self.tmp + '/src'))
        registry.set_value('enabled', 'demo', True)
        with mock.patch.dict(os.environ, {'HIVE_NO_PLUGINS': '1'}):
            self.assertEqual(registry.enabled_plugins(), [])

    def test_a_failing_extension_is_switched_off(self):
        body = 'def context_actions(api, paths, folder):\n    raise RuntimeError("boom")\n'
        install.install(make(self.tmp + '/src', body=body, runtime='extension'))
        registry.set_value('enabled', 'demo', True)
        extensions.start()
        self.assertIn('demo', extensions._loaded)
        self.assertEqual(extensions.context_actions(None, [], '/'), [])
        self.assertNotIn('demo', extensions._loaded)
        self.assertEqual(registry.enabled_plugins(), [])
        self.assertIn('boom', registry.load_state()['errors']['demo'])

    def test_deps_reject_anything_but_package_names(self):
        for bad in ('-y', './x', 'https://x/y', 'pkg.deb', 'name-', 'a b', 'x;rm'):
            make(self.tmp + '/p', deps={'debian': [bad]})
            with self.assertRaises(manifest.ManifestError, msg=bad):
                manifest.load(self.tmp + '/p')
        make(self.tmp + '/p', deps={'arch': ['gtksourceview5', 'gcc-c++'], 'nixos': 5})
        self.assertEqual(manifest.load(self.tmp + '/p')['deps'], {'arch': ['gtksourceview5', 'gcc-c++']})

    def test_missing_deps_per_family(self):
        plugin = {'deps': {'debian': ['a', 'b', 'virt'], 'arch': ['c', 'd']}}
        dpkg = mock.Mock(stdout='installed\ta\tvirt (= 1)\nconfig-files\tb\t\n')
        self.assertEqual(deps.missing(plugin, 'apt', lambda argv: dpkg), ['b'])
        self.assertEqual(deps.missing(plugin, 'pacman', lambda argv: mock.Mock(stdout='d\n')), ['d'])
        self.assertEqual(deps.missing(plugin, 'dnf', lambda argv: None), [])      # nothing declared for this family

    def test_install_commands(self):
        argv = deps.command('apt', ['a'], ['pkexec'])
        self.assertEqual((argv[0], argv[-1]), ('pkexec', 'a'))
        self.assertIn('--no-remove', argv[3])
        self.assertEqual(deps.command('pacman', ['a'], ['pkexec'])[-3:], ['--needed', '--noconfirm', 'a'])
        with self.assertRaises(ValueError):
            deps.command('apt', ['-oX'], [])
        refused = deps.install(['a'], 'pacman', ['pkexec'], run=lambda *a, **k: mock.Mock(returncode=126, stdout=''))
        self.assertFalse(refused[0])
        self.assertIn('sudo pacman -S a', deps.install(['a'], 'pacman', [])[1])

    def test_update_check(self):
        def at(tag):
            return lambda _url: f'{updates.REPO_URL}/releases/tag/{tag}'
        self.assertEqual(updates.check('1.1.1', at('v1.2.0'))[0], 'new')
        self.assertEqual(updates.check('1.1.1', at('v1.1.1'))[0], 'current')
        self.assertEqual(updates.check('1.1.1', at('v1.0.2'))[0], 'ahead')
        self.assertEqual(updates.check('1.1.1', lambda u: u)[0], 'error')


if __name__ == '__main__':
    unittest.main()
