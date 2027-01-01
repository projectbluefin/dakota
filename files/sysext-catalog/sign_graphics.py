"""Sign the exported graphics trees for offline VMs only. No external key input."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import tempfile

from build import ROOT, run, sign_images
from export_graphics import OUTPUT as TREES, fingerprint

OUTPUT = ROOT / '.build-sysext-boot'


def check_trees(root, expected):
    if fingerprint(root / 'runtime') != expected['runtime']:
        raise ValueError('NVIDIA runtime changed after export')
    for kernel in ('standard', 'ogc'):
        for part in ('modules', 'boot', 'host'):
            if fingerprint(root / kernel / part) != expected[kernel][part]:
                raise ValueError(f'{kernel} {part} changed after export')
        abi = (root / kernel / 'modules/usr/lib/kernel-abi').read_text().strip()
        if abi != expected[kernel]['kernel'] or ('-ogc' in abi) != (kernel == 'ogc'):
            raise ValueError(f'Wrong kernel for {kernel}')


def check(output):
    web = output / 'web'
    listing = web / 'SHA256SUMS'
    run('gpgv', '--keyring', output / 'graphics.gpg', web / 'SHA256SUMS.gpg', listing)
    run('openssl', 'x509', '-in', output / 'graphics.crt', '-noout', '-checkend', '0')
    manifest = json.loads((output / 'graphics.json').read_bytes())
    check_trees(TREES, manifest['trees'])
    expected = []
    for name in ('runtime.raw', 'standard.raw', 'ogc.raw'):
        raw = web / name
        if raw.is_symlink() or not raw.is_file():
            raise ValueError(f'Missing graphics image: {name}')
        with raw.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        if manifest['pins'][name] != dict(sha256=digest, size=raw.stat().st_size):
            raise ValueError(f'Wrong graphics image: {name}')
        expected.append(f'{digest} *{name}\n')
    if listing.read_text() != ''.join(expected):
        raise ValueError('Signed graphics listing does not match the OS pins')


def sign():
    if os.getuid() == 0 or platform.machine() != 'x86_64':
        raise ValueError('Run as an unprivileged x86-64 VM builder')
    if os.path.lexists(OUTPUT):
        raise ValueError(f'Move {OUTPUT} aside before signing a new generation')
    expected = json.loads((TREES / 'trees.json').read_bytes())
    check_trees(TREES, expected)
    with tempfile.TemporaryDirectory(dir=ROOT, prefix='.build-sysext-') as tmp:
        out = Path(tmp) / 'signed'
        out.mkdir(mode=0o700)
        trees = {'runtime.raw': TREES / 'runtime', 'standard.raw': TREES / 'standard/modules',
                 'ogc.raw': TREES / 'ogc/modules'}
        # No BuildStream invocation while either key exists. Discard both
        # identities before exposing even the public build inputs.
        with tempfile.TemporaryDirectory(dir='/tmp', prefix='dakota-graphics-') as keys:
            pins = sign_images(trees, out, Path(keys), identity='Dakota disposable graphics VM',
                               certificate='graphics.crt', keyring='graphics.gpg')
        (out / 'graphics.json').write_text(json.dumps(dict(trees=expected, pins=pins), indent=2) + '\n')
        check(out)
        out.rename(OUTPUT)
    print(f'Disposable signed graphics for isolated VMs only: {OUTPUT}')


if __name__ == '__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='check existing VM media without signing')
    if parser.parse_args().check:
        check(OUTPUT)
    else:
        sign()
