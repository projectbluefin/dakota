"""Host-independent catalog checks. Never mount images or call the live helper."""
import hashlib
import importlib.util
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
                       dict(binaries=['/usr/bin/x']), dict(binaries=[]), dict(sha256='a'),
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
