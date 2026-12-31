"""Exercise the experimental workflow without secrets, GitHub, a registry or R2."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import textwrap
import unittest
from unittest.mock import patch

from scripts import check_publish_workflow as checks, sysext_ci as ci

SHA = 'a' * 40
GENERATION = SHA + '-123-1'
WORKFLOW = (ci.ROOT / '.github/workflows/sysext-test.yml').read_text()
SYNC = (ci.ROOT / '.github/workflows/sync-sysext-test.yml').read_text()
RELEASES = ['dakota:sysext-bootstrap', 'dakota-gaming:sysext-bootstrap', 'dakota-nvidia:sysext-bootstrap',
            'dakota-nvidia-gaming:sysext-bootstrap', 'dakota:sysext-test', 'dakota-ogc:sysext-test']
STREAM = dict(GITHUB_REPOSITORY='projectbluefin/dakota', GITHUB_EVENT_NAME='push',
              GITHUB_REF='refs/heads/sysext-test', GITHUB_SHA=SHA, GITHUB_RUN_ID='123',
              GITHUB_RUN_ATTEMPT='1', GENERATION=GENERATION)


class WorkflowTests(unittest.TestCase):
    def test_testing_sync_triggers_automatic_stream_publication(self):
        self.assertIn('on:\n  push:\n    branches: [testing]', SYNC)
        self.assertIn("github.ref == 'refs/heads/testing'", SYNC)
        self.assertIn("github.repository == 'projectbluefin/dakota'", SYNC)
        self.assertIn('app-id: ${{ secrets.MERGERAPTOR_APP_ID }}', SYNC)
        self.assertIn('token: ${{ steps.app-token.outputs.token }}', SYNC)
        self.assertIn('ref: sysext-test', SYNC)
        self.assertNotIn('DAKOTA_', SYNC)
        self.assertIn('on:\n  push:\n    branches: [sysext-test]\n\npermissions:', WORKFLOW)
        self.assertNotIn('vars.SYSEXT_', WORKFLOW)
        self.assertNotIn('outputs.publish', WORKFLOW)
        self.assertIn('run: python3 -B -m scripts.sysext_ci publish', WORKFLOW)
        self.assertIn('docker://$IMAGE:$TAG-$GENERATION', WORKFLOW)
        self.assertIn('sign-and-publish@v1', WORKFLOW)
        self.assertIn('fail-fast: false', WORKFLOW)

    def test_validation_gates_the_shared_build_runner(self):
        validate = checks.job_body(WORKFLOW, 'validate')
        self.assertIn('runs-on: ubuntu-26.04', validate)
        for forbidden in ('secrets.', 'DAKOTA_BUILD_RUNNER', 'dakota-bst-build-global',
                          'buildstream-ci.conf', 'generate-bst-ci-config'):
            self.assertNotIn(forbidden, validate)
        recipes = (ci.ROOT / 'Justfile').read_text()
        gates = re.search(r'^validate: (.+)$', recipes, re.M)[1].split()
        self.assertEqual(re.findall(r'^ +(?:run: )?just (\S+)$', validate, re.M),
                         gates + ['sysext-check-patches'])
        build = checks.job_body(WORKFLOW, 'build')
        self.assertIn('needs: validate', build)
        self.assertIn('group: dakota-bst-build-global', build)
        self.assertNotIn('just validate', build)
        self.assertNotIn('always()', build)
        for kernel in ('standard', 'ogc'):
            self.assertIn(f'-o sysext_test {kernel} -o sysext_experimental true build', build)

    def test_patch_gate_checks_conditional_sources_and_cleans_up_on_failure(self):
        with tempfile.TemporaryDirectory() as work, patch.object(ci, 'ROOT', Path(work)):
            elements = Path(work) / 'elements'
            elements.mkdir()
            (elements / 'a.bst').write_text('      - kind: patch_queue\n')
            (elements / 'b.bst').write_text('- kind: git_repo\n')
            (elements / 'c.bst').write_text('- kind: patch\n')
            error = subprocess.CalledProcessError(1, 'bst')
            with patch.object(ci.subprocess, 'run', side_effect=[None, error]) as run, \
                    self.assertRaises(subprocess.CalledProcessError):
                ci.check_patches()
            self.assertEqual([call.args[0][-1] for call in run.call_args_list], ['a.bst', 'c.bst'])
            for call in run.call_args_list:
                self.assertIn('sysext_test standard', ' '.join(call.args[0]))
                self.assertIn('source checkout --deps none', ' '.join(call.args[0]))
                self.assertTrue(call.kwargs['check'])
            self.assertEqual(list(Path(work).iterdir()), [elements])

    def test_signing_is_local_and_only_on_the_stream(self):
        errors = []
        checks.check_runner_pools(WORKFLOW, ('components', 'images'), 'sysext-test', errors)
        self.assertEqual(errors, [])
        self.assertNotIn('pull_request', WORKFLOW)
        self.assertNotIn('continue-on-error', WORKFLOW)
        self.assertNotIn('environment:', WORKFLOW)
        for action in re.findall(r'^ +(?:- )?uses: (.*)', WORKFLOW + SYNC, re.M):
            if not action.startswith(('./', 'projectbluefin/actions/')):
                self.assertRegex(action, r'@[0-9a-f]{40} # v[0-9]')
        build = checks.job_body(WORKFLOW, 'build')
        self.assertIn("github.repository == 'projectbluefin/dakota'", build)
        self.assertIn("github.ref == 'refs/heads/sysext-test'", build)
        self.assertNotIn('DAKOTA_SECURE_BOOT_KEY', build)
        self.assertIn('test "$(git rev-parse HEAD)" = "$GITHUB_SHA"', build)
        for job in ('components', 'images'):
            body = checks.job_body(WORKFLOW, job)
            self.assertIn("enable-remote-execution: 'false'", body)
            self.assertIn("enable-push: 'false'", body)
            self.assertIn('test ! -e /run/casd', body)
            self.assertIn('unset DAKOTA_SECURE_BOOT_KEY', body)
            self.assertNotIn('if: needs.', body)
        components = checks.job_body(WORKFLOW, 'components')
        for role in ('SYSEXT', 'DEPLOYMENT_IMAGES', 'UPDATE_METADATA'):
            for suffix in ('KEY', 'PASSPHRASE'):
                name = f'secrets.DAKOTA_{role}_{suffix}'
                self.assertIn(name, components)
                self.assertNotIn(name, WORKFLOW.replace(components, ''))
        self.assertNotIn('*.raw', components.split('tar -cf')[1])
        images = checks.job_body(WORKFLOW, 'images')
        self.assertIn('name: Build and publish ${{ matrix.label }}', images)
        self.assertEqual(re.findall('label: (.+)', images),
                         ['Standard', 'OGC', 'Standard bootstrap', 'Gaming bootstrap', 'NVIDIA bootstrap',
                          'NVIDIA Gaming bootstrap'])
        # Two images share the dakota repository. Their tag keeps every reference apart.
        self.assertEqual(sorted(zip(re.findall('image: (.+)', images), re.findall('tag: (.+)', images))),
                         sorted(tuple(release.split(':')) for release in RELEASES))
        self.assertIn('name: digest-${{ env.GENERATION }}-${{ matrix.image }}-${{ matrix.tag }}', images)
        self.assertIn('BUILD_GAMING: ${{ matrix.gaming }}', images)
        for gaming in ('false', 'true'):
            self.assertEqual(images.count(f"gaming: '{gaming}'\n            tag: sysext-bootstrap"), 2)
        self.assertIn('variant: ogc', images)
        self.assertIn('UPLOADED_DOWNLOADS: ${{ steps.publish.outputs.downloads }}', components)
        self.assertLess(components.index('sysext_ci publish'), components.index('sysext_ci verify-downloads'))
        self.assertLess(components.index('sysext_ci verify-downloads'), components.index('tar -cf'))
        self.assertIn('needs: build', components)
        self.assertIn('needs: components', images)
        self.assertIn('sha256sum -c -', images)
        promote = checks.job_body(WORKFLOW, 'promote')
        self.assertIn("needs.images.result == 'success'", promote)
        self.assertEqual(re.findall(r'sysext_promote.sh (\w+)', promote),
                         ['signatures', 'consistency', 'promote'])
        self.assertIn('SIGNED_DIGESTS: ${{ steps.signatures.outputs.digests }}', promote)
        self.assertIn('CHECKED_DIGESTS: ${{ steps.consistency.outputs.digests }}', promote)


class SyncTests(unittest.TestCase):
    """Run the workflow's merge and push against only a disposable file remote."""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.env = dict(PATH=os.environ['PATH'], HOME=str(self.root), GIT_ALLOW_PROTOCOL='file',
                        GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull)
        self.git('init', '--initial-branch=testing')
        self.git('config', 'user.name', 'Fixture')
        self.git('config', 'user.email', 'fixture@example.invalid')
        self.git('init', '--bare', 'origin.git')
        self.git('remote', 'add', 'origin', str(self.root / 'origin.git'))
        self.commit('shared', 'base')
        self.git('switch', '--no-track', '-c', 'sysext-test')
        self.commit('catalog', 'stream only')
        self.old = self.git('rev-parse', 'HEAD')
        self.git('push', 'origin', 'testing', 'sysext-test')

    def git(self, *args):
        return subprocess.run(['git', *args], env=self.env, cwd=self.root, capture_output=True,
                              text=True, check=True).stdout.strip()

    def commit(self, name, value):
        (self.root / name).write_text(value + '\n')
        self.git('add', '--', name)
        self.git('commit', '-m', value)

    def advance_testing(self, value):
        self.git('switch', 'testing')
        self.commit('shared', value)
        self.git('push', 'origin', 'testing')
        self.git('switch', 'sysext-test')

    def sync(self, success=True):
        shell = textwrap.dedent(SYNC.split('        run: |\n', 1)[1])
        result = subprocess.run(['bash', '-ec', shell], cwd=self.root, env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
        self.assertEqual(self.git('rev-parse', 'testing'), self.git('--git-dir=origin.git', 'rev-parse', 'testing'))
        return self.git('--git-dir=origin.git', 'rev-parse', 'sysext-test')

    def test_repeated_sync_preserves_both_histories_and_skips_noop(self):
        self.assertEqual(self.sync(), self.old)
        previous = self.old
        for value in ('first update', 'second update'):
            self.advance_testing(value)
            tip = self.sync()
            self.assertEqual(self.git('rev-parse', tip + '^1'), previous)
            self.assertEqual(self.git('rev-parse', tip + '^2'), self.git('rev-parse', 'testing'))
            self.assertEqual(self.git('show', tip + ':catalog'), 'stream only')
            self.assertEqual(self.git('show', tip + ':shared'), value)
            self.assertEqual(self.sync(), tip)
            previous = tip

    def test_conflict_does_not_publish(self):
        self.commit('shared', 'stream edit')
        self.git('push', 'origin', 'sysext-test')
        self.advance_testing('conflicting edit')
        self.assertEqual(self.sync(False), self.git('rev-parse', 'HEAD'))
        self.assertEqual(self.git('diff', '--name-only', '--diff-filter=U'), 'shared')

    def test_racing_maintainer_push_is_not_overwritten(self):
        self.advance_testing('new base')
        self.commit('catalog', 'concurrent fix')
        newer = self.git('rev-parse', 'HEAD')
        self.git('push', 'origin', 'sysext-test')
        self.git('reset', '--hard', self.old)  # Simulate an earlier checkout on the runner.
        self.assertEqual(self.sync(False), newer)


class ComponentsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, STREAM, clear=True))
        self.enterContext(patch.object(ci.signer, 'OUTPUT', self.root))

    def test_only_stream_push_and_exact_generation_can_upload(self):
        with patch.object(ci.pr_test, 'run') as run:
            for bad in [dict(GITHUB_REF='refs/heads/testing'), dict(GITHUB_EVENT_NAME='pull_request'),
                        dict(GITHUB_REPOSITORY='fork/dakota')]:
                with patch.dict(os.environ, bad), self.assertRaisesRegex(ValueError, 'stream'):
                    ci.publish()
            with self.assertRaisesRegex(ValueError, 'Missing R2 credentials'):
                ci.publish()
            for bad in (SHA + '/../testing', 'b' * 40 + '-1-2', SHA + '-123-2', SHA + '-456-1'):
                os.environ['GENERATION'] = bad
                with self.assertRaisesRegex(ValueError, 'generation'):
                    ci.publish()
            run.assert_not_called()

    def test_wrong_or_unexpected_object_fails_before_upload(self):
        folder = self.root / 'graphics'
        web = folder / 'web'
        web.mkdir(parents=True)
        digest = hashlib.sha256(b'test').hexdigest()
        data = dict(pins={name: dict(sha256=digest) for name in ci.manifest.GRAPHICS})
        (folder / 'graphics.json').write_text(json.dumps(data))
        (folder / 'endpoint').write_text(ci.endpoint('graphics') + '\n')
        for name in (*ci.manifest.GRAPHICS, 'SHA256SUMS.gpg'):
            (web / name).write_bytes(b'test')
        (web / 'SHA256SUMS').write_bytes(ci.manifest.listing('graphics', data))
        with patch.object(ci.manifest, 'verify'):
            self.assertEqual(len(ci.checked_files('graphics', None)), 5)
            (web / 'other').touch()
            with self.assertRaisesRegex(ValueError, 'Unexpected'):
                ci.checked_files('graphics', None)
            (web / 'other').unlink()
            (web / 'runtime.raw').write_bytes(b'fail')
            with self.assertRaisesRegex(ValueError, 'Changed'):
                ci.checked_files('graphics', None)

    def test_readback_is_bound_to_all_uploaded_objects(self):
        expected = {kind: {'SHA256SUMS': kind} for kind in ci.KINDS}
        os.environ['UPLOADED_DOWNLOADS'] = json.dumps(expected)
        with patch.object(ci.signer, 'trust'), patch.object(ci, 'checked_files',
                side_effect=lambda kind, ring: expected[kind]), patch.object(ci, 'verify_url') as verify:
            ci.verify_downloads()
            self.assertEqual([call.args for call in verify.call_args_list],
                             [(ci.endpoint(kind) + 'SHA256SUMS', kind) for kind in ci.KINDS])
            verify.reset_mock()
            expected['graphics']['extra.raw'] = 'changed'
            with self.assertRaisesRegex(ValueError, 'changed after upload'):
                ci.verify_downloads()
            verify.assert_not_called()

    def test_public_readback_matches_exact_bytes(self):
        with patch.object(subprocess, 'run', side_effect=lambda *a, **kw: kw['stdout'].write(b'object')):
            ci.verify_url('https://example.invalid/object', hashlib.sha256(b'object').hexdigest())
            with self.assertRaisesRegex(ValueError, 'differs'):
                ci.verify_url('https://example.invalid/object', '0' * 64)

    def test_image_checks_bind_both_kernels_and_every_bridge(self):
        helper = hashlib.sha256((ci.ROOT / 'files/sysext-catalog/catalog.py').read_bytes()).hexdigest()
        for image in ci.BRIDGES:
            bridge = ci.image_checksums(image, 'sysext-bootstrap')
            # The bridge verifies both kinds of image but has no catalog of its own.
            for expected in ('/usr/lib/verity.d/dakota-deployment-images.crt', '/usr/lib/verity.d/dakota-sysext.crt',
                             helper + '  /usr/libexec/dakota-catalog'):
                self.assertIn(expected, bridge)
            for absent in ('catalog.json', 'prefetch.json', 'downloads.json', 'graphics.toml'):
                self.assertNotIn(absent, bridge)
            # Each edition moves itself to the modular image with its own kernel, once.
            destination = 'dakota-ogc' if 'gaming' in image else 'dakota'
            unit = ci.SWITCH.read_text().replace('@IMAGE@', destination)
            self.assertIn(f'ExecStart=/usr/bin/bootc switch ghcr.io/projectbluefin/{destination}:sysext-test\n', unit)
            self.assertIn(hashlib.sha256(unit.encode()).hexdigest() +
                          '  /usr/lib/systemd/system/dakota-bridge-switch.service', bridge)
        unit = ci.SWITCH.read_text()
        # The helper decides, because staging an image does not install it.
        self.assertNotIn('ConditionPathExists', unit)
        self.assertIn('ExecCondition=/usr/libexec/dakota-catalog migration-pending\n', unit)
        self.assertLess(unit.index('ExecCondition='), unit.index('ExecStart='))
        self.assertIn("ExecStartPost=/usr/bin/sh -c 'echo staged > /var/lib/dakota-bridge/switched'\n", unit)
        self.assertNotIn('reboot', unit)
        # The desktop is told for this boot only, and the user decides when to restart.
        self.assertIn('ExecStartPost=/usr/bin/touch /run/dakota-bridge-staged\n', unit)
        files = ci.SWITCH.parent
        self.assertIn('PathExists=/run/dakota-bridge-staged\n', (files / 'dakota-bridge-notify.path').read_text())
        notifier = (files / 'dakota-bridge-notify').read_text()
        compile(notifier, 'dakota-bridge-notify', 'exec')
        application = re.search(r"application_id='([^']+)'", notifier)[1]
        self.assertTrue((files / f'{application}.desktop').is_file())
        self.assertIn("add_button('Restart…', 'app.restart')", notifier)
        self.assertIn("'org.gnome.SessionManager',\n                'Reboot'", notifier)
        self.assertNotIn('systemctl', notifier)
        self.assertIn(hashlib.sha256(notifier.encode()).hexdigest() + '  /usr/libexec/dakota-bridge-notify\n', bridge)
        element = (ci.ROOT / 'elements/sysext/bridge.bst').read_text()
        self.assertIn("  destination: dakota\n  (?):\n  - gaming == true:\n      destination: dakota-ogc\n", element)
        for image, tag in [('dakota-nvidia', 'sysext-test'), ('dakota-ogc', 'sysext-bootstrap'), ('dakota', 'latest')]:
            with self.assertRaises(ValueError):
                ci.image_checksums(image, tag)
        for name in ('graphics/graphics.json', 'catalog/pins.json'):
            path = self.root / name
            path.parent.mkdir()
            path.write_text('{}')
        data = dict(schema=1, entries=[dict(id='sample', name='Sample', version='1.2', level='26.08',
                                             size=123, sha256='a'*64, binaries=['example'])])
        (self.root / 'catalog/pins.json').write_text(json.dumps(data, indent=2) + '\n')
        expected = json.dumps(dict(data, endpoint=ci.endpoint('catalog'))) + '\n'
        # A native NVIDIA edition and a modular one that selects NVIDIA boot
        # with the same arguments. Both elements install this one file.
        kargs = (ci.ROOT / 'files/nvidia-kargs/10-nvidia.toml').read_bytes()
        for arg in (b'"rd.driver.blacklist=nouveau"', b'"modprobe.blacklist=nouveau"'):
            self.assertIn(arg, kargs)
        for element, destination in [('bluefin-nvidia/nvidia-kargs.bst', 'usr/lib/bootc/kargs.d/10-nvidia.toml'),
                                     ('sysext/graphics-profile.bst',
                                      'host/usr/lib/bootc/boot-images.d/graphics.kargs.toml')]:
            text = (ci.ROOT / 'elements' / element).read_text()
            self.assertIn('  path: files/nvidia-kargs/10-nvidia.toml\n', text)
            self.assertIn('install -Dm644 10-nvidia.toml', text)
            self.assertIn(destination, text)
            self.assertNotIn('blacklist=nouveau', text)
        patch_text = (ci.ROOT / 'patches/bootc/0002-deployment-images.patch').read_text()
        self.assertIn('usr/lib/bootc/boot-images.d/{profile}.kargs.toml', patch_text)
        # Root can read a private image root. The desktop cannot, so both the
        # mount and the checks of it are for an ordinary user.
        self.assertIn('directory(mounts, 0o700)?;', patch_text)
        self.assertIn('super::bind_mount(&root, "usr")?', patch_text)
        guest = (ci.ROOT / 'scripts/sysext_catalog_guest.sh').read_text()
        self.assertIn("user=65534, group=65534, extra_groups=[])", guest)
        self.assertIn("'--mountpoint', mount / 'usr']", guest)
        trees = self.root / 'trees'
        devices = 'usr/lib/bootc/boot-images.d/graphics.devices'
        for kernel in ('standard', 'ogc'):
            path = trees / kernel / 'host' / devices
            path.parent.mkdir(parents=True)
            path.write_text(f'10de:2488\n# {kernel}\n')
        with patch.object(ci.graphics_profile, 'render', return_value='plan') as render, \
                patch.object(ci.signer, 'TREES', trees):
            for image, kernel in [('dakota', 'standard'), ('dakota-ogc', 'ogc')]:
                sums = ci.image_checksums(image, 'sysext-test')
                self.assertIn(hashlib.sha256(f'10de:2488\n# {kernel}\n'.encode()).hexdigest() +
                              '  /' + devices, sums)
                self.assertNotIn('dakota-bridge', sums)
                render.assert_called_with(ci.signer.TREES / kernel, kernel, {}, ci.endpoint('graphics'))
                self.assertIn(hashlib.sha256(b'plan').hexdigest() + '  /usr/lib/bootc/boot-images.d/graphics.toml', sums)
                self.assertIn(hashlib.sha256(kargs).hexdigest() +
                              '  /usr/lib/bootc/boot-images.d/graphics.kargs.toml', sums)
                self.assertIn('/usr/lib/verity.d/dakota-sysext.crt', sums)
                self.assertIn('/usr/lib/dakota-catalog/catalog.json', sums)
                self.assertIn(hashlib.sha256(expected.encode()).hexdigest() +
                              '  /usr/lib/dakota-catalog/prefetch.json', sums)
                self.assertIn('  /usr/lib/dakota-catalog/downloads.json', sums)

    def test_secret_scope_and_failure_cleanup(self):
        secrets = dict(DDI_KEY='-----BEGIN ENCRYPTED PRIVATE KEY-----', DDI_PASSPHRASE='A'*64,
                       METADATA_KEY='-----BEGIN PGP PRIVATE KEY BLOCK-----', METADATA_PASSPHRASE='B'*64)
        with self.assertRaisesRegex(ValueError, 'Missing'):
            ci.sign('graphics')
        os.environ.update(secrets)
        with patch.object(ci.os, 'getuid', return_value=1000), patch.object(ci.os, 'uname') as uname, \
                patch.object(ci.signer, 'trust'), patch.object(ci.signer, 'run') as run, \
                patch.object(ci.signer, 'sign', side_effect=ValueError('bad signature')):
            uname.return_value.machine = 'x86_64'
            with self.assertRaisesRegex(ValueError, 'bad signature'):
                ci.sign('graphics')
            self.assertFalse(set(secrets) & os.environ.keys())
            self.assertFalse(Path(os.environ['CREDENTIALS_DIRECTORY']).exists())
            self.assertEqual(run.call_args.args[-2:], ('--kill', 'gpg-agent'))
            for call in run.call_args_list:
                for value in secrets.values():
                    self.assertNotIn(value, str(call.args))


@unittest.skipUnless(shutil.which('jq'), 'promotion needs jq')
class PromotionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.releases = [release.split(':') for release in RELEASES]
        self.env = dict(PATH=f'{self.root}:{os.environ["PATH"]}', HOME=str(self.root), RUNNER_TEMP=str(self.root),
                        GITHUB_STEP_SUMMARY=str(self.root/'summary'), **STREAM)
        for i, (name, tag) in enumerate(self.releases):
            folder = self.root / 'receipts' / f'digest-{GENERATION}-{name}-{tag}'
            folder.mkdir(parents=True)
            (folder / 'digest.json').write_text(json.dumps(dict(image='ghcr.io/projectbluefin/' + name, tag=tag,
                generation=GENERATION, digest='sha256:' + str(i)*64)))
        for tool, command in [('gh', 'echo "${TIP:-$GITHUB_SHA}"'),
                              ('cosign', '[[ $* != *"${DENY:-unused}"* ]]'),
                              ('skopeo', '''if [[ $1 == copy ]]; then
  [[ $2 == --preserve-digests && $3 == *@sha256:* ]]
  echo "${3#*@}" > "$HOME/digest"
elif [[ $3 == *-$GENERATION ]]; then
  ref=${3##*/}
  tag=${ref#*:}
  receipt="$HOME/receipts/digest-$GENERATION-${ref%%:*}-${tag%-"$GENERATION"}/digest.json"
  jq --arg sha "${REVISION:-$GITHUB_SHA}" '{Digest:.digest,Labels:{"org.opencontainers.image.revision":$sha}}' "$receipt"
else
  jq -n --arg d "${BAD:-$(<"$HOME/digest")}" '{Digest:$d}'
fi''')]:
            stub = self.root / tool
            stub.write_text('#!/bin/bash\nset -eu\necho "${0##*/} $*" >> "$HOME/log"\n' + command + '\n')
            stub.chmod(0o755)

    def promote(self, success=False, **env):
        log = self.root / 'log'
        log.write_text('')
        outputs = self.root / 'output'
        context = self.env | env | {'GITHUB_OUTPUT': str(outputs)}
        for phase, key in [('signatures', 'SIGNED_DIGESTS'), ('consistency', 'CHECKED_DIGESTS'), ('promote', None)]:
            outputs.write_text('')
            result = subprocess.run(['bash', ci.ROOT / 'scripts/sysext_promote.sh', phase], env=context,
                                    capture_output=True, text=True)
            if result.returncode:
                break
            if key:
                context.setdefault(key, outputs.read_text().strip().removeprefix('digests='))
        self.assertEqual(result.returncode == 0, success, result.stderr)
        return log.read_text().splitlines()

    def test_all_verified_before_any_tag_moves(self):
        calls = self.promote(True)
        self.assertTrue(all('cosign verify' in line and 'sysext-test.yml@refs/heads/sysext-test' in line
                            for line in calls[:6]))
        targets = [line.split()[-1] for line in calls if line.startswith('skopeo copy')]
        # Every bridge moves before either modular image.
        self.assertEqual(targets, ['docker://ghcr.io/projectbluefin/' + release for release in RELEASES])
        self.assertEqual([tag for _, tag in self.releases], ['sysext-bootstrap'] * 4 + ['sysext-test'] * 2)

        summary = (self.root / 'promoted-tags').read_text()
        self.assertIn('dakota-nvidia-gaming:sysext-bootstrap', summary)
        self.assertIn('dakota:sysext-bootstrap', summary)
        self.assertEqual(summary.count('@sha256:'), 6)

    def test_refuse_stale_unsigned_or_mixed_release(self):
        for env in [dict(TIP='b'*40), dict(REVISION='b'*40), dict(DENY='dakota-nvidia-gaming'),
                    dict(GITHUB_REF='refs/heads/testing'), dict(GITHUB_EVENT_NAME='pull_request'),
                    dict(GITHUB_RUN_ATTEMPT='2'), dict(SIGNED_DIGESTS='wrong'), dict(CHECKED_DIGESTS='wrong')]:
            self.assertNotIn('skopeo copy', '\n'.join(self.promote(**env)))
        path = self.root / 'receipts' / f'digest-{GENERATION}-dakota-ogc-sysext-test/digest.json'
        path.write_text(path.read_text().replace(GENERATION, GENERATION + '0'))
        self.assertNotIn('skopeo copy', '\n'.join(self.promote()))

    def test_wrong_registry_readback_stops_following_tags(self):
        self.assertEqual(sum(line.startswith('skopeo copy') for line in self.promote(BAD='wrong')), 1)
        self.assertFalse((self.root / 'promoted-tags').exists())
