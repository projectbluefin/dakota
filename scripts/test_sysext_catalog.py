"""Host-independent catalog checks. Never mount images or call the live helper."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


SOURCE = Path(__file__).resolve().parents[1] / 'files/sysext-catalog'


def module(name):
    spec = importlib.util.spec_from_file_location(name, SOURCE / f'{name}.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


catalog = module('catalog')
with patch.dict(sys.modules, catalog=catalog):
    compose = module('compose')
with patch.dict(sys.modules, catalog=catalog, compose=compose):
    builder = module('build')
    check = module('check')


class CatalogBuildTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.enterContext(patch.object(builder, 'ROOT', self.root))
        self.enterContext(patch.object(builder, 'OUTPUT', self.root / 'output'))
        self.enterContext(patch.object(catalog.platform, 'machine', return_value='x86_64'))
        self.run = self.enterContext(patch.object(builder, 'run'))
        self.item = dict(id='example', name='Example', binaries=['example'])

    def payload(self, reload=True):
        tree = self.root / 'example'
        for target, mode, text in [
            ('usr/bin/example', 0o755, 'test'),
            ('usr/lib/systemd/system/example.service', 0o644, '[Service]'),
            ('usr/lib/extension-release.d/extension-release.example', 0o644,
             'ID=bluefin-dakota\nSYSEXT_LEVEL=26.08\nSYSEXT_ID=example\nSYSEXT_VERSION_ID=1.2.3\n'
             'ARCHITECTURE=x86-64\n' + ('EXTENSION_RELOAD_MANAGER=1\n' if reload else '')),
        ]:
            path = tree / target
            path.parent.mkdir(parents=True, exist_ok=True)
            for parent in path.relative_to(tree).parents:
                (tree / parent).chmod(0o755)
            path.write_text(text)
            path.chmod(mode)
        return tree

    def test_curated_entries_map_to_elements_and_pins(self):
        items = compose.entries()
        for item in items:
            self.assertTrue((SOURCE.parents[1] / 'elements/sysext' / (item['id'] + '.bst')).is_file())
        data = dict(schema=1, entries=[dict(i, version='1.2.3', level='26.08', sha256='0'*64) for i in items])
        compose.check_host(data, '26.08')
        with self.assertRaisesRegex(ValueError, 'level'):
            compose.check_host(data, '25.08')
        data['entries'][0]['binaries'] = ['other']
        with self.assertRaisesRegex(ValueError, 'curated'):
            compose.check_host(data, '26.08')

    def test_test_media_must_match_signed_listing_and_pins(self):
        web = self.root / 'web'
        web.mkdir()
        (self.root / 'arch').write_text('x86_64\n')
        (self.root / 'endpoint').write_text('https://example.org/\n')
        digest = hashlib.sha256(b'image').hexdigest()
        items = [dict(item, version='1.0', level='26.08', sha256=digest) for item in compose.entries()]
        (self.root / 'pins.json').write_text(json.dumps(dict(schema=1, entries=items)))
        listing = ''
        for item in items:
            raw = web / f"{item['id']}_1.0.raw"
            raw.write_bytes(b'image')
            listing += f'{digest} *{raw.name}\n'
        sums = web / 'SHA256SUMS'
        sums.write_text(listing)
        with patch.object(check.subprocess, 'run') as verify:
            check.check_media(self.root)
            self.assertEqual(verify.call_args.args[0][0], 'gpgv')
            self.assertTrue(verify.call_args.kwargs['check'])
            sums.write_text('')
            with self.assertRaisesRegex(ValueError, 'listing'):
                check.check_media(self.root)
            sums.write_text(listing)
            raw.write_bytes(b'corrupt')
            with self.assertRaisesRegex(ValueError, 'pin'):
                check.check_media(self.root)

    def test_dormant_network_services_only(self):
        for name in ['nebula', 'netbird']:
            service = (SOURCE / f'{name}.service').read_text()
            self.assertIn(f'ExecStart=/usr/bin/{name} ', service)
            self.assertNotIn('[Install]', service)
            self.assertNotIn('netbird up', service)

    def test_checkout_derives_version_and_level(self):
        self.payload()
        builder.checkout([self.item], self.root)
        self.assertEqual((self.item['version'], self.item['level']), ('1.2.3', '26.08'))
        self.assertEqual(self.run.call_args.args[-1], 'sysext/example.bst')

    def test_reject_missing_manager_reload(self):
        self.payload(reload=False)
        with self.assertRaisesRegex(ValueError, 'identity'):
            builder.checkout([self.item], self.root)

    def test_reject_restrictive_directory_and_unexpected_link(self):
        tree = self.payload()
        (tree / 'usr').chmod(0o700)
        with self.assertRaisesRegex(ValueError, 'Unsafe directory'):
            builder.checkout([self.item], self.root)
        (tree / 'usr').chmod(0o755)
        (tree / 'usr/bin/tool').symlink_to('/elsewhere')
        with self.assertRaisesRegex(ValueError, 'Unsafe file'):
            builder.checkout([self.item], self.root)

    def test_refuse_existing_output_or_bad_endpoint_before_build(self):
        builder.OUTPUT.mkdir()
        with self.assertRaisesRegex(ValueError, 'aside'):
            builder.build('https://example.org/')
        with self.assertRaisesRegex(ValueError, 'HTTPS'):
            builder.build('http://example.org/')
        self.run.assert_not_called()

    def test_signing_failure_cleans_private_directory_and_partial_output(self):
        private = []

        def fail(items, work, output, keys):
            private.append(keys)
            self.assertFalse(keys.is_relative_to(builder.ROOT))
            (keys / 'fixture').touch()
            (output / 'incomplete').touch()
            raise ValueError('signing failed')

        self.addCleanup(os.umask, os.umask(0o022))
        with patch.object(builder, 'checkout'), patch.object(builder, 'sign', side_effect=fail), \
                self.assertRaisesRegex(ValueError, 'signing failed'):
            builder.build('https://example.org/')
        self.assertFalse(private[0].exists())
        self.assertEqual(list(self.root.iterdir()), [])

    def test_bad_id_never_reaches_buildstream(self):
        with patch.object(Path, 'read_bytes', return_value=json.dumps([self.item | {'id': '../bad'}]).encode()), \
                self.assertRaisesRegex(ValueError, 'ID'):
            compose.entries()
        self.run.assert_not_called()


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.entry = dict(id='example', name='Example', version='1.2.3', level='26.08',
                          sha256=hashlib.sha256(b'fixture').hexdigest(), binaries=['example'])
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        for name in ('STATE', 'RELEASES', 'BINDIR', 'LINKS'):
            directory = self.base / name
            directory.mkdir()
            self.enterContext(patch.object(catalog, name, directory))
        self.item = catalog.Selection(self.entry)
        self.item.directory.mkdir(parents=True)
        self.item.wanted.parent.mkdir()
        self.run_command = self.enterContext(patch.object(catalog, 'run'))
        self.enterContext(patch.object(catalog, 'secure_dir'))

    def test_render_component(self):
        files = compose.render(dict(schema=1, entries=[self.entry]), 'https://example.org/x86_64/')
        transfer = files['sysupdate.dakota-example.d/50-example.transfer']
        self.assertIn('Verify=yes\n', transfer)
        self.assertIn('Path=/var/lib/dakota-catalog/cache/example/26.08/\n', transfer)
        self.assertNotIn('CurrentSymlink=', transfer)

    def test_closed_fields(self):
        for change in [dict(id='../x'), dict(id='-option'), dict(version='latest'), dict(level='..'),
                       dict(binaries=['/usr/bin/x']), dict(binaries=[]), dict(binaries=['x', 'x']), dict(sha256='a'),
                       dict(command='exec'), dict(url='https://example.org/')]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                catalog.validate(self.entry | change)
        for endpoint in ['http://example.org/', 'https://example.org/\nVerify=no/', 'file:///',
                         'https://example.org/%v/', 'https://user@example.org/']:
            with self.subTest(endpoint=endpoint), self.assertRaises(ValueError):
                compose.render(dict(schema=1, entries=[self.entry]), endpoint)

    def test_siblings_must_not_overlap(self):
        with self.assertRaises(ValueError):
            compose.render(dict(schema=1, entries=[self.entry, self.entry | dict(id='other')]),
                           'https://example.org/')

    def test_mixed_levels_rejected(self):
        other = self.entry | dict(id='other', binaries=['other'], level='25.08')
        with self.assertRaisesRegex(ValueError, 'Mixed SDK'):
            compose.render(dict(schema=1, entries=[self.entry, other]), 'https://example.org/')

    def test_built_in_cannot_be_replaced(self):
        self.item.binaries[0].touch()
        self.assertEqual(self.item.state(), 'built-in')
        with self.assertRaises(ValueError):
            self.item.apply(True)
        self.run_command.assert_not_called()

    def test_no_download_during_boot(self):
        self.item.apply(True, seen=set())
        self.item.wanted.touch()
        self.assertEqual(self.item.state(), 'unavailable')
        with patch.object(catalog, 'owned'), self.assertRaises(FileNotFoundError):
            self.item.apply(True, seen=set())
        self.run_command.assert_not_called()
        self.assertFalse(self.item.link.is_symlink())
        self.assertTrue(self.item.wanted.exists())

    def test_bad_digest_never_mounted(self):
        self.item.image.write_bytes(b'corrupt')
        with patch.object(catalog, 'owned'), self.assertRaisesRegex(ValueError, 'Unexpected image'):
            self.item.apply(True)
        self.run_command.assert_not_called()
        self.assertFalse(self.item.wanted.exists())

    def test_busy_preserves_intent(self):
        self.item.wanted.touch()
        with patch.object(self.item, 'busy', return_value=True), self.assertRaises(ValueError):
            self.item.apply(False)
        self.assertTrue(self.item.wanted.exists())
        self.run_command.assert_not_called()

    def test_failed_merge_rolls_back_selection(self):
        with patch.object(self.item, 'fetch'), self.assertRaisesRegex(ValueError, 'not merged'):
            self.item.apply(True)
        self.assertFalse(self.item.link.is_symlink())
        self.assertFalse(self.item.wanted.exists())
        self.assertEqual(self.run_command.call_count, 2)

    def test_remove_disabled_revision_only(self):
        self.item.image.write_bytes(b'fixture')
        previous = self.item.directory / 'example_1.0.0.raw'
        previous.touch()
        self.item.wanted.touch()
        with self.assertRaisesRegex(ValueError, 'Disable'):
            self.item.remove()
        self.item.wanted.unlink()
        with patch.object(catalog, 'owned'), patch.object(self.item, 'busy', return_value=False):
            self.run_command.side_effect = ValueError('still mounted')
            with self.assertRaisesRegex(ValueError, 'still mounted'):
                self.item.remove()
            self.assertTrue(self.item.image.exists())
            self.run_command.side_effect = None
            self.item.remove()
        self.assertTrue(previous.exists())
        self.assertFalse(self.item.image.exists())

    def test_partial_retry_scoped_to_exact_revision(self):
        partial = self.item.directory / ('.sysupdate.partial.' + self.item.image.name)
        other = self.item.directory / '.sysupdate.partial.example_1.0.0.raw'
        partial.touch()
        other.touch()
        with patch.object(catalog, 'owned'), patch.object(self.item, 'verify'):
            self.item.fetch()
        self.assertTrue(other.exists())
        self.assertFalse(partial.exists())
        self.run_command.assert_called_once_with('/usr/lib/systemd/systemd-sysupdate',
                                                 '--component=dakota-example', '--verify=yes',
                                                 '--cleanup=no', 'update', '1.2.3')

    def test_unmanaged_symlink_is_not_ours(self):
        self.item.link.symlink_to('/elsewhere')
        with self.assertRaisesRegex(ValueError, 'Unmanaged'):
            self.item.apply(True)
        self.assertEqual(self.item.link.readlink(), Path('/elsewhere'))
        self.run_command.assert_not_called()
