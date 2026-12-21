"""Build a local, disposable catalog. Never accept a release key or publish anything."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import tempfile

import catalog
import compose

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / '.build-sysext'


def run(*args, **kwargs):
    subprocess.run(args, check=True, cwd=ROOT, **kwargs)


def checkout(items, work):
    targets = [f"sysext/{item['id']}.bst" for item in items]
    run('just', 'bst', 'build', *targets)
    for item, target in zip(items, targets):
        name = item['id']
        tree = work / name
        run('just', 'bst', 'artifact', 'checkout', '--no-integrate', '--deps', 'none',
            '--directory', '/src/' + str(tree.relative_to(ROOT)), target)
    inspect_trees(items, work)


def inspect_trees(items, work):
    seen = set()
    for item in items:
        name = item['id']
        tree = work / name
        catalog.require(tree.is_dir() and not tree.is_symlink(), f'Missing tree for {name}')
        marker = tree / 'usr/lib/extension-release.d' / f'extension-release.{name}'
        fields = dict(line.split('=', 1) for line in marker.read_text().splitlines())
        item.update(level=fields['SYSEXT_LEVEL'], version=fields['SYSEXT_VERSION_ID'])
        catalog.require(catalog.VERSION.fullmatch(item['version']) and catalog.VERSION.fullmatch(item['level']),
                        f'Invalid release for {name}')
        seen.update(catalog.Selection(item).inspect(tree, seen, checkout=True))


def export_catalog():
    output = ROOT / '.build-sysext-catalog'
    catalog.require(not os.path.lexists(output), f'Move {output} aside before exporting')
    os.umask(0o022)
    with tempfile.TemporaryDirectory(dir=ROOT, prefix='.build-sysext-') as tmp:
        trees = Path(tmp) / 'trees'
        trees.mkdir(mode=0o700)
        checkout(compose.entries(), trees)
        trees.rename(output)


def sign_images(trees, output, private, *, identity, certificate, keyring):
    # All BuildStream processes have exited. Only the public files below
    # may be consumed by the host element. Never use the caller's keyring.
    env = dict(os.environ, GNUPGHOME=str(private), SOURCE_DATE_EPOCH='0',
               SYSTEMD_REPART_MKFS_OPTIONS_EROFS='--all-root -zzstd,level=7 -C65536')
    key = private / 'verity.key'
    cert = output / certificate
    ring = output / keyring
    web = output / 'web'
    web.mkdir()
    run('openssl', 'req', '-x509', '-newkey', 'rsa:3072', '-nodes', '-quiet', '-days', '7',
        '-subj', '/CN=' + identity, '-keyout', key, '-out', cert, env=env)
    sums = web / 'SHA256SUMS'
    pins = {}
    with sums.open('x') as stream:
        for name, tree in trees.items():
            raw = web / name
            run('systemd-repart', '--offline=yes', '--make-ddi=sysext', '--copy-source', tree,
                '--private-key', key, '--certificate', cert, raw, env=env)
            with raw.open('rb') as src:
                digest = hashlib.file_digest(src, 'sha256').hexdigest()
            stream.write(f'{digest} *{name}\n')
            pins[name] = dict(sha256=digest, size=raw.stat().st_size)
    gpg = ['gpg', '--no-options', '--homedir', private, '--batch', '--pinentry-mode', 'loopback',
           '--passphrase', '']
    signature = web / 'SHA256SUMS.gpg'
    try:
        run(*gpg, '--quick-generate-key', identity, 'rsa3072', 'sign', '7d', env=env)
        run(*gpg, '--output', ring, '--export', env=env)
        run(*gpg, '--output', signature, '--detach-sign', sums, env=env)
        run('gpgv', '--keyring', ring, signature, sums, env=env)
    finally:
        run('gpgconf', '--homedir', private, '--kill', 'gpg-agent', env=env)
    return pins


def sign(items, work, output, private):
    trees = {f"{item['id']}_{item['version']}.raw": work / item['id'] for item in items}
    pins = sign_images(trees, output, private, identity='Dakota disposable catalog test',
                       certificate='catalog.crt', keyring='import-pubring.gpg')
    for item, name in zip(items, trees, strict=True):
        item.update(sha256=pins[name]['sha256'], size=pins[name]['size'])


def build(endpoint):
    compose.validate_endpoint(endpoint)
    catalog.require(not os.path.lexists(OUTPUT), f'Move {OUTPUT} aside before generating new test trust')
    items = compose.entries()
    previous = os.umask(0o022)
    try:
        assemble(items, endpoint)
    finally:
        os.umask(previous)
    for item in items:
        print(f"{item['name']} {item['version']} · {item['level']} · {item['sha256']}")
    print(f'Local test media: {OUTPUT}/web (not published)')


def assemble(items, endpoint):
    with tempfile.TemporaryDirectory(dir=ROOT, prefix='.build-sysext-') as tmp:
        work = Path(tmp)
        checkout(items, work)
        os.umask(0o077)
        output = work / 'catalog'
        output.mkdir()
        with tempfile.TemporaryDirectory(dir='/tmp', prefix='dakota-sysext-') as keys:
            sign(items, work, output, Path(keys))
        data = dict(schema=1, entries=items)
        compose.render(data, endpoint)
        (output / 'pins.json').write_text(json.dumps(data, indent=2) + '\n')
        (output / 'endpoint').write_text(endpoint + '\n')
        (output / 'arch').write_text(platform.machine() + '\n')
        output.rename(OUTPUT)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('endpoint', nargs='?', help='HTTPS directory on the isolated test network')
    action.add_argument('--export', action='store_true', help='only export unsigned catalog trees')
    args = parser.parse_args()
    try:
        if args.export:
            export_catalog()
        else:
            build(args.endpoint)
    except (OSError, ValueError) as error:
        parser.error(str(error))
