"""Host-independent catalog checks. Never mount images or call the live helper."""
import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import subprocess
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

    def test_full_catalog_is_separate_from_arm_clients(self):
        self.assertEqual({i['id'] for i in compose.entries()}, {
            'gaming', 'virtualization', 'docker', 'developer-tools', 'amd-rocm', 'intel-oneapi',
            'nvidia-container', 'cuda-development', 'nvidia-dgx', 'machine-learning',
            'tailscale', 'netbird', 'nebula', 'network-management', 'syncthing',
        })
        with patch.object(catalog.platform, 'machine', return_value='aarch64'):
            self.assertEqual({i['id'] for i in compose.entries()}, {'netbird', 'nebula', 'syncthing'})

    def test_gaming_requires_session_overlays_and_native_preinstalls_but_no_privileged_files(self):
        gaming = next(i for i in compose.entries() if i['id'] == 'gaming')
        self.assertLessEqual({'steam', 'gamescope', 'gamescope-session-plus', 'steamos-session-select',
                              'mangohud'}, set(gaming['binaries']))
        required = set(catalog.EXTRA['gaming'])
        self.assertEqual({Path(p).name for p in required if p.endswith('.preinstall')},
                         {p.name for p in (SOURCE.parent / 'oci/gaming-flatpak/preinstall.d').glob('*.preinstall')})
        tree = self.root / 'gaming'
        binaries = {'usr/bin/' + name for name in gaming['binaries']}
        for rel in required | binaries | {'usr/lib/extension-release.d/extension-release.gaming'}:
            path = tree / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
            path.chmod(0o755 if rel in binaries or rel in catalog.GAMING_EXECUTABLES else 0o644)
        (tree / 'usr/lib/extension-release.d/extension-release.gaming').write_text(
            'ID=bluefin-dakota\nSYSEXT_LEVEL=26.08\nSYSEXT_ID=gaming\nSYSEXT_VERSION_ID=1.2\nARCHITECTURE=x86-64\n')
        for directory in tree.rglob('*'):
            if directory.is_dir():
                directory.chmod(0o755)
        builder.inspect_trees([gaming], self.root)
        for rel in ['usr/share/wayland-sessions/gamescope-session-steam.desktop', 'usr/libexec/os-session-select',
                    'usr/lib/systemd/user/gamescope-session-plus@.service',
                    'usr/lib/mangohud/lib32/libMangoHud.so', f'{catalog.LIB64}/vkbasalt/libvkbasalt.so']:
            path = tree / rel
            with self.subTest(missing=rel), self.assertRaisesRegex(ValueError, 'Missing extension files'):
                path.rename(self.root / 'removed')
                builder.inspect_trees([gaming], self.root)
            (self.root / 'removed').rename(path)
        for rel in ['usr/lib/systemd/system/gaming.service', 'usr/lib/udev/rules.d/60-steam-input.rules',
                    'usr/share/polkit-1/actions/org.chimeraos.update.policy', 'usr/libexec/dakota-session-switch']:
            with self.subTest(extra=rel), self.assertRaises(ValueError):
                path = tree / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
                builder.inspect_trees([gaming], self.root)
            path.unlink()
            while not any(path.parent.iterdir()):
                path = path.parent
                path.rmdir()

    def test_docker_and_developer_tools_leave_their_units_to_the_host(self):
        for name in ('docker', 'developer-tools'):
            entry = next(i for i in compose.entries() if i['id'] == name)
            tree = self.root / name
            marker = f'usr/lib/extension-release.d/extension-release.{name}'
            for rel in (*catalog.EXTRA[name], *('usr/bin/' + b for b in entry['binaries']), marker):
                path = tree / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
                path.chmod(0o644 if rel == marker else 0o755)
            (tree / marker).write_text(f'ID=bluefin-dakota\nSYSEXT_LEVEL=26.08\nSYSEXT_ID={name}\n'
                                       'SYSEXT_VERSION_ID=1.0\nARCHITECTURE=x86-64\n')
            for directory in tree.rglob('*'):
                if directory.is_dir():
                    directory.chmod(0o755)
            if name == 'developer-tools':
                (tree / 'usr/bin/ptiptop').unlink()
                (tree / 'usr/bin/ptiptop').symlink_to('tiptop')
            builder.inspect_trees([entry], self.root)
            for rel in catalog.EXTRA[name]:
                with self.subTest(missing=rel), self.assertRaisesRegex(ValueError, 'Missing extension files'):
                    (tree / rel).rename(self.root / 'removed')
                    builder.inspect_trees([entry], self.root)
                (self.root / 'removed').rename(tree / rel)
            unit = tree / f'usr/lib/systemd/system/{name}.service'
            unit.parent.mkdir(parents=True)
            unit.touch(mode=0o644)
            with self.assertRaises(ValueError):
                builder.inspect_trees([entry], self.root)
            units = {'docker': ['docker.socket', 'docker.service', 'containerd.service']}.get(name, [])
            for file in units:
                text = (SOURCE.parent / 'docker' / file).read_text()
                self.assertIn(f'ConditionPathIsSymbolicLink=/run/extensions/{name}.raw\n', text)
                self.assertIn(f'extension-release.d/extension-release.{name}\n', text)

    def test_toolkit_version_matches_native_build(self):
        elements = SOURCE.parents[1] / 'elements'
        toolkit = (elements / 'bluefin-nvidia/nvidia-container-toolkit.bst').read_text()
        package = (elements / 'sysext/nvidia-container.bst').read_text()
        version = toolkit.split('ref: v', 1)[1].split('-0-g', 1)[0]
        self.assertRegex(package, rf"extension-version: '{re.escape(version)}(?:\.[0-9]+)?'")
        self.assertIn("extension-version: '1.20.3.1'", package)

    def test_schema1_wire_format_omits_requires(self):
        raw_entries = compose.entries()
        for item in raw_entries:
            self.assertEqual(set(item), {'id', 'name', 'binaries'})
        digest = hashlib.sha256(b'image').hexdigest()
        data = dict(schema=1, entries=[
            dict(item, version='1.0', level='26.08', sha256=digest, size=5)
            for item in raw_entries
        ])
        rendered = compose.render(data, 'https://projectbluefin.dev/sysext-test/' + 'a' * 40 + '-1-1/catalog/')
        for name in ('dakota-catalog/catalog.json', 'dakota-catalog/prefetch.json'):
            payload = json.loads(rendered[name])
            for entry in payload['entries']:
                self.assertEqual(set(entry), {'id', 'name', 'level', 'version', 'sha256', 'binaries', 'size'})
                self.assertNotIn('requires', entry)
            self.assertNotIn('requires', payload)
        # What older managers reject goes only where they do not look.
        downloads = json.loads(rendered['dakota-catalog/downloads.json'])
        self.assertEqual(downloads.pop('requires'), {name: list(needs) for name, needs in catalog.REQUIRES.items()})
        self.assertEqual(downloads, payload)

    def test_requires_validation_and_dag_helpers(self):
        items = {
            'nvidia-container': dict(id='nvidia-container', name='CTK', version='1.0', level='26.08',
                                     sha256='0'*64, binaries=['nvidia-ctk']),
            'cuda-development': dict(id='cuda-development', name='CUDA', version='1.0', level='26.08',
                                sha256='0'*64, binaries=['nvcc']),
            'nvidia-dgx': dict(id='nvidia-dgx', name='DGX', version='1.0', level='26.08',
                               sha256='0'*64, binaries=['dcgmi']),
        }
        for entry in items.values():
            catalog.validate(entry)
        with self.assertRaisesRegex(ValueError, 'Invalid catalog fields'):
            catalog.validate(dict(items['nvidia-dgx'], requires=['cuda-development']))
        catalog.validate_graph(items)
        self.assertEqual(catalog.dependency_order(items, 'nvidia-dgx'),
                         ['nvidia-container', 'cuda-development', 'nvidia-dgx'])
        self.assertEqual(catalog.dependents(items, 'cuda-development'), ['nvidia-dgx'])
        self.assertEqual(catalog.dependents(items, 'nvidia-container'), ['nvidia-dgx'])
        # Missing dependency rejected
        bad = {'nvidia-dgx': items['nvidia-dgx']}
        with self.assertRaisesRegex(ValueError, 'Unknown catalog dependency'):
            catalog.validate_graph(bad)
        # Self dependency rejected
        with self.assertRaisesRegex(ValueError, 'Invalid catalog requires'):
            catalog.validate_graph(items, requires={'cuda-development': ('cuda-development',)})
        # Cycle rejected
        cyclic = {
            'alpha': dict(id='alpha', name='A', binaries=['a']),
            'beta': dict(id='beta', name='B', binaries=['b']),
        }
        with self.assertRaisesRegex(ValueError, 'Cyclic catalog dependency'):
            catalog.validate_graph(cyclic, requires={'alpha': ('beta',), 'beta': ('alpha',)})
        # describe() exposes requires when present in REQUIRES
        with patch.object(catalog.Selection, 'state', return_value='absent'):
            row = catalog.Selection(items['nvidia-dgx']).describe()
            self.assertEqual(row['requires'], ['nvidia-container', 'cuda-development'])
            row_base = catalog.Selection(items['cuda-development']).describe()
            self.assertNotIn('requires', row_base)

    def test_requires_enforced_on_enable_disable_and_prepare(self):
        cat = {
            'nvidia-container': dict(id='nvidia-container', name='CTK', version='1.0', level='26.08',
                                     sha256='0'*64, binaries=['nvidia-ctk']),
            'cuda-development': dict(id='cuda-development', name='CUDA', version='1.0', level='26.08',
                                sha256='0'*64, binaries=['nvcc']),
            'nvidia-dgx': dict(id='nvidia-dgx', name='DGX', version='1.0', level='26.08',
                               sha256='0'*64, binaries=['dcgmi']),
        }
        applied = []

        def fake_apply(self, enable, seen=None):
            applied.append((self.name, enable))

        @contextlib.contextmanager
        def noop_lock():
            yield

        with patch.object(catalog, 'load', return_value=cat), \
             patch.object(catalog, 'exclusive', noop_lock), \
             patch.object(catalog.os.path, 'lexists', return_value=True), \
             patch.object(catalog.Selection, 'state', return_value='absent'), \
             patch.object(catalog.Selection, 'check'), \
             patch.object(catalog.Selection, 'download'), \
             patch.object(catalog.Selection, 'apply', fake_apply):
            catalog.main(['enable', 'nvidia-dgx'])
        self.assertEqual(applied, [('nvidia-container', True), ('cuda-development', True), ('nvidia-dgx', True)])

        # Disabling a prerequisite while nvidia-dgx is active must fail
        def active_state(self):
            return 'active'

        with patch.object(catalog, 'load', return_value=cat), \
             patch.object(catalog, 'exclusive', noop_lock), \
             patch.object(catalog.os.path, 'lexists', return_value=True), \
             patch.object(catalog.Selection, 'state', active_state):
            with self.assertRaisesRegex(ValueError, 'Turn off DGX before CUDA'):
                catalog.main(['disable', 'cuda-development'])
            with self.assertRaisesRegex(ValueError, 'Turn off DGX before CTK'):
                catalog.main(['disable', 'nvidia-container'])

        # Disabling nvidia-dgx itself succeeds and leaves prerequisites untouched
        applied.clear()
        with patch.object(catalog, 'load', return_value=cat), \
             patch.object(catalog, 'exclusive', noop_lock), \
             patch.object(catalog.os.path, 'lexists', return_value=True), \
             patch.object(catalog.Selection, 'state', active_state), \
             patch.object(catalog.Selection, 'apply', fake_apply):
            catalog.main(['disable', 'nvidia-dgx'])
        self.assertEqual(applied, [('nvidia-dgx', False)])

        # prepare skips dependent when a prerequisite failed
        prepared = []

        def partial_prepare(self, enable, seen=None):
            if self.name == 'cuda-development':
                raise ValueError('corrupt cache')
            prepared.append(self.name)

        with patch.object(catalog, 'load', return_value=cat), \
             patch.object(catalog, 'exclusive', noop_lock), \
             patch.object(catalog.os.path, 'lexists', return_value=True), \
             patch.object(catalog.Path, 'exists', return_value=True), \
             patch.object(catalog.Selection, 'apply', partial_prepare), \
             contextlib.redirect_stderr(io.StringIO()) as err:
            catalog.main(['prepare'])
        self.assertEqual(prepared, ['nvidia-container'])
        self.assertIn('Skipping nvidia-dgx: missing required cuda-development', err.getvalue())

        # Nothing is said at every boot about an entry that nobody asked for
        prepared.clear()
        with patch.object(catalog, 'load', return_value=cat), \
             patch.object(catalog, 'exclusive', noop_lock), \
             patch.object(catalog.os.path, 'lexists', side_effect=lambda path: 'enabled' not in str(path)), \
             patch.object(catalog.Selection, 'apply', partial_prepare), \
             contextlib.redirect_stderr(io.StringIO()) as err:
            catalog.main(['prepare'])
        self.assertEqual((prepared, err.getvalue()), ([], ''))

    def test_numa_library_belongs_to_the_host(self):
        elements = SOURCE.parents[1] / 'elements'
        self.assertIn('libnuma.so.1', (elements / 'sysext/libnuma-host.bst').read_text())
        self.assertIn('- sysext/libnuma-host.bst', (elements / 'bluefin/deps.bst').read_text())
        for name, files in catalog.EXTRA.items():
            self.assertFalse([f for f in files if 'libnuma' in f], name)

    def test_host_services_start_only_with_their_switch(self):
        files = SOURCE.parent
        for name, units in catalog.HOST_SERVICES.items():
            preset = (files / name / f'80-{name}.preset').read_text()
            host = (SOURCE.parents[1] / f'elements/sysext/{name}-host.bst').read_text()
            for unit in units:
                self.assertIn(f'disable {unit}\n', preset)
                self.assertIn('WantedBy=multi-user.target', (files / name / unit).read_text())
                self.assertIn(f'install -Dm644 {unit} ', host)
            self.assertNotRegex(preset, r'(?m)^enable\b')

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
            items[0]['size'] = 6
            (self.root / 'pins.json').write_text(json.dumps(dict(schema=1, entries=items)))
            with self.assertRaisesRegex(ValueError, 'pin'):
                check.check_media(self.root)
            items[0]['size'] = 5
            (self.root / 'pins.json').write_text(json.dumps(dict(schema=1, entries=items)))
            check.check_media(self.root)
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

    def test_vm_link_must_resolve_inside_its_own_payload(self):
        tree = self.payload(reload=False)
        (tree / 'usr/lib/systemd/system/example.service').unlink()
        (tree / 'usr/lib/systemd/system').rmdir()
        (tree / 'usr/lib/systemd').rmdir()
        marker = tree / 'usr/lib/extension-release.d/extension-release.example'
        marker.write_text(marker.read_text().replace('SYSEXT_ID=example', 'SYSEXT_ID=virtualization'))
        marker.rename(marker.with_name('extension-release.virtualization'))
        tool = tree / 'usr/libexec/virtiofsd'
        tool.parent.mkdir(mode=0o755)
        tool.parent.chmod(0o755)
        (tree / 'usr/bin/example').rename(tool)
        entry = dict(id='virtualization', name='Virtualization', level='26.08',
                     binaries=['virtiofsd'], version='1.2.3')
        link = tree / 'usr/bin/virtiofsd'
        for rel in catalog.EXTRA['virtualization']:
            path = tree / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
            path.chmod(0o755 if rel in catalog.VM_HELPERS else 0o644)
        for directory in tree.rglob('*'):
            if directory.is_dir():
                directory.chmod(0o755)
        item = catalog.Selection(entry)
        link.symlink_to('../libexec/virtiofsd')
        found = item.inspect(tree, set(), checkout=True)
        with self.assertRaisesRegex(ValueError, 'Collision'):
            item.inspect(tree, found, checkout=True)
        daemon = tree / 'usr/libexec/incus/incusd'
        daemon.chmod(0o644)
        with self.assertRaisesRegex(ValueError, 'Unsafe file'):
            item.inspect(tree, set(), checkout=True)
        daemon.chmod(0o755)
        daemon.unlink()
        with self.assertRaisesRegex(ValueError, 'Missing extension files'):
            item.inspect(tree, set(), checkout=True)
        daemon.touch(mode=0o755)
        daemon.chmod(0o755)
        for target in ('/usr/bin/sh', '../../usr/libexec/virtiofsd', '../libexec/missing', 'virtiofsd'):
            link.unlink()
            link.symlink_to(target)
            with self.subTest(target=target), self.assertRaises(ValueError):
                item.inspect(tree, set(), checkout=True)

    def test_reject_unreviewed_system_paths_and_privileged_files(self):
        tree = self.payload()
        for extra in ['usr/share/polkit-1/rules.d/50-example.rules', 'usr/lib/modules/module.ko',
                      'usr/lib/systemd/system/multi-user.target.wants/example.service']:
            with self.subTest(extra=extra):
                path = tree / extra
                path.parent.mkdir(parents=True)
                path.touch()
                with self.assertRaises(ValueError):
                    builder.checkout([self.item], self.root)
                path.unlink()
                path.parent.rmdir()
                if 'polkit' in extra:
                    path.parent.parent.rmdir()
                    path.parent.parent.parent.rmdir()
        (tree / 'usr/bin/example').chmod(0o4755)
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
        for name in ('STATE', 'RELEASES', 'BINDIR', 'LINKS', 'LIB'):
            directory = self.base / name
            directory.mkdir()
            self.enterContext(patch.object(catalog, name, directory))
        # Its presence is what separates a modular host from a native edition.
        (catalog.LIB / 'catalog.json').write_text('{}')
        self.target = 'd' * 128
        (catalog.STATE / 'deployments').mkdir()
        self.item = catalog.Selection(self.entry)
        self.item.directory.mkdir(parents=True)
        self.item.wanted.parent.mkdir()
        self.run_command = self.enterContext(patch.object(catalog, 'run'))
        self.enterContext(patch.object(catalog, 'secure_dir', lambda path: path.mkdir(parents=True, exist_ok=True)))
        self.enterContext(patch.object(catalog, 'WAITING', catalog.STATE / 'waiting.json'))

    def test_render_component(self):
        files = compose.render(dict(schema=1, entries=[self.entry]), 'https://example.org/x86_64/')
        transfer = files['sysupdate.dakota-example.d/50-example.transfer']
        self.assertIn('Verify=yes\n', transfer)
        self.assertIn('Path=/var/lib/dakota-catalog/cache/example/26.08/\n', transfer)
        self.assertNotIn('CurrentSymlink=', transfer)

    def test_closed_fields(self):
        for change in [dict(id='../x'), dict(id='-option'), dict(version='latest'), dict(level='..'),
                       dict(binaries=['/usr/bin/x']), dict(binaries=[]), dict(binaries=['x', 'x']), dict(sha256='a'),
                       dict(id='qemu_system'), dict(binaries=['../tool']), dict(binaries=['qemu system']),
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

    def test_native_clients_and_vm_tools_stay_read_only(self):
        with patch.object(catalog.platform, 'machine', return_value='x86_64'):
            entries = {entry['id']: entry for entry in compose.entries()}
        # Native virtiofsd is in libexec, not bin. A partial binary match
        # still has to protect the entire native stack, including at boot.
        for name, executable in [('virtualization', 'qemu-img'), ('tailscale', 'tailscaled'),
                                 ('developer-tools', 'nspawn'),
                                 ('syncthing', 'syncthing')]:
            with self.subTest(name=name):
                item = catalog.Selection(self.entry | entries[name])
                (catalog.BINDIR / executable).touch()
                item.wanted.touch()
                self.assertEqual(item.state(), 'built-in')
                for enable, seen in [(True, None), (False, None), (True, set())]:
                    with self.assertRaisesRegex(ValueError, 'Already supplied'):
                        item.apply(enable, seen=seen)
                self.assertFalse(item.link.is_symlink())
                self.assertTrue(item.wanted.exists())
        self.run_command.assert_not_called()

    def test_virtualization_changes_take_effect_only_at_boot(self):
        item = catalog.Selection(self.entry | dict(id='virtualization'))
        item.directory.mkdir(parents=True)
        item.image.write_bytes(b'fixture')
        with patch.object(item, 'fetch') as fetch, patch.object(item, 'verify'), patch.object(catalog, 'owned'):
            item.apply(True)
            fetch.assert_called_once()
            self.assertEqual(item.describe()['state'], 'pending-enable')
            self.assertFalse(item.link.is_symlink())
            item.apply(False)
            self.assertEqual(item.describe()['state'], 'cached')
            item.apply(True)
            item.apply(True, seen=set())
            item.release.touch()
            item.binaries[0].touch()
            self.assertEqual(item.describe()['state'], 'active')
            item.apply(False)
            self.assertEqual(item.describe()['state'], 'pending-disable')
            self.assertTrue(item.link.is_symlink())
            self.assertFalse(item.wanted.exists())
            with self.assertRaisesRegex(ValueError, 'Disable'):
                item.remove()
            item.apply(True)
            self.assertEqual(item.describe()['state'], 'active')
            self.assertTrue(item.wanted.exists())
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

    def test_reconcile_only_missing_requests_and_preserve_rollback(self):
        self.item.wanted.touch()
        old = self.item.directory / 'example_1.2.2.raw'
        old.write_bytes(b'previous')
        other = self.entry | dict(id='other', binaries=['other'])
        with patch.object(catalog, 'owned'), patch.object(catalog.Selection, 'apply', autospec=True) as apply:
            catalog.reconcile([other, self.entry])
            apply.assert_called_once()
            self.assertEqual(apply.call_args.args[0].image, self.item.image)
            self.assertTrue(apply.call_args.args[1])
            apply.reset_mock()
            self.item.binaries[0].touch()
            catalog.reconcile([self.entry])  # the OS now includes it
            self.item.release.touch()
            catalog.reconcile([self.entry])  # an unmanaged conflict
            self.item.link.symlink_to(self.item.image)
            catalog.reconcile([self.entry])  # already active
            apply.assert_not_called()
        self.assertEqual(old.read_bytes(), b'previous')
        self.assertTrue(self.item.wanted.exists())

    def test_reconcile_isolates_failure_and_retries(self):
        other = self.entry | dict(id='other', binaries=['other'])
        self.item.wanted.touch()
        catalog.Selection(other).wanted.touch()
        with patch.object(catalog, 'owned'), patch.object(catalog.Selection, 'apply', autospec=True,
                side_effect=[OSError('offline'), None, None]) as apply, patch.object(sys, 'stderr'):
            catalog.reconcile([self.entry, other])
            self.assertTrue(self.item.wanted.exists())
            catalog.reconcile([self.entry])
            self.assertEqual([c.args[0].name for c in apply.call_args_list], ['example', 'other', 'example'])

    def test_reconcile_not_a_user_or_parameterized_action(self):
        with patch.object(catalog, 'load', return_value={'example': self.entry}), \
                patch.object(catalog.os, 'geteuid', return_value=1000):
            with self.assertRaisesRegex(ValueError, 'authorization'):
                catalog.main(['reconcile'])
            with self.assertRaisesRegex(ValueError, 'Unknown request'):
                catalog.main(['reconcile', 'example'])
        self.run_command.assert_not_called()

    def test_recovery_boot_skips_automatic_merges(self):
        self.addCleanup(os.umask, os.umask(0o022))
        with patch.object(catalog, 'load', return_value={'example': self.entry}), \
                patch.object(catalog.os, 'geteuid', return_value=0), \
                patch.object(Path, 'read_text', return_value='quiet systemd.sysext=0 splash'), \
                patch.object(catalog, 'reconcile') as retry:
            catalog.main(['reconcile'])
        retry.assert_not_called()
        self.run_command.assert_not_called()

    def candidate(self):
        endpoint = 'https://projectbluefin.dev/sysext-test/' + 'f'*40 + '-42-1/catalog/'
        data = dict(schema=1, entries=[self.entry | dict(version='1.2.4', size=7)])
        return json.loads(compose.render(data, endpoint)['dakota-catalog/downloads.json'])

    def test_prefetch_only_requests_incoming_pin_and_never_refreshes(self):
        plan = self.candidate()
        incoming = catalog.Selection(plan['entries'][0])
        current = {'example': self.entry}
        self.item.image.write_bytes(b'old')
        self.item.link.symlink_to(self.item.image)
        self.item.release.touch()
        self.item.binaries[0].touch()
        catalog.prefetch(current, plan, self.target)
        self.run_command.assert_not_called()
        self.item.wanted.touch()
        def download(*args, timeout):
            self.assertEqual(timeout, catalog.SHORTEST_LIMIT)
            self.assertEqual(args[:-1], ('/usr/lib/systemd/systemd-pull', '--direct', '--verify=signature',
                                         '--convert-qcow2=no', '--size-max=7', 'raw', plan['endpoint'] + incoming.image.name))
            args[-1].write_bytes(b'fixture')
        self.run_command.side_effect = download
        with patch.object(catalog, 'owned'), patch.object(catalog.Selection, 'verify_file') as verify:
            catalog.prefetch(current, plan, self.target)
            catalog.prefetch(current, plan, self.target)
            self.assertEqual(verify.call_count, 2)
            verify.assert_called_with(incoming.image)
        self.run_command.assert_called_once()
        self.assertEqual(self.item.link.readlink(), self.item.image)
        self.assertEqual(self.item.image.read_bytes(), b'old')
        self.assertEqual(incoming.image.read_bytes(), b'fixture')

    def test_prefetch_refuses_untrusted_inputs_and_cleans_failed_download(self):
        current = {'example': self.entry}
        plan = self.candidate()
        self.item.wanted.touch()
        for endpoint in ['https://other.invalid/', plan['endpoint'] + '../', 'file:///usr/']:
            with self.assertRaises(ValueError):
                catalog.prefetch(current, plan | dict(endpoint=endpoint), self.target)
        for size in [-1, 0, True, '7', 2**34]:
            with self.assertRaises(ValueError):
                catalog.prefetch(current, plan | dict(entries=[plan['entries'][0] | dict(size=size)]), self.target)
        self.run_command.assert_not_called()
        self.run_command.side_effect = lambda *args, **kw: args[-1].write_bytes(b'corrupt')
        with patch.object(catalog, 'owned'), patch.object(sys, 'stderr'):
            catalog.prefetch(current, plan, self.target)
        self.run_command.assert_called_once()
        self.assertEqual(list(self.item.directory.iterdir()), [])
        self.assertTrue(self.item.wanted.exists())

    def update(self, plan, now=0):
        """Ask for an update's extensions as bootc does. Returns the exit status."""
        self.addCleanup(os.umask, os.umask(0o022))
        with patch.object(catalog, 'load', return_value={'example': self.entry}), \
                patch.object(catalog, 'read_plan', return_value=plan), \
                patch.object(catalog.os, 'geteuid', return_value=0), patch.object(catalog, 'owned'), \
                patch.object(catalog.time, 'time', return_value=1_800_000_000 + now), \
                contextlib.redirect_stderr(io.StringIO()) as self.said:
            try:
                catalog.cli(['prefetch', self.target])
            except SystemExit as error:
                return 1 if isinstance(error.code, str) else error.code
        return 0

    def serve(self, contents=b'fixture'):
        """Download anything from the test server, except names in self.offline."""
        self.fetched, self.offline = [], set()
        def run(*args, timeout=None):
            if not args[0].endswith('systemd-pull'):
                return
            name = args[-1].name.split('_')[0]
            if name in self.offline:
                raise subprocess.CalledProcessError(1, 'systemd-pull')
            self.fetched.append(name)
            args[-1].write_bytes(contents)
        self.run_command.side_effect = run

    def test_update_brings_what_this_manager_does_not_know(self):
        plan = self.candidate()
        entry = plan['entries'][0]
        entry.update(binaries=['example', 'new-program'], mirrors=['registry'])
        plan['entries'].append(entry | dict(id='library', name='Library', binaries=['library']))
        plan['entries'].append(entry | dict(id='unused', name='Unused', binaries=['unused']))
        plan.update(requires={'example': ['library']}, notes='new in a later release')
        self.item.wanted.touch()
        self.serve()
        # Nothing here mounts or inspects the images: that is for the new OS.
        with patch.object(catalog.Selection, 'inspect') as inspect:
            self.assertEqual(self.update(plan), 0)
            inspect.assert_not_called()
        self.assertEqual(self.fetched, ['library', 'example'])
        self.assertFalse(catalog.WAITING.exists())
        # Its receipt stays readable for the older manager after a rollback.
        receipt = json.loads((catalog.STATE / 'deployments' / self.target).read_bytes())
        for item in receipt:
            catalog.validate(item)
        self.assertEqual(self.update(plan), 0)
        self.assertEqual(len(self.fetched), 2)

    def test_update_waits_for_a_download_but_not_for_long(self):
        plan = self.candidate()
        self.item.wanted.touch()
        self.serve()
        self.offline.add('example')
        self.assertEqual(self.update(plan), catalog.EX_TEMPFAIL)
        self.assertIn('Could not download Example. Trying again for up to 180 minutes', self.said.getvalue())
        with patch.object(catalog, 'owned'):
            self.assertIn('The next OS update is waiting for a download', self.item.describe()['summary'])
        # A newer image does not restart the clock.
        self.target = 'e' * 128
        self.assertEqual(self.update(plan, catalog.LONGEST_WAIT - 1), catalog.EX_TEMPFAIL)
        self.assertEqual(self.update(plan, catalog.LONGEST_WAIT), 0)
        self.assertIn('Updating anyway', self.said.getvalue())
        with patch.object(catalog, 'owned'):
            self.assertNotIn('waiting', self.item.describe()['summary'])
        # Nor does the next update wait again while the server is still gone.
        self.assertEqual(self.update(plan, 2 * catalog.LONGEST_WAIT), 0)
        self.offline.clear()
        self.assertEqual(self.update(plan, 3 * catalog.LONGEST_WAIT), 0)
        self.assertFalse(catalog.WAITING.exists())

    def test_update_never_waits_for_what_cannot_succeed(self):
        self.serve(b'corrupt')
        plan = self.candidate()
        self.item.wanted.touch()
        with self.subTest('wrong contents'):
            self.assertEqual(self.update(plan), 0)
        self.serve()
        self.offline.add('example')
        with self.subTest('dropped extension'):
            other = plan | dict(entries=[plan['entries'][0] | dict(id='other', binaries=['other'])])
            self.target = 'e' * 128
            self.assertEqual(self.update(other), 0)
            self.assertIn('example is not part of the next OS version', self.said.getvalue())
        self.target = 'd' * 128
        # Any status but EX_TEMPFAIL lets patched bootc go ahead.
        for name, broken in dict(schema=plan | dict(schema=2), shape=[], entries=plan | dict(entries=[1]),
                                 requires=plan | dict(requires={'example': ['missing']})).items():
            with self.subTest(name):
                try:
                    self.assertEqual(self.update(broken), 1)
                except AttributeError:
                    pass  # an unexpected crash also exits with 1
        with self.subTest('state cannot be written'), \
                patch.object(catalog, 'write_waiting', side_effect=OSError('No space left')):
            self.assertEqual(self.update(plan), 1)
        with self.subTest('clock went backwards'):
            self.assertEqual(self.update(plan), catalog.EX_TEMPFAIL)
            self.assertEqual(self.update(plan, -60), 0)

    def test_update_waits_for_a_running_change(self):
        plan = self.candidate()
        with patch.object(catalog, 'fetch_incoming', side_effect=catalog.Busy('Another change.')):
            self.assertEqual(self.update(plan), catalog.EX_TEMPFAIL)
            self.assertEqual(self.update(plan, catalog.LONGEST_WAIT), 0)

    def test_stop_waiting(self):
        plan = self.candidate()
        self.item.wanted.touch()
        self.serve()
        self.offline.add('example')
        with patch.object(catalog, 'load', return_value={'example': self.entry}), patch.object(catalog, 'owned'), \
                patch.object(catalog.os, 'geteuid', return_value=0), patch.object(sys, 'stderr'):
            with self.assertRaisesRegex(ValueError, 'No OS update is waiting'):
                catalog.main(['stop-waiting'])
            self.assertEqual(self.update(plan), catalog.EX_TEMPFAIL)
            catalog.main(['stop-waiting'])
        self.assertEqual(self.update(plan, 1), 0)

    def test_retry_repairs_soon_after_boot_and_resumes_a_waiting_update(self):
        current = {'example': self.entry}
        upgrade = ('/usr/bin/bootc', 'upgrade', '--quiet')
        self.enterContext(patch.object(catalog, 'owned'))
        self.enterContext(patch.object(sys, 'stderr'))
        self.enterContext(patch.object(catalog, 'exclusive', contextlib.nullcontext))
        uptime = self.enterContext(patch.object(catalog.time, 'monotonic', return_value=60))
        now = self.enterContext(patch.object(catalog.time, 'time', return_value=1000))
        with patch.object(catalog, 'reconcile') as reconcile:
            catalog.retry(current)  # nothing is missing
            reconcile.assert_not_called()
            self.item.wanted.touch()
            catalog.retry(current)
            reconcile.assert_called_once()
            uptime.return_value = catalog.LONGEST_WAIT  # the scheduled update job goes on from here
            catalog.retry(current)
            reconcile.assert_called_once()
        self.run_command.assert_not_called()
        catalog.write_waiting(since=1000, names=['example'], waiting=True)
        self.run_command.side_effect = subprocess.CalledProcessError(1, 'bootc')
        catalog.retry(current)  # still not ready, which is not a failed unit
        self.run_command.assert_called_once_with(*upgrade, timeout=None)
        now.return_value += 2 * catalog.LONGEST_WAIT
        catalog.retry(current)
        catalog.write_waiting(since=now.return_value, names=['example'], waiting=False)
        catalog.retry(current)
        self.run_command.assert_called_once()

    def test_virtualization_waiting_for_a_restart_is_not_downloaded_again(self):
        entry = self.entry | dict(id='virtualization', binaries=['qemu-img'])
        item = catalog.Selection(entry)
        item.wanted.touch()
        (catalog.LINKS.parent / 'dakota-virtualization-pending').touch()
        with patch.object(catalog.Selection, 'apply') as apply, patch.object(catalog, 'exclusive') as lock:
            catalog.reconcile([entry])
            catalog.retry({'virtualization': entry})
            apply.assert_not_called()
            lock.assert_not_called()

    def test_boot_turns_on_a_new_requirement(self):
        library = self.entry | dict(id='library', binaries=['library'])
        self.enterContext(patch.dict(catalog.REQUIRES, example=('library',)))
        self.enterContext(patch.object(sys, 'stderr'))
        catalog.adopt_requirements([self.entry, library])
        self.assertFalse(catalog.Selection(library).wanted.exists())
        self.item.wanted.touch()
        with patch.object(catalog.Selection, 'save_intent', side_effect=OSError('read-only')):
            catalog.adopt_requirements([self.entry, library])  # must not stop the other extensions
        catalog.adopt_requirements([self.entry, library])
        self.assertTrue(catalog.Selection(library).wanted.exists())

    def test_damaged_download_is_dropped_so_a_retry_can_work(self):
        self.item.image.write_bytes(b'damaged')
        with patch.object(catalog, 'owned'), self.assertRaisesRegex(ValueError, 'Unexpected image'):
            self.item.fetch()
        self.assertFalse(self.item.image.exists())
        self.serve()
        plan = self.candidate()
        incoming = catalog.Selection(plan['entries'][0])
        incoming.image.write_bytes(b'damaged')
        self.item.wanted.touch()
        self.assertEqual(self.update(plan), 0)
        self.assertEqual(incoming.image.read_bytes(), b'fixture')

    def test_retry_units(self):
        manager = (SOURCE.parents[1] / 'elements/sysext/manager.bst').read_text()
        self.assertIn('ln -s ../dakota-catalog-retry.timer "$units/timers.target.wants/"', manager)
        self.assertIn('ExecStart=/usr/libexec/dakota-catalog retry\n',
                      (SOURCE / 'dakota-catalog-retry.service').read_text())
        self.assertIn('OnUnitInactiveSec=15min\n', (SOURCE / 'dakota-catalog-retry.timer').read_text())

    def bridge(self, native=('example',)):
        """A native edition: no catalog, and some entries' software in the OS itself."""
        (catalog.LIB / 'catalog.json').unlink()
        plan = self.candidate()
        plan['entries'].append(plan['entries'][0] | dict(id='other', binaries=['other']))
        plan['entries'].append(plan['entries'][0] | dict(id='tailscale', binaries=['tailscale', 'tailscaled']))
        items = {entry['id']: catalog.Selection(entry) for entry in plan['entries']}
        for item in items.values():
            item.directory.mkdir(parents=True, exist_ok=True)
        (catalog.STATE / 'services').mkdir()
        for name in native:
            items[name].binaries[-1].touch()
        self.enterContext(patch.object(Path, 'read_text', return_value='quiet splash'))
        self.enterContext(patch.object(catalog, 'owned'))
        self.enterContext(patch.object(sys, 'stderr'))
        self.verify = self.enterContext(patch.object(catalog.Selection, 'verify_file'))
        self.enabled = self.enterContext(patch.object(catalog, 'unit_enabled', return_value=False))
        self.graphics = self.enterContext(patch.object(catalog, 'select_graphics'))
        return plan, items

    def test_graphics_follow_the_hardware_and_keep_an_existing_selection(self):
        pci = self.base / 'pci'
        selection = self.base / 'bootc/boot-images'
        selection.parent.mkdir()
        self.enterContext(patch.object(catalog, 'PCI', pci))
        self.enterContext(patch.object(catalog, 'GRAPHICS', selection))
        self.enterContext(patch.object(sys, 'stderr'))
        def device(name, vendor, kind):
            (pci / name).mkdir(parents=True)
            (pci / name / 'vendor').write_text(vendor + '\n')
            (pci / name / 'class').write_text(kind + '\n')
        device('0000:00:02.0', '0x8086', '0x030000')   # integrated graphics
        device('0000:01:00.1', '0x10de', '0x040300')   # NVIDIA HDMI audio only
        (pci / 'unreadable').mkdir()
        catalog.select_graphics()
        self.assertFalse(selection.exists())
        device('0000:01:00.0', '0x10DE', '0x030200')   # secondary 3D controller on a hybrid laptop
        self.assertTrue(catalog.nvidia_display())
        catalog.select_graphics()
        self.assertEqual(selection.read_text(), 'graphics\n')
        self.assertEqual(list(selection.parent.iterdir()), [selection])
        selection.write_text('custom\n')
        catalog.select_graphics()
        self.assertEqual(selection.read_text(), 'custom\n')

    def test_selected_graphics_must_drive_every_supported_card(self):
        pci = self.base / 'pci'
        devices = self.base / 'graphics.devices'
        devices.write_text('10de:1f82\n10de:2488\n')
        self.enterContext(patch.object(catalog, 'PCI', pci))
        self.enterContext(patch.object(catalog, 'DEVICES', devices))
        images = self.base / 'images'
        for name in ('modules', 'runtime'):
            (images / name / 'usr').mkdir(parents=True)
        self.enterContext(patch.object(catalog, 'IMAGES', images))
        def device(name, vendor, model, driver=None):
            path = pci / name
            path.mkdir(parents=True, exist_ok=True)
            (path / 'vendor').write_text(vendor + '\n')
            (path / 'device').write_text(model + '\n')
            (path / 'driver').unlink(missing_ok=True)
            if driver:
                (path / 'driver').symlink_to('../../../bus/pci/drivers/' + driver)
        # No listed card, such as an external one that is unplugged.
        device('0000:00:02.0', '0x8086', '0x2488', 'i915')
        device('0000:01:00.0', '0x10de', '0x1b80', 'nouveau')
        device('0000:0a:00.1', '0x10de', '0x228b', 'snd_hda_intel')
        catalog.check_graphics()
        device('0000:0a:00.0', '0x10DE', '0x2488', 'nouveau')
        with self.assertRaisesRegex(ValueError, r'not in use: 0000:0a:00\.0 \(10de:2488\) has nouveau$'):
            catalog.check_graphics()
        device('0000:0a:00.0', '0x10DE', '0x2488')
        with self.assertRaisesRegex(ValueError, 'has no driver'):
            catalog.check_graphics()
        device('0000:0a:00.0', '0x10DE', '0x2488', 'nvidia')
        catalog.check_graphics()
        # The driver has the card, but an image mounted with its private root
        # in the way leaves the desktop without the libraries.
        (images / 'runtime').chmod(0o700)
        with self.assertRaisesRegex(ValueError, f"not readable by users: {images / 'runtime'}$"):
            catalog.check_graphics()
        (images / 'runtime').chmod(0o755)
        (images / 'modules/usr').rmdir()
        with self.assertRaisesRegex(ValueError, 'not readable by users'):
            catalog.check_graphics()
        (images / 'modules/usr').mkdir()
        catalog.check_graphics()
        unit = (SOURCE / 'dakota-graphics-check.service').read_text()
        for line in ('ConditionKernelCommandLine=bootc.images=graphics\n',
                     'ConditionPathExists=/usr/lib/bootc/boot-images.d/graphics.devices\n',
                     'After=systemd-modules-load.service\n',
                     'ExecStart=/usr/libexec/dakota-catalog check-graphics\n'):
            self.assertIn(line, unit)
        self.assertIn('ln -s ../dakota-graphics-check.service "$units/multi-user.target.wants/"',
                      (SOURCE.parents[1] / 'elements/sysext/manager.bst').read_text())

    def test_native_edition_carries_only_what_it_ships_itself(self):
        plan, items = self.bridge(native=('example', 'tailscale'))
        fetched = []
        def download(*args, timeout):
            fetched.append(args[-2])
            args[-1].write_bytes(b'fixture')
        self.run_command.side_effect = download
        self.enabled.side_effect = lambda unit: unit == 'tailscaled.service'
        catalog.migrate(plan, self.target)
        self.assertEqual(fetched, [plan['endpoint'] + items[name].image.name for name in ('example', 'tailscale')])
        self.assertEqual(self.verify.call_count, 2)
        self.assertEqual({name for name, item in items.items() if item.wanted.exists()}, {'example', 'tailscale'})
        self.assertFalse(items['other'].image.exists())
        # Only a service that was enabled here is enabled there.
        self.assertTrue(items['tailscale'].carried.exists())
        self.assertFalse(items['example'].carried.exists())
        self.assertEqual(json.loads((catalog.STATE / 'deployments' / self.target).read_bytes()), plan['entries'])
        self.graphics.assert_called_once_with()
        # A retry reuses the verified downloads and changes nothing else.
        catalog.migrate(plan, self.target)
        self.assertEqual(len(fetched), 2)

    def test_native_edition_stops_the_switch_without_every_replacement(self):
        plan, items = self.bridge(native=('example', 'tailscale'))
        def download(*args, timeout):
            if 'tailscale' in args[-2]:
                raise subprocess.CalledProcessError(1, 'systemd-pull')
            args[-1].write_bytes(b'fixture')
        self.run_command.side_effect = download
        with self.assertRaises(subprocess.CalledProcessError):
            catalog.migrate(plan, self.target)
        # No partial intent, no graphics request and no claim that the candidate is prepared.
        self.graphics.assert_not_called()
        self.assertFalse(any(item.wanted.exists() for item in items.values()))
        self.assertFalse((catalog.STATE / 'deployments' / self.target).exists())
        self.verify.side_effect = ValueError('Unexpected image')
        self.run_command.side_effect = lambda *args, **kw: args[-1].write_bytes(b'corrupt')
        with self.assertRaisesRegex(ValueError, 'Unexpected image'):
            catalog.migrate(plan, self.target)
        self.assertFalse(items['tailscale'].image.exists())
        for bad in [plan | dict(endpoint='https://other.invalid/'), plan | dict(entries=[]), {}]:
            with self.assertRaises(ValueError):
                catalog.migrate(bad, self.target)
        with patch.object(Path, 'read_text', return_value='quiet systemd.sysext=0'), \
                self.assertRaisesRegex(ValueError, 'disabled'):
            catalog.migrate(plan, self.target)

    def test_native_edition_switches_until_the_modular_image_is_installed(self):
        marker = self.base / 'switched'
        receipts = catalog.STATE / 'deployments'
        slots = {}
        self.enterContext(patch.object(catalog, 'SWITCHED', marker))
        self.enterContext(patch.object(catalog, 'owned'))
        status = self.enterContext(patch.object(catalog, 'deployment_status', side_effect=lambda timeout: slots))
        def slot(digest):
            return {'composefs': {'verity': digest}}
        self.assertTrue(catalog.migration_pending())
        status.assert_not_called()
        # Marked, but power was lost before the staged image was installed.
        marker.write_text('staged\n')
        slots.update(booted=slot('b' * 128), staged=None, rollback=None)
        self.assertTrue(catalog.migration_pending())
        receipts.mkdir(exist_ok=True)
        (receipts / self.target).touch()
        slots['rollback'] = slot('c' * 128)  # an older native edition
        self.assertTrue(catalog.migration_pending())
        # Still staged in this boot.
        slots['staged'] = slot(self.target)
        self.assertFalse(catalog.migration_pending())
        self.assertEqual(marker.read_text(), 'staged\n')
        # Installed, then left again. That lasts when the slot is reused.
        slots.update(staged=None, rollback=slot(self.target))
        self.assertFalse(catalog.migration_pending())
        slots['rollback'] = slot('c' * 128)
        self.assertFalse(catalog.migration_pending())
        # Without a status there is no decision, so the unit does not switch.
        marker.write_text('staged\n')
        status.side_effect = subprocess.TimeoutExpired('bootc', 60)
        with self.assertRaises(subprocess.TimeoutExpired):
            catalog.migration_pending()
        # An earlier bootstrap's marker says nothing about why it was left.
        marker.write_text('')
        self.assertFalse(catalog.migration_pending())

    def test_display_text_covers_every_state(self):
        entry = self.entry | dict(size=1572864)
        for state in ('active', 'cached', 'absent', 'built-in', 'unavailable', 'conflict'):
            for name in ('example', 'gaming', 'virtualization'):
                with self.subTest(state=state, name=name), \
                        patch.object(catalog.Selection, 'state', return_value=state):
                    row = catalog.Selection(entry | dict(id=name)).describe(entry | dict(version='9.9'))
                    self.assertTrue(row['summary'])
                    self.assertEqual(row['changeable'], state not in ('built-in', 'conflict'))
                    self.assertEqual(row['requested'], row['state'] in ('active', 'unavailable', 'pending-enable'))
                    self.assertEqual('1.5 MiB' in row['summary'], row['changeable'])
                    self.assertEqual('After OS update: 9.9' in row['summary'], 'stagedVersion' in row)

    def test_one_unreadable_row_does_not_hide_the_others(self):
        entries = {name: self.entry | dict(id=name) for name in ('bad', 'good')}
        def state(item):
            if item.name == 'bad':
                raise PermissionError('denied')
            return 'absent'
        (self.base / 'catalog.json').touch()
        with patch.object(catalog, 'LIB', self.base), patch.object(catalog, 'load', return_value=entries), \
                patch.object(catalog, 'staged_catalog', return_value={}), \
                patch.object(catalog.Selection, 'state', state), \
                contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
            catalog.main(['list'])
        bad, good = json.loads(out.getvalue())
        self.assertEqual((bad['id'], bad['state']), ('bad', 'unknown'))
        self.assertNotIn('summary', bad)
        self.assertEqual((good['state'], good['requested'], good['changeable']), ('absent', False, True))

    def test_a_second_change_says_that_one_is_running(self):
        self.addCleanup(os.umask, os.umask(0o022))
        with patch.object(catalog.os, 'geteuid', return_value=0), patch.object(catalog, 'secure_dir'), \
                catalog.exclusive(), self.assertRaisesRegex(ValueError, 'still running'):
            with catalog.exclusive():
                self.fail('Lock not held')

    def test_native_edition_only_accepts_the_incoming_catalog(self):
        self.addCleanup(os.umask, os.umask(0o022))
        plan, _ = self.bridge()
        with patch.object(catalog.os, 'geteuid', return_value=0), patch.object(catalog, 'migrate') as migrate, \
                patch.object(catalog, 'read_plan', return_value=plan):
            for request in (['list'], ['reconcile'], ['prepare'], ['start'], ['enable', 'example'], ['prefetch', 'x']):
                with self.subTest(request=request), self.assertRaisesRegex(ValueError, 'no extension catalog'):
                    catalog.main(request)
            migrate.assert_not_called()
            catalog.main(['prefetch', self.target])
            migrate.assert_called_once_with(plan, self.target)
        with patch.object(catalog.os, 'geteuid', return_value=1000), \
                self.assertRaisesRegex(ValueError, 'authorization'):
            catalog.main(['prefetch', self.target])

    def test_enabled_extension_services_start_after_the_merge(self):
        entry = self.entry | dict(id='tailscale', binaries=['tailscale', 'tailscaled'])
        item = catalog.Selection(entry)
        item.directory.mkdir(parents=True)
        item.wanted.touch()
        with patch.object(catalog, 'unit_enabled', return_value=True) as enabled, patch.object(sys, 'stderr'):
            catalog.start_services([entry, self.entry])  # requested but not merged, and no service
            self.run_command.assert_not_called()
            item.release.touch()
            item.link.symlink_to(item.image)
            for binary in item.binaries:
                binary.touch()
            catalog.start_services([entry])
            self.run_command.assert_called_once_with('/usr/bin/systemctl', 'start', '--no-block', 'tailscaled.service')
            # The native edition had it enabled. Enable it once, the standard way.
            self.run_command.reset_mock()
            item.carried.parent.mkdir()
            item.carried.touch()
            with patch.object(catalog, 'owned'):
                catalog.start_services([entry])
            self.assertEqual([call.args[1:] for call in self.run_command.call_args_list],
                             [('add-wants', 'multi-user.target', 'tailscaled.service'),
                              ('start', '--no-block', 'tailscaled.service')])
            self.assertFalse(item.carried.exists())
            # A later "systemctl disable" is respected, and one failure is isolated.
            self.run_command.reset_mock()
            enabled.return_value = False
            catalog.start_services([entry])
            self.run_command.assert_not_called()
            enabled.side_effect = OSError('no manager')
            catalog.start_services([entry])
        item.carried.touch()
        item.save_intent(False)
        self.assertFalse(item.carried.exists())

    def test_only_staged_deployment_shows_pending_versions(self):
        plan = self.candidate()
        with self.assertRaisesRegex(ValueError, 'deployment digest'):
            catalog.prefetch({}, plan, '../other')
        catalog.prefetch({}, plan, self.target)
        with patch.object(catalog, 'owned'), patch.object(catalog, 'deployment_status') as status:
            status.return_value = {'staged': None}
            self.assertEqual(catalog.staged_catalog(), {})
            status.return_value = {'staged': {'composefs': {'verity': self.target}}}
            entry = catalog.staged_catalog()['example']
            self.assertNotIn('stagedVersion', self.item.describe(entry))
            self.item.wanted.touch()
            self.assertEqual(self.item.describe(entry)['stagedVersion'], entry['version'])
            self.assertNotIn('stagedVersion', self.item.describe(self.entry))
            with self.assertRaisesRegex(ValueError, 'catalog changed'):
                catalog.record_deployment(self.target, [self.entry])
            status.return_value['staged']['composefs']['verity'] = 'f' * 128
            self.assertEqual(catalog.staged_catalog(), {})

    def test_cache_collection_retains_unknown_rollback_and_mounted_revisions(self):
        deployments = self.base / 'deploy'
        first, second, third = ('a'*128, 'b'*128, 'c'*128)
        (deployments / first).mkdir(parents=True)
        old = self.item.image
        old.write_bytes(b'fixture')
        new = self.entry | dict(version='1.2.4')
        newer = catalog.Selection(new).image
        newer.write_bytes(b'new')
        unknown = old.with_name('example_0.1.raw')
        unknown.touch()
        def record(booted, entry):
            data = dict(status=dict(booted=dict(composefs=dict(verity=booted))))
            with patch.object(catalog.subprocess, 'check_output', return_value=json.dumps(data)):
                catalog.reclaim({'example': entry})
        with patch.object(catalog, 'DEPLOYMENTS', deployments), patch.object(catalog, 'owned'):
            record(first, self.entry)
            (deployments / second).mkdir()
            record(second, new)
            self.assertTrue(old.exists())
            (deployments / first).rmdir()
            (deployments / third).mkdir()
            record(second, new)
            self.assertTrue(old.exists())
            # Even a staged deployment that never boots reserves its cache.
            catalog.record_deployment(third, [self.entry])
            record(second, new)
            self.assertTrue(old.exists())
            (deployments / third).rmdir()
            old.write_bytes(b'unrecognized')
            with self.assertRaisesRegex(ValueError, 'Unrecognized cache'):
                record(second, new)
            old.write_bytes(b'fixture')
            self.run_command.side_effect = ValueError('still mounted')
            with self.assertRaisesRegex(ValueError, 'still mounted'):
                record(second, new)
            self.assertTrue(old.exists())
            self.run_command.side_effect = None
            record(second, new)
            self.assertFalse(old.exists())
            self.assertTrue(newer.exists())
            self.assertTrue(unknown.exists())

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
        with patch.object(catalog, 'owned'), patch.object(self.item, 'verify'), \
                patch.object(catalog, 'transfer') as transfer:
            self.item.fetch()
        self.assertTrue(other.exists())
        self.assertFalse(partial.exists())
        transfer.assert_called_once()
        args, _, _, timeout = transfer.call_args.args
        self.assertEqual(args, ['/usr/lib/systemd/systemd-sysupdate', '--component=dakota-example', '--verify=yes',
                                '--cleanup=no', '--instances-max=6', 'update', '1.2.3'])
        self.assertEqual(timeout, catalog.SHORTEST_LIMIT)

    def test_time_limit_follows_the_download_size(self):
        self.assertEqual(catalog.Selection(self.entry | dict(size=1)).timeout(), 30 * 60)
        self.assertEqual(catalog.Selection(self.entry | dict(size=128 * 1024 * 60 * 60)).timeout(), 60 * 60)

    def test_fetch_leaves_room_for_rollback_revisions(self):
        for rev in range(9):
            (self.item.directory / f'example_1.0.{rev}.raw').touch()
        with patch.object(self.item, 'verify'), patch.object(catalog, 'transfer') as transfer:
            self.item.fetch()
        self.assertIn('--instances-max=11', transfer.call_args.args[0])

    def follow(self, script, *, close=False, timeout=30):
        """Run a stand-in for sysupdate. Control Center's pipe is standard input."""
        seen = []
        read, write = os.pipe()
        saved = os.dup(0)
        os.dup2(read, 0)
        os.close(read)
        def progress(percent):
            nonlocal write
            seen.append(percent)
            if close and write is not None:
                os.close(write)
                write = None
        try:
            catalog.transfer([sys.executable, '-c', script], catalog.Reporter(True), progress, timeout)
        finally:
            os.dup2(saved, 0)
            os.close(saved)
            if write is not None:
                os.close(write)
            self.assertFalse(list(self.base.glob('tmp*')))
        return seen

    NOTIFY = ('import os, socket, sys, time\n'
              's = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)\n'
              'def tell(n): s.sendto(f"X_SYSUPDATE_PROGRESS={n}\\nSTATUS=x".encode(), os.environ["NOTIFY_SOCKET"])\n')

    def test_transfer_passes_on_systemd_progress(self):
        script = self.NOTIFY + 's.sendto(b"READY=1", os.environ["NOTIFY_SOCKET"])\ntell(10)\ntell(55)\ntime.sleep(1)'
        self.assertEqual(self.follow(script), [10, 55])
        with self.assertRaises(subprocess.CalledProcessError):
            self.follow('raise SystemExit(3)')

    def test_transfer_stops_when_control_center_cancels_or_disappears(self):
        stopped = self.base / 'stopped'
        script = (self.NOTIFY + 'import signal\n'
                  f'def stop(*_): open({str(stopped)!r}, "w").close(); sys.exit(1)\n'
                  'signal.signal(signal.SIGTERM, stop)\ntell(10)\ntime.sleep(60)')
        with self.assertRaises(catalog.Cancelled):
            self.follow(script, close=True)
        # Asked to stop, not killed, so that it stops its own downloader.
        self.assertTrue(stopped.exists())

    def test_transfer_has_a_time_limit(self):
        with self.assertRaises(subprocess.TimeoutExpired):
            self.follow('import time; time.sleep(60)', timeout=0.2)

    def test_cancelled_or_failed_download_leaves_nothing_behind(self):
        partial = self.item.directory / ('.sysupdate.partial.' + self.item.image.name)
        for error, expected in [(catalog.Cancelled(), 'Download cancelled'),
                                (subprocess.CalledProcessError(1, 'x'), 'Could not download Example')]:
            def transfer(*_):
                partial.touch()
                raise error
            with patch.object(catalog, 'owned'), patch.object(catalog, 'transfer', transfer), \
                    self.assertRaisesRegex(ValueError, expected):
                self.item.download()
            self.assertFalse(partial.exists())

    def group(self):
        return {name: self.entry | dict(id=name, name=title, binaries=[name], size=size * 2**20) for name, title, size in (
            ('nvidia-container', 'Containers', 100), ('cuda-development', 'CUDA', 300), ('nvidia-dgx', 'DGX', 600))}

    def test_enable_downloads_every_part_before_turning_any_on(self):
        calls, sent = [], []
        reporter = catalog.Reporter(True)
        def download(item, _, progress):
            calls.append(('download', item.name))
            progress(50)
        with patch.object(catalog.Selection, 'download', download), \
                patch.object(catalog.Selection, 'apply', lambda item, on: calls.append(('apply', item.name))), \
                patch.object(reporter, 'cancelled', return_value=False), \
                patch.object(reporter, 'send', lambda **fields: sent.append(fields)):
            catalog.enable(self.group(), 'nvidia-dgx', reporter)
        order = ['nvidia-container', 'cuda-development', 'nvidia-dgx']
        self.assertEqual(calls, [('download', n) for n in order] + [('apply', n) for n in order])
        self.assertEqual([s.get('fraction') for s in sent], [0, 0.05, 0.1, 0.25, 0.4, 0.7, None])
        self.assertEqual(sent[3]['text'], 'Downloading CUDA (2 of 3) · 250 of 1,000 MiB')
        self.assertTrue(all(s['cancel'] for s in sent[:-1]))
        self.assertNotIn('cancel', sent[-1])

    def test_cancel_keeps_finished_parts_and_turns_nothing_on(self):
        entries = self.group()
        def download(item, *_):
            if item.name == 'cuda-development':
                raise catalog.Cancelled()
            item.directory.mkdir(parents=True)
            item.image.touch()
        with patch.object(catalog.Selection, 'download', download), \
                patch.object(catalog.Selection, 'apply') as apply:
            for _ in range(2):  # the retry starts at the interrupted part
                with self.assertRaises(catalog.Cancelled):
                    catalog.enable(entries, 'nvidia-dgx', catalog.Reporter())
        apply.assert_not_called()
        self.assertTrue(catalog.Selection(entries['nvidia-container']).image.exists())

    def test_cancel_after_the_last_byte_still_counts(self):
        reporter = catalog.Reporter(True)
        with patch.object(catalog.Selection, 'download'), patch.object(catalog.Selection, 'apply') as apply, \
                patch.object(reporter, 'cancelled', return_value=True), patch.object(reporter, 'send'), \
                self.assertRaises(catalog.Cancelled):
            catalog.enable({'example': self.entry}, 'example', reporter)
        apply.assert_not_called()

    def test_errors_reach_control_center_in_words(self):
        for error, expected in [(ValueError('Stop it first'), dict(error='Stop it first', cancelled=False)),
                                (catalog.Cancelled(), dict(error='Download cancelled', cancelled=True)),
                                (subprocess.CalledProcessError(1, ['/usr/bin/systemd-sysext']),
                                 dict(error='systemd-sysext failed. The system log has the details.', cancelled=False))]:
            with patch.object(catalog, 'main', side_effect=error) as main, \
                    patch.object(catalog.os, 'write') as write, self.assertRaises(SystemExit):
                catalog.cli(['enable', 'example', '--progress'])
            self.assertEqual(main.call_args.args[0], ['enable', 'example'])
            self.assertEqual(json.loads(write.call_args.args[1]), expected)
        # Without the option nothing is written there, and other requests never take it.
        with patch.object(catalog, 'main') as main, patch.object(catalog.os, 'write') as write:
            catalog.cli(['enable', 'example'])
            catalog.cli(['remove', 'example', '--progress'])
        write.assert_not_called()
        self.assertEqual(main.call_args.args[0], ['remove', 'example', '--progress'])

    def test_a_closed_control_center_does_not_interrupt_an_installation(self):
        with patch.object(catalog.os, 'write', side_effect=BrokenPipeError):
            catalog.Reporter(True).send(text='Installing…')

    def service_item(self):
        item = catalog.Selection(self.entry | dict(id='amd-rocm', binaries=['lact']))
        item.directory.mkdir(parents=True)
        return item

    def test_switch_starts_and_stops_host_services(self):
        item = self.service_item()
        units = catalog.HOST_SERVICES['amd-rocm']
        state = patch.object(item, 'state', side_effect=lambda: 'active' if item.link.is_symlink() else 'cached')
        def commands():
            calls = [c.args[1:] for c in self.run_command.call_args_list]
            self.run_command.reset_mock()
            return calls
        with state, patch.object(item, 'fetch'), patch.object(item, 'busy', return_value=False), \
                patch.object(catalog, 'unit_enabled', return_value=False) as enabled:
            item.apply(True)
            # The merge comes first, on fresh and upgraded machines alike.
            self.assertEqual(commands(), [('refresh',), *(('enable', '--now', unit) for unit in units)])
            # Requested before: respect a later "systemctl disable".
            enabled.side_effect = lambda unit: unit == units[1]
            item.link.unlink()
            item.apply(True)
            self.assertEqual(commands(), [('refresh',), ('enable', '--now', units[1])])
            item.apply(False)
            self.assertEqual(commands(), [('disable', '--now', *units), ('refresh',)])

    def test_late_extension_starts_the_units_its_boot_skipped(self):
        entry = self.entry | dict(id='nvidia-container', binaries=['nvidia-ctk'])
        item = catalog.Selection(entry)
        item.directory.mkdir(parents=True)
        item.wanted.touch()
        units = catalog.BOOT_UNITS['nvidia-container']
        def state(item):
            return 'active' if item.link.is_symlink() else 'unavailable'
        starts = [('start', '--no-block', unit) for unit in units]
        with patch.object(catalog.Selection, 'state', state), patch.object(catalog.Selection, 'fetch'), \
                patch.object(catalog.Selection, 'busy', return_value=False), \
                patch.object(catalog, 'owned'):
            catalog.reconcile([entry])
            # The merge comes first, because the units check for the extension.
            self.assertEqual([c.args[1:] for c in self.run_command.call_args_list], [('refresh',), *starts])
            # A unit that cannot start must not turn the extension off again.
            item.link.unlink()
            self.run_command.side_effect = lambda *args, **kwargs: (
                self.fail_command() if 'start' in args else None)
            with contextlib.redirect_stderr(io.StringIO()) as err:
                item.apply(True)
            self.assertEqual(err.getvalue().count('Not starting'), len(units))
            self.assertTrue(item.wanted.exists() and item.link.is_symlink())

    def fail_command(self):
        raise catalog.subprocess.CalledProcessError(1, 'systemctl')

    def test_boot_units_belong_to_the_host(self):
        for name, units in catalog.BOOT_UNITS.items():
            host = (SOURCE.parents[1] / f'elements/sysext/{name}-host.bst').read_text()
            for unit in units:
                self.assertIn(f'install -Dm644 {unit} ', host)

    def test_failed_disable_brings_services_back(self):
        item = self.service_item()
        item.wanted.touch()
        item.link.symlink_to(item.image)
        with patch.object(item, 'state', return_value='active'), patch.object(item, 'busy', return_value=True), \
                patch.object(catalog, 'unit_enabled', return_value=True), \
                self.assertRaisesRegex(ValueError, 'Stop the running application'):
            item.apply(False)
        self.assertEqual([c.args[1:3] for c in self.run_command.call_args_list],
                         [('disable', '--now'), ('enable', '--now'), ('enable', '--now')])
        self.assertTrue(item.wanted.exists() and item.link.is_symlink())

    def test_a_failed_service_shows_on_the_row(self):
        item = self.service_item()
        with patch.object(item, 'state', return_value='active'):
            with patch.object(catalog, 'unit_failed', side_effect=lambda unit: unit == 'lactd.service'):
                self.assertIn('Failed to start: lactd', item.describe()['summary'])
            with patch.object(catalog, 'unit_failed', return_value=False):
                self.assertIn('start and stop with it', item.describe()['summary'])

    def rows(self, entries, active=()):
        with patch.object(catalog.Selection, 'state', lambda item: 'active' if item.name in active else 'absent'), \
                patch.object(catalog, 'unit_failed', return_value=False):
            return {name: catalog.describe(entries, name, None) for name in entries}

    def test_confirmation_names_the_other_parts_and_the_total_download(self):
        entries = self.group()
        rows = self.rows(entries)
        self.assertNotIn('confirm', rows['cuda-development'])
        body = rows['nvidia-dgx']['confirm']['body']
        self.assertIn('Containers and CUDA', body)
        self.assertIn('1,000 MiB', body)
        # Parts that are on, or already downloaded, are not counted again.
        body = self.rows(entries, active=('nvidia-container',))['nvidia-dgx']['confirm']['body']
        self.assertNotIn('Containers', body)
        self.assertIn('900 MiB', body)
        # No total when a size is unknown.
        del entries['nvidia-dgx']['size']
        self.assertNotIn('download', self.rows(entries)['nvidia-dgx']['confirm']['body'])
        on = self.rows(entries, active=('nvidia-container', 'cuda-development'))
        self.assertNotIn('confirm', on['nvidia-dgx'])

    def test_a_needed_part_cannot_be_turned_off(self):
        rows = self.rows(self.group(), active=tuple(self.group()))
        self.assertTrue(rows['nvidia-dgx']['changeable'])
        for name in ('nvidia-container', 'cuda-development'):
            self.assertTrue(rows[name]['requested'] and not rows[name]['changeable'])
            self.assertTrue(rows[name]['summary'].endswith('Installed · Needed by DGX'))

    def test_groups_follow_the_hardware(self):
        pci = self.base / 'pci'
        pci.mkdir()
        self.enterContext(patch.object(catalog, 'PCI', pci))
        self.enterContext(patch.object(catalog, 'NVIDIA_VERSION', self.base / 'version'))
        def device(name, vendor, kind, driver=None):
            (pci / name).mkdir()
            (pci / name / 'vendor').write_text(vendor)
            (pci / name / 'class').write_text(kind)
            if driver:
                (pci / name / 'driver').symlink_to(f'../../drivers/{driver}')
        entries = compose.entries()
        def arrange(on=()):
            rows = [dict(id=e['id'], name=e['name'], requested=e['id'] in on) for e in entries]
            result = catalog.arrange(rows)
            self.assertEqual({r['id'] for r in result}, {e['id'] for e in entries})
            groups = {}
            for row in result:
                group = row.get('group')
                groups.setdefault(group and group['title'], []).append(row['id'])
            return groups, {r['group']['title']: r['group'] for r in result if 'group' in r}
        with patch.object(catalog.platform, 'machine', return_value='x86_64'):
            groups, notes = arrange()
            self.assertEqual(groups['For other hardware'],
                             ['nvidia-container', 'cuda-development', 'nvidia-dgx', 'amd-rocm', 'intel-oneapi'])
            self.assertFalse(notes['For other hardware']['expanded'])
            self.assertEqual(groups['AI'], ['machine-learning'])
            self.assertIn('docker', groups[None])
            self.assertNotIn('NVIDIA', groups)
            # Software that is on never hides, and NVIDIA is never split.
            groups, notes = arrange(on=('cuda-development', 'amd-rocm'))
            self.assertEqual(groups['NVIDIA'], ['nvidia-container', 'cuda-development', 'nvidia-dgx'])
            self.assertIn('No NVIDIA card', notes['NVIDIA']['note'])
            self.assertEqual(groups['AI'], ['machine-learning', 'amd-rocm'])
            device('0000:00:0b.0', '0x8086', '0x120000')  # an Intel NPU
            device('0000:01:00.0', '0x10de', '0x030000', 'nouveau')
            groups, notes = arrange()
            self.assertEqual(groups['For other hardware'], ['amd-rocm'])
            self.assertTrue(notes['NVIDIA']['expanded'])
            self.assertIn('driver not in use', notes['NVIDIA']['note'])
            (pci / '0000:01:00.0/driver').unlink()
            (pci / '0000:01:00.0/driver').symlink_to('../../drivers/nvidia')
            (self.base / 'version').write_text('620.70.06\n')
            self.assertEqual(arrange()[1]['NVIDIA']['note'], 'Card found · Driver 620.70.06 in use')

    def test_unmanaged_symlink_is_not_ours(self):
        self.item.link.symlink_to('/elsewhere')
        with self.assertRaisesRegex(ValueError, 'Unmanaged'):
            self.item.apply(True)
        self.assertEqual(self.item.link.readlink(), Path('/elsewhere'))
        self.run_command.assert_not_called()
