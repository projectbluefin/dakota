"""Graphics build inputs, with small synthetic trees and no host mounts."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts.test_sysext_catalog import builder, module


graphics = module('graphics')
with patch.dict(sys.modules, build=builder):
    exporter = module('export_graphics')


class GraphicsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.host = self.root / 'host'
        self.boot = self.root / 'boot'
        self.modules = self.root / 'modules'
        self.native = self.root / 'native'
        self.kernel = self.native / 'usr/lib/modules/1.2.3-ogc2'

    def stub_modules(self):
        for name in graphics.MODULES:
            graphics.write(self.kernel / f'kernel/drivers/video/{name}.ko.zst', 'data')
        rows = [f'kernel/drivers/video/{name}.ko.zst:' for name in graphics.MODULES]
        graphics.write(self.kernel / 'modules.dep', '\n'.join(rows))

    def test_wrong_vermagic_and_missing_index_entry(self):
        self.stub_modules()
        with patch.object(graphics.subprocess, 'check_output', return_value='1.2.3-ogc1 smp'), \
                self.assertRaisesRegex(ValueError, 'ABI'):
            graphics.split_kernel(self.native, self.modules, self.boot)
        (self.kernel / 'modules.dep').write_text('')
        with patch.object(graphics.subprocess, 'check_output', return_value='1.2.3-ogc2 smp'), \
                self.assertRaisesRegex(ValueError, 'depmod'):
            graphics.split_kernel(self.native, self.modules, self.boot)
        self.assertFalse(self.modules.exists())

    def test_all_modules_required(self):
        self.stub_modules()
        (self.kernel / 'kernel/drivers/video/nvidia-uvm.ko.zst').unlink()
        with self.assertRaisesRegex(ValueError, 'module set'):
            graphics.split_kernel(self.native, self.modules, self.boot)

    def test_links_separate_boot_and_host_without_payloads(self):
        ko = Path('usr/lib/modules/1.2/kernel/drivers/video/nvidia.ko.zst')
        fw = Path('usr/lib/firmware/nvidia/1/gsp.bin')
        release = Path('usr/lib/extension-release.d/extension-release.modules')
        for path in (ko, fw, release):
            graphics.write(self.modules / path, 'data')
        graphics.links(self.modules, self.host, self.boot)
        self.assertEqual((self.boot / ko).readlink(), Path('/run/bootc/images/modules') / ko)
        self.assertEqual((self.host / fw).readlink(), Path('/run/bootc/images/modules') / fw)
        self.assertFalse(os.path.lexists(self.host / ko))
        self.assertFalse(os.path.lexists(self.host / release))

    def test_links_must_resolve_in_payload(self):
        path = self.modules / 'usr/lib/link'
        path.parent.mkdir(parents=True)
        (self.modules / 'outside').touch()
        for target in ('/etc/passwd', '../../outside', 'missing', 'link'):
            with self.subTest(target=target), self.assertRaises((ValueError, OSError, RuntimeError)):
                path.symlink_to(target)
                graphics.links(self.modules, self.host, self.boot)
            path.unlink()

    def test_shared_runtime_includes_link_destinations_and_permissions(self):
        for kernel, abi in [('standard', '1.2.3'), ('ogc', '1.2.3-ogc2')]:
            root = self.root / kernel
            for part in ('modules', 'boot'):
                (root / part / 'usr/lib/modules' / abi).mkdir(parents=True)
            graphics.write(root / 'modules/usr/lib/kernel-abi', abi + '\n')
            (root / 'host').mkdir()
            graphics.write(root / 'runtime/lib.so.1', 'same')
            (root / 'runtime/lib.so').symlink_to('lib.so.1')
        self.assertEqual(exporter.describe(self.root)['ogc']['kernel'], '1.2.3-ogc2')
        link = self.root / 'ogc/runtime/lib.so'
        link.unlink()
        link.symlink_to('lib.so.2')
        with self.assertRaisesRegex(ValueError, 'different NVIDIA runtimes'):
            exporter.describe(self.root)
        link.unlink()
        link.symlink_to('lib.so.1')
        link.chmod(0o755)
        with self.assertRaisesRegex(ValueError, 'different NVIDIA runtimes'):
            exporter.describe(self.root)

    def test_export_preserves_existing_inputs(self):
        with patch.object(exporter, 'OUTPUT', self.root), patch.object(exporter, 'run') as run, \
                self.assertRaisesRegex(ValueError, 'aside'):
            exporter.export()
        run.assert_not_called()
