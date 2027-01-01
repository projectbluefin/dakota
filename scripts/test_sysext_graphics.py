"""Graphics build inputs, with small synthetic trees and no host mounts."""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import patch

from scripts.test_sysext_catalog import builder, module


graphics = module('graphics')
exporter = module('export_graphics')
with patch.dict(sys.modules, build=builder, export_graphics=exporter):
    profile = module('graphics_profile')
    signer = module('sign_graphics')


class GraphicsTests(unittest.TestCase):
    def test_supported_devices_are_the_current_open_driver_only(self):
        chips = [dict(devid='0x2488', name='current', features=['kernelopen', 'runtimepm']),
                 dict(devid='0x2488', subdevid='0x1234', name='same card, another vendor', features=['kernelopen']),
                 dict(devid='0x1F82', name='upper case', features=['kernelopen']),
                 dict(devid='0x1B80', name='moved to a legacy branch', legacybranch='580.xx', features=['kernelopen']),
                 dict(devid='0x0FC6', name='closed modules only', features=['runtimepm'])]
        self.assertEqual(graphics.supported_devices(chips), '10de:1f82\n10de:2488\n')
        for invalid in ([], chips[3:], [dict(devid='2488', name='no prefix', features=['kernelopen'])]):
            with self.assertRaisesRegex(ValueError, 'Invalid list of supported NVIDIA devices'):
                graphics.supported_devices(invalid)
        root = Path(__file__).parent.parent
        driver = (root / 'elements/bluefin-nvidia/nvidia-drivers.bst').read_text()
        self.assertIn('"%{install-root}%{datadir}/nvidia/supported-gpus.json"', driver)
        self.assertEqual(graphics.SUPPORTED, 'usr/share/nvidia/supported-gpus.json')
        # A release limits the profile to real hardware. A disposable VM, which
        # selects it with synthetic PCI attributes, must not.
        element = (root / 'elements/sysext/graphics-profile.bst').read_text()
        self.assertIn("      endpoint-arg: endpoint\n      hardware-condition: required\n", element)
        self.assertIn("  endpoint-arg: ''\n", element)
        self.assertIn("  hardware-condition: none\n", element)
        self.assertIn(f"devices='%{{install-root}}/host/{graphics.DEVICES}'", element)
        self.assertIn('install -Dm644 "$devices" initrd/usr/lib/dakota-graphics.devices', element)
        sprout = (root / 'files/live-iso/initrd/sprout').read_text()
        self.assertIn('supported=/usr/lib/dakota-graphics.devices', sprout)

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
        with patch.object(exporter, 'OUTPUT', self.root), self.assertRaisesRegex(ValueError, 'aside'):
            exporter.export()

    def test_runtime_configuration_only_comes_from_matching_mounts(self):
        for directory, name, source in [('modprobe.d', 'nvidia.conf', 'modules'),
                                         ('modules-load.d', 'nvidia.conf', 'modules'),
                                         ('systemd/system', 'nvidia-powerd.service', 'runtime')]:
            file = self.host / 'usr/lib' / directory / name
            file.parent.mkdir(parents=True)
            target = f'/run/bootc/images/{source}/usr/lib/{directory}/{name}'
            file.symlink_to(target)
            self.assertEqual(profile.runtime_config(self.host), f'C /run/{directory}/{name} - - - - {target}\n')
            self.assertFalse(os.path.lexists(file))
        file.symlink_to('/etc/other')
        with self.assertRaisesRegex(ValueError, 'Unexpected graphics configuration'):
            profile.runtime_config(self.host)

    def test_catalog_and_graphics_use_separate_identities(self):
        items = [dict(id='example', version='1.2')]
        pin = {'sha256': 'a'*64, 'size': 12345}
        with patch.object(builder, 'sign_images', return_value={'example_1.2.raw': pin}) as sign:
            builder.sign(items, self.root, self.root, self.root)
        self.assertEqual(items[0]['sha256'], 'a'*64)
        self.assertEqual(items[0]['size'], 12345)
        self.assertEqual(sign.call_args.kwargs['certificate'], 'catalog.crt')
        (self.root / 'trees.json').write_text('{}')
        with patch.object(signer, 'OUTPUT', self.root / 'signed'), patch.object(signer, 'TREES', self.root), \
                patch.object(signer, 'ROOT', self.root), patch.object(signer, 'check_trees'), \
                patch.object(signer, 'check'), patch.object(signer, 'sign_images', return_value={}) as issue, \
                patch.object(signer.os, 'getuid', return_value=1000), \
                patch.object(signer.platform, 'machine', return_value='x86_64'):
            signer.sign()
            with self.assertRaisesRegex(ValueError, 'aside'):
                signer.sign()
        issue.assert_called_once()
        self.assertNotEqual(sign.call_args.kwargs['identity'], issue.call_args.kwargs['identity'])
        self.assertEqual(issue.call_args.kwargs['certificate'], 'graphics.crt')
        self.assertEqual(set(issue.call_args.args[0]), {'standard.raw', 'ogc.raw', 'runtime.raw'})
        private = issue.call_args.args[2]
        self.assertFalse(private.is_relative_to(self.root) or private.exists())

    def test_graphics_profile_matches_abi_and_fixed_loopback_objects(self):
        (self.boot / 'usr/lib/modules/1.2-ogc2').mkdir(parents=True)
        self.host.mkdir()
        trees = dict(boot=exporter.fingerprint(self.boot), host=exporter.fingerprint(self.host), kernel='1.2-ogc2')
        pins = {'ogc.raw': dict(size=42, sha256='a'*64), 'runtime.raw': dict(size=43, sha256='b'*64)}
        manifest = dict(trees=dict(ogc=trees, standard=trees), pins=pins)
        parsed = tomllib.loads(profile.render(self.root, 'ogc', manifest))
        self.assertEqual(parsed['modules'], pins['ogc.raw'] | dict(url='https://127.0.0.1:5188/graphics/ogc.raw'))
        self.assertEqual(parsed['runtime']['sha256'], 'b'*64)
        with self.assertRaisesRegex(ValueError, 'ABI'):
            profile.render(self.root, 'standard', manifest)
        for size in [0, True, '1']:
            pins['ogc.raw']['size'] = size
            with self.assertRaisesRegex(ValueError, 'Invalid pin'):
                profile.render(self.root, 'ogc', manifest)
        (self.host / 'unreviewed').touch()
        with self.assertRaisesRegex(ValueError, 'generation'):
            profile.render(self.root, 'ogc', manifest)

    def test_graphics_check_rejects_changed_files_and_listing(self):
        web = self.root / 'web'
        web.mkdir()
        pins = {}
        for name in ('runtime.raw', 'standard.raw', 'ogc.raw'):
            content = name.encode()
            (web / name).write_bytes(content)
            pins[name] = dict(sha256=hashlib.sha256(content).hexdigest(), size=len(content))
        (self.root / 'graphics.json').write_text(json.dumps(dict(pins=pins, trees={})))
        sums = web / 'SHA256SUMS'
        listing = ''.join(f"{entry['sha256']} *{name}\n" for name, entry in pins.items())
        sums.write_text(listing)
        with patch.object(signer, 'check_trees'), patch.object(signer, 'run') as run:
            signer.check(self.root)
            self.assertEqual(run.call_args_list[0].args[:3], ('gpgv', '--keyring', self.root / 'graphics.gpg'))
            sums.write_text(listing + 'unexpected\n')
            with self.assertRaisesRegex(ValueError, 'listing'):
                signer.check(self.root)
            (web / 'standard.raw').write_bytes(b'damage')
            with self.assertRaisesRegex(ValueError, 'Wrong graphics image'):
                signer.check(self.root)
            (web / 'standard.raw').unlink()
            (web / 'standard.raw').symlink_to('ogc.raw')
            with self.assertRaisesRegex(ValueError, 'Missing graphics image'):
                signer.check(self.root)
