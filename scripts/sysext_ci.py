"""Validation, signing and component delivery for the sysext-test workflow."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import subprocess
import sys
import tempfile

from scripts import pr_test

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'files/sysext-catalog'))
import compose
import graphics_profile
import manifest
import sign_experimental as signer
from catalog import require

KINDS = {'catalog': 'pins.json', 'graphics': 'graphics.json'}


def check_patches():
    from scripts.update_sources import PATCHED

    elements = ROOT / 'elements'
    targets = [p.relative_to(elements) for p in sorted(elements.rglob('*.bst'))
               if PATCHED.search(p.read_text())]
    require(targets, 'No patched elements found')
    # Graph resolution alone does not apply package patches. Stage one checkout
    # at a time so the two kernel trees never need to fit on disk together.
    for target in targets:
        print(f'Checking patches: {target}', flush=True)
        with tempfile.TemporaryDirectory(dir=ROOT, prefix='.source-check-') as tmp:
            subprocess.run(['just', 'bst', '-o', 'sysext_test', 'standard', '-o', 'sysext_experimental', 'true',
                            'source', 'checkout', '--deps', 'none', '--directory', Path(tmp).name, str(target)],
                           cwd=ROOT, check=True)


def check_stream():
    require(os.environ.get('GITHUB_REPOSITORY') == 'projectbluefin/dakota'
            and os.environ.get('GITHUB_EVENT_NAME') == 'push'
            and os.environ.get('GITHUB_REF') == 'refs/heads/sysext-test',
            'Expected a push to the Dakota sysext-test stream')


def prefix():
    generation = os.environ['GENERATION']
    require(re.fullmatch('[a-f0-9]{40}-[0-9]+-[0-9]+', generation)
            and generation == f"{os.environ['GITHUB_SHA']}-{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}",
            'Invalid CI generation')
    return f'sysext-test/{generation}'


def endpoint(kind):
    return f'{pr_test.PUBLIC_URL}/{prefix()}/{kind}/'


def sign(kind):
    # Remove step secrets before starting any child, including gpg-agent. The
    # only material on disk is in the private, short-lived signing directory.
    key, password, pgp, pgp_password = [os.environ.pop(k, '') for k in (
        'DDI_KEY', 'DDI_PASSPHRASE', 'METADATA_KEY', 'METADATA_PASSPHRASE')]
    require(key.startswith('-----BEGIN ENCRYPTED PRIVATE KEY-----') and
            pgp.startswith('-----BEGIN PGP PRIVATE KEY BLOCK-----') and
            all(re.fullmatch('[A-Za-z0-9_-]{64}', p) for p in (password, pgp_password)),
            'Missing or malformed experimental signing secrets')
    check_stream()
    url = endpoint(kind)
    require(os.getuid() != 0 and os.uname().machine == 'x86_64', 'Use an unprivileged x86-64 runner')
    with tempfile.TemporaryDirectory(prefix='dakota-sign-', dir='/tmp') as tmp:
        root = Path(tmp)
        home = root / 'gpg'
        home.mkdir(mode=0o700)
        work = root / 'verify'
        work.mkdir(mode=0o700)
        ring = signer.trust(work)
        stem = signer.CERTS[kind]
        (root / (stem + '.key')).write_text(key.rstrip() + '\n')
        (root / (stem + '.passphrase')).write_text(password + '\n')
        unlock = root / 'metadata.passphrase'
        unlock.write_text(pgp_password + '\n')
        os.environ.update(GNUPGHOME=str(home), CREDENTIALS_DIRECTORY=tmp)
        try:
            signer.run('gpg', '--no-options', '--homedir', home, '--batch', '--no-tty',
                       '--pinentry-mode', 'loopback', '--passphrase-file', unlock, '--import',
                       input=pgp.encode(), stderr=subprocess.DEVNULL)
            signer.sign(kind, url, work, ring, metadata_password=unlock)
        finally:
            signer.run('gpgconf', '--homedir', home, '--kill', 'gpg-agent')


def checked_files(kind, ring):
    folder = signer.OUTPUT / kind
    require((folder / 'endpoint').read_text() == endpoint(kind) + '\n', 'Wrong generation endpoint')
    data = json.loads((folder / KINDS[kind]).read_bytes())
    if kind == 'catalog':
        compose.render(data, endpoint(kind))
        compose.check_host(data, data['entries'][0]['level'])
        for entry in data['entries']:
            image = folder / 'web' / f"{entry['id']}_{entry['version']}.raw"
            require(entry.get('size') == image.stat().st_size, f'Wrong catalog download size: {image.name}')
    web = folder / 'web'
    manifest.verify(kind, data, web, ring)
    expected = {}
    for line in manifest.listing(kind, data).decode().splitlines():
        digest, name = line.split(' *')
        expected[name] = digest
    require({p.name for p in web.iterdir()} == set(expected) | {'SHA256SUMS', 'SHA256SUMS.gpg'},
            'Unexpected download directory contents')
    for name in ('SHA256SUMS', 'SHA256SUMS.gpg', *expected):
        path = web / name
        require(path.is_file() and not path.is_symlink(), 'Expected a regular download object')
        with path.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        if name in expected:
            require(expected[name] == digest, f'Changed signed object: {name}')
        else:
            expected[name] = digest
    return expected


def verify_url(url, expected):
    # Check the bytes users actually receive, not just S3's multipart ETag.
    with tempfile.TemporaryFile() as payload:
        subprocess.run(['curl', '-qfsS', '--max-time', '600', '--retry', '3', '--retry-all-errors', url],
                       stdout=payload, check=True)
        payload.seek(0)
        require(hashlib.file_digest(payload, 'sha256').hexdigest() == expected,
                f'Public download differs from signed generation: {url}')


def publish():
    check_stream()
    destination = f'{pr_test.R2_BUCKET}/{prefix()}'
    remote = pr_test.rclone_environment(dict(os.environ))
    require(remote, 'Missing R2 credentials')
    for name in ('R2_ACCESS_KEY', 'R2_SECRET_KEY', 'R2_ENDPOINT'):
        os.environ.pop(name, None)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        ring = signer.trust(root)
        files = {kind: checked_files(kind, ring) for kind in KINDS}
        # The on-disk application cache is keyed by ID, SDK and version, not
        # generation. Refuse to publish different bytes under the same revision.
        level = json.loads((signer.OUTPUT / 'catalog/pins.json').read_bytes())['entries'][0]['level']
        pins = root / 'pins'
        pins.mkdir()
        for name, digest in files['catalog'].items():
            if name.endswith('.raw'):
                (pins / (name + '.sha256')).write_text(digest + '\n')
        registry = f'{pr_test.R2_BUCKET}/sysext-test/pins/{level}'
        pr_test.run(['rclone', 'copy', '--s3-no-check-bucket', '--immutable', '--checksum', str(pins), registry],
                    env=remote)
        pr_test.run(['rclone', 'check', '--s3-no-check-bucket', '--one-way', '--download', str(pins), registry],
                    env=remote)
        for kind in files:
            web = signer.OUTPUT / kind / 'web'
            pr_test.run(['rclone', 'copy', '--s3-no-check-bucket', '--immutable', '--checksum', str(web),
                         f'{destination}/{kind}'], env=remote)
    # Bind the credential-free readback step to the exact signed bytes we uploaded.
    with open(os.environ['GITHUB_OUTPUT'], 'a') as output:
        print('downloads=' + json.dumps(files, separators=(',', ':')), file=output)


def verify_downloads():
    check_stream()
    uploaded = json.loads(os.environ['UPLOADED_DOWNLOADS'])
    with tempfile.TemporaryDirectory() as tmp:
        ring = signer.trust(Path(tmp))
        files = {kind: checked_files(kind, ring) for kind in KINDS}
    require(files == uploaded, 'Signed downloads changed after upload')
    for kind, objects in files.items():
        for name, digest in objects.items():
            verify_url(endpoint(kind) + name, digest)


MODULAR = {'dakota': 'standard', 'dakota-ogc': 'ogc'}
BRIDGES = ('dakota', 'dakota-gaming', 'dakota-nvidia', 'dakota-nvidia-gaming')
SWITCH = ROOT / 'files/sysext-catalog/dakota-bridge-switch.service'


def image_checksums(image, tag):
    # Reconstruct the expected pins from the checked handoff, not the image.
    require(tag == 'sysext-test' and image in MODULAR or tag == 'sysext-bootstrap' and image in BRIDGES,
            'Unknown CI image')
    # Both sides run the same helper: the bridge to carry software over, the
    # modular host to manage it. Both verify application and graphics images.
    files = {'/etc/kernel/tries': b'2\n',
             '/usr/libexec/dakota-catalog': (ROOT / 'files/sysext-catalog/catalog.py').read_bytes()}
    if tag == 'sysext-bootstrap':
        # Each edition moves itself to the modular image that keeps its kernel.
        destination = 'dakota-ogc' if image.endswith('-gaming') else 'dakota'
        files['/usr/lib/systemd/system/dakota-bridge-switch.service'] = \
            SWITCH.read_text().replace('@IMAGE@', destination).encode()
        for path, name in [('/usr/libexec/', 'dakota-bridge-notify'),
                           ('/usr/lib/systemd/user/', 'dakota-bridge-notify.path'),
                           ('/usr/lib/systemd/user/', 'dakota-bridge-notify.service'),
                           ('/usr/share/applications/', 'org.projectbluefin.dakota.Migration.desktop')]:
            files[path + name] = (SWITCH.parent / name).read_bytes()
    else:
        kernel = MODULAR[image]
        metadata = json.loads((signer.OUTPUT / 'graphics/graphics.json').read_bytes())
        profile = graphics_profile.render(signer.TREES / kernel, kernel, metadata, endpoint('graphics'))
        files['/usr/lib/bootc/boot-images.d/graphics.toml'] = profile.encode()
        # Without these the open driver claims an NVIDIA card in the initramfs.
        files['/usr/lib/bootc/boot-images.d/graphics.kargs.toml'] = \
            (ROOT / 'files/nvidia-kargs/10-nvidia.toml').read_bytes()
        # And only for a card on the list from this generation's driver.
        devices = 'usr/lib/bootc/boot-images.d/graphics.devices'
        files['/' + devices] = (signer.TREES / kernel / 'host' / devices).read_bytes()
        pins = (signer.OUTPUT / 'catalog/pins.json').read_bytes()
        files['/usr/lib/dakota-catalog/catalog.json'] = pins
        rendered = compose.render(json.loads(pins), endpoint('catalog'))
        for name in ('prefetch.json', 'downloads.json'):
            files['/usr/lib/dakota-catalog/' + name] = rendered['dakota-catalog/' + name].encode()
    for role in ('graphics', 'catalog'):
        name = signer.CERTS[role] + '.crt'
        files['/usr/lib/verity.d/' + name] = (signer.TRUST / name).read_bytes()
    return ''.join(f'{hashlib.sha256(data).hexdigest()}  {path}\n' for path, data in files.items())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=[*KINDS, 'check-patches', 'publish', 'verify-downloads', 'check-image'])
    args = parser.parse_args()
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if args.action == 'check-patches':
        check_patches()
    elif args.action == 'publish':
        publish()
    elif args.action == 'verify-downloads':
        verify_downloads()
    elif args.action == 'check-image':
        image = os.environ['BUILD_IMAGE_NAME']
        checksums = image_checksums(image, os.environ['TAG'])
        subprocess.run(['sudo', 'podman', 'run', '--rm', '--pull=never', '--network=none', '--read-only',
                        '--entrypoint=/usr/bin/sha256sum', '-i', f'localhost/{image}:latest', '--strict', '-c', '-'],
                       input=checksums, text=True, check=True)
    else:
        sign(args.action)


if __name__ == '__main__':
    main()
