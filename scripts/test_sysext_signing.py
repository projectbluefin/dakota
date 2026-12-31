"""Offline signing boundaries. No vault access, signing identity or host changes."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts.test_sysext_catalog import builder, catalog, check, compose, module
from scripts.test_sysext_graphics import exporter, graphics, profile, signer

manifest = module('manifest')
with patch.dict(sys.modules, build=builder, catalog=catalog, compose=compose, graphics=graphics,
                export_graphics=exporter, sign_graphics=signer, manifest=manifest):
    signing = module('sign_experimental')


class SigningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.tmp)

    def test_only_reviewed_public_material(self):
        files = {stem + '.crt' for stem in signing.CERTS.values()} | {'dakota-update-metadata.asc'}
        sums = (signing.TRUST / 'SHA256SUMS').read_text().splitlines()
        self.assertEqual({row.split()[1] for row in sums}, files)
        self.assertEqual(len(sums), len(files))
        for row in sums:
            digest, name = row.split()
            data = (signing.TRUST / name).read_bytes()
            self.assertEqual(hashlib.sha256(data).hexdigest(), digest)
            self.assertEqual(data.count(b'-----BEGIN '), 1)
            self.assertNotIn(b'PRIVATE KEY', data)
            self.assertTrue(data.startswith(b'-----BEGIN CERTIFICATE-----' if name.endswith('.crt')
                                            else b'-----BEGIN PGP PUBLIC KEY BLOCK-----'))

    def test_unsafe_credentials_never_reach_signer(self):
        folder = self.root / 'protected'
        folder.mkdir(mode=0o700)
        key = folder / 'dakota-sysext.key'
        password = folder / 'dakota-sysext.passphrase'
        with patch.dict(os.environ, CREDENTIALS_DIRECTORY=str(folder), GNUPGHOME=str(folder)):
            with patch.object(signing, 'ROOT', self.root), self.assertRaisesRegex(ValueError, 'outside'):
                signing.credentials('catalog')
            key.symlink_to(self.root / 'other')
            with self.assertRaisesRegex(ValueError, 'unsafe'):
                signing.credentials('catalog')
            key.unlink()
            key.touch(mode=0o600)
            password.touch()
            password.chmod(0o644)
            with self.assertRaisesRegex(ValueError, 'unsafe'):
                signing.credentials('catalog')
            password.chmod(0o600)
            self.assertEqual(signing.credentials('catalog'), (key, password, folder.resolve()))
            with self.assertRaisesRegex(ValueError, 'unsafe'):
                signing.credentials('graphics')

    def test_listing_rejects_wrong_or_duplicate_pins_before_verification(self):
        entry = dict(id='gaming', version='1.1', sha256='f'*64)
        data = dict(entries=[entry])
        self.assertEqual(manifest.listing('catalog', data), b'f'*64 + b' *gaming_1.1.raw\n')
        with self.assertRaises(ValueError):
            manifest.listing('catalog', dict(entries=[entry, entry]))
        with self.assertRaises(ValueError):
            manifest.listing('graphics', dict(pins={'runtime.raw': entry}))
        ring = self.root / 'metadata.gpg'
        ring.touch()
        sums = self.root / 'SHA256SUMS'
        sums.write_bytes(manifest.listing('catalog', data) + b'extra\n')
        with patch.object(subprocess, 'run') as run:
            with self.assertRaisesRegex(ValueError, 'pins'):
                manifest.verify('catalog', data, self.root, ring)
            run.assert_not_called()
            sums.write_bytes(manifest.listing('catalog', data))
            manifest.verify('catalog', data, self.root, ring)
            run.assert_called_once_with(['gpgv', '--keyring', ring.resolve(), self.root / 'SHA256SUMS.gpg', sums],
                                        check=True)

    def test_invalid_or_unsigned_module_refused(self):
        for content in [b'unsigned', b'no signature~Module signature appended~\n']:
            with patch.object(signing, 'run', return_value=content), self.assertRaises(ValueError):
                signing.verify_module(self.root / 'nvidia.ko.zst', self.root)

    def test_graphics_endpoint_is_validated(self):
        with patch.dict(sys.modules, compose=compose):
            for invalid in ('http://insecure/', 'https://example.org/../', 'https://example.org/"\n[other]'):
                with self.assertRaisesRegex(ValueError, 'HTTPS|endpoint'):
                    profile.render(self.root, 'standard', {}, invalid)

    def test_failure_does_not_expose_partial_generation(self):
        output = self.root / 'output'
        trees = {name: self.root for name in manifest.GRAPHICS}
        with patch.object(signing, 'OUTPUT', output), patch.object(signing, 'inputs', return_value=(trees, {'trees': {}})), \
                patch.object(signing, 'credentials', return_value=(None, None, self.root)), \
                patch.object(signing, 'image', return_value=dict(size=1, sha256='a'*64)), \
                patch.object(signing, 'check_trees'), patch.object(signing, 'run'), \
                patch.object(manifest, 'verify', side_effect=ValueError('invalid signature')):
            with self.assertRaisesRegex(ValueError, 'invalid signature'):
                signing.sign('graphics', 'https://example.invalid/id/', self.root, None)
            self.assertEqual(list(output.iterdir()), [])
            (output / 'graphics').mkdir()
            with self.assertRaisesRegex(ValueError, 'overwrite'):
                signing.sign('graphics', 'https://example.invalid/id/', self.root, None)

    def test_kernel_arguments_need_a_named_replacement(self):
        # The real elements: what an NVIDIA edition loses is supplied by the profile.
        check.kernel_arguments(check.NVIDIA_DROPPED | {'freedesktop-sdk.bst:components/linux.bst'})
        elements = self.root / 'elements'
        for name, text in [
                ('native.bst', "sources:\n- kind: local\n  path: files/a.toml\nconfig: /usr/lib/bootc/kargs.d/a.toml\n"),
                ('inline.bst', "config: cat > /usr/lib/bootc/kargs.d/b.toml\n"),
                ('plain.bst', "sources:\n- kind: local\n  path: files/c\n"),
                ('profile.bst', "sources:\n- kind: local\n  path: files/a.toml\n"
                                "config: host/usr/lib/bootc/boot-images.d/graphics.kargs.toml\n"),
                ('other.bst', "sources:\n- kind: local\n  path: files/a.toml\n")]:
            (elements / name).parent.mkdir(exist_ok=True)
            (elements / name).write_text(text)
        check.kernel_arguments({'plain.bst'}, elements)
        with self.assertRaisesRegex(ValueError, 'Kernel arguments are lost with native.bst'):
            check.kernel_arguments({'plain.bst', 'native.bst'}, elements)
        with patch.object(check, 'KARGS', {'native.bst': 'profile.bst', 'inline.bst': 'profile.bst'}):
            check.kernel_arguments({'native.bst'}, elements)
            # Arguments written inline cannot be shown to be the same ones.
            with self.assertRaisesRegex(ValueError, 'profile.bst does not install the kernel arguments of inline.bst'):
                check.kernel_arguments({'inline.bst'}, elements)
        with patch.object(check, 'KARGS', {'native.bst': 'other.bst'}):
            with self.assertRaisesRegex(ValueError, 'other.bst does not install the kernel arguments of native.bst'):
                check.kernel_arguments({'native.bst'}, elements)

    def test_migration_replaces_everything_a_bridge_ships_and_keeps_no_native_copy(self):
        kept = {'core/mesa-default.bst', 'bluefin/intel-media-driver.bst',
                'freedesktop-sdk.bst:components/linux-firmware.bst',
                'freedesktop-sdk.bst:components/vulkan-icd-loader.bst'}
        target = kept | check.MODULAR_HOST | check.HELPERS | {'sysext/gaming-host.bst', 'gaming/libiio.bst'}
        source = (kept | set(check.REPLACED) | check.DROPPED | check.HELPERS |
                  {'sysext/boot-assessment.bst', 'sysext/trust.bst'})
        payloads = {'gaming': check.GAMING_DDI}
        for element, entry in (check.REPLACED | check.NVIDIA).items():
            payloads.setdefault(entry, set()).add(element)
        plain = dict(gaming=False, nvidia=False, payloads=payloads)
        check.migration_delta(source, target, **plain)
        for native in ['bluefin/tailscale.bst', 'bluefin/syncthing.bst', check.QEMU, 'bluefin/virtualization.bst',
                       'bluefin-nvidia/nvidia-drivers.bst', 'gaming/steam-native.bst', 'sysext/bridge.bst']:
            with self.subTest(native=native), self.assertRaisesRegex(ValueError, 'Unexpected native'):
                check.migration_delta(source, target | {native}, **plain)
        for entry in ('tailscale', 'syncthing', 'virtualization', 'developer-tools'):
            with self.subTest(entry=entry), self.assertRaisesRegex(ValueError, entry + ' is not built from'):
                check.migration_delta(source, target, **(plain | dict(payloads=payloads | {entry: set()})))
        for bad, message in [(source - {'sysext/bridge.bst'}, 'not a migration bridge'),
                             (source - {'bluefin/incus.bst'}, 'Missing native software'),
                             (source | {'bluefin/new.bst'}, 'Uncovered'), (source - {'core/mesa-default.bst'}, 'graphics')]:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                check.migration_delta(bad, target, **plain)
        for missing in ('sysext/virtualization-host.bst', 'sysext/docker-host.bst', 'sysext/developer-tools-host.bst',
                        'sysext/manager.bst', 'sysext/qemu-guest.bst',
                        'bluefin/shell-extensions/tailscale-qs.bst', 'bluefin/tailscale-setup.bst'):
            with self.assertRaisesRegex(ValueError, 'Incomplete'):
                check.migration_delta(source, target - {missing}, **plain)

        nvidia = source | set(check.NVIDIA) | check.NVIDIA_DROPPED
        check.migration_delta(nvidia, target, **(plain | dict(nvidia=True)))
        with self.assertRaisesRegex(ValueError, 'Wrong source edition'):
            check.migration_delta(nvidia, target, **plain)
        for entry in ('graphics', 'nvidia-container'):
            with self.assertRaisesRegex(ValueError, entry + ' is not built from'):
                check.migration_delta(nvidia, target, gaming=False, nvidia=True, payloads=payloads | {entry: set()})

        inputs = dict(gaming=True, nvidia=False, payloads=payloads, integration=check.GAMING_HOST)
        gaming = source | check.GAMING_STACKS | check.GAMING_DDI | check.GAMING_HOST | {'gaming/libiio.bst'}
        check.migration_delta(gaming, target, **inputs)
        check.migration_delta(gaming | set(check.NVIDIA) | check.NVIDIA_DROPPED, target, **(inputs | dict(nvidia=True)))
        for missing in ('sysext/gaming-host.bst', 'gaming/libiio.bst'):
            with self.assertRaisesRegex(ValueError, 'Gaming host'):
                check.migration_delta(gaming, target - {missing}, **inputs)
        for part, missing in [('payload', 'gaming/mangohud.bst'), ('payload', 'gaming/gamescope-session-steam.bst'),
                              ('payload', 'gaming/flatpak-apps.bst'), ('integration', 'gaming/inputplumber.bst'),
                              ('integration', 'gaming/sysctl.bst')]:
            changed = (dict(payloads=payloads | {'gaming': check.GAMING_DDI - {missing}}) if part == 'payload'
                       else dict(integration=check.GAMING_HOST - {missing}))
            with self.subTest(missing=missing), self.assertRaisesRegex(ValueError, missing):
                check.migration_delta(gaming, target, **(inputs | changed))
        with self.assertRaisesRegex(ValueError, 'Uncovered'):
            check.migration_delta(gaming | {'gaming/new.bst'}, target, **inputs)
        self.assertEqual([(route[0], route[3]) for route in check.ROUTES],
                         [('dakota', 'dakota'), ('dakota-gaming', 'dakota-ogc'), ('dakota-nvidia', 'dakota'),
                          ('dakota-nvidia-gaming', 'dakota-ogc')])

    def test_trust_identity_and_expiration(self):
        # The signing preflight checks current time; ordinary validation does
        # not depend on a live signing window for an unrelated release stream.
        key = 'pub:-:4096:1:1234:100:200::-:::scSC:'.split(':')
        fpr = ['fpr'] + ['']*8 + [signing.METADATA]
        sig = ['sig', '!'] + ['']*10 + [signing.METADATA]
        self.assertEqual(signing.metadata_expiry([key, fpr, sig], 100), 200)
        for rows, now in [([key, fpr, sig], 99), ([key, fpr, sig], 200), ([key, fpr], 150),
                          ([key, fpr, fpr, sig], 150), ([key, fpr[:-1] + ['different'], sig], 150)]:
            with self.assertRaisesRegex(ValueError, 'unexpected'):
                signing.metadata_expiry(rows, now)

    @unittest.skipUnless(all(shutil.which(x) for x in ('openssl', 'systemd-repart', 'mkfs.erofs', 'veritysetup'))
                         and 'join-signature' in subprocess.check_output(['systemd-repart', '--help'], text=True)
                         and Path('/usr/lib/systemd/repart/definitions/sysext.repart.d').is_dir()
                         and os.uname().machine == 'x86_64', 'needs systemd 258+ with sysext definitions on x86-64')
    def test_offline_join_and_role_separation(self):
        # Throwaway encrypted credentials exist only in a private temporary directory.
        if self.root.resolve().is_relative_to(signing.ROOT):
            self.skipTest('temporary directory is inside the checkout')
        password = self.root / 'test.passphrase'
        password.write_bytes(os.urandom(32).hex().encode() + b'\n')
        key, cert = self.root / 'test.key', self.root / 'test.crt'
        signing.run('openssl', 'req', '-x509', '-newkey', 'rsa:3072', '-days', '1', '-subj', '/CN=Disposable',
                    '-keyout', key, '-out', cert, '-passout', 'file:' + str(password), stderr=subprocess.DEVNULL)
        tree = self.root / 'payload'
        (tree / 'usr/lib').mkdir(parents=True)
        (tree / 'usr/lib/os-release').write_text('ID=bluefin-dakota\n')
        raw = self.root / 'payload.raw'
        with patch.object(signing, 'verify_cms', wraps=signing.verify_cms) as verify:
            pin = signing.image(tree, raw, cert, key, password, self.root)
        self.assertEqual(pin, dict(sha256=hashlib.sha256(raw.read_bytes()).hexdigest(), size=raw.stat().st_size))
        _, signature, digest, _ = verify.call_args.args
        with self.assertRaises(subprocess.CalledProcessError):
            signing.verify_cms(signing.TRUST / 'dakota-deployment-images.crt', signature, digest, self.root)
        with self.assertRaises(subprocess.CalledProcessError):
            signing.verify_cms(cert, signature, b'not the signed root', self.root)
