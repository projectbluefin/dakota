"""Sign one approved, local experimental generation. No BST, vault or network access."""
import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import tempfile
import time

from build import ROOT, inspect_trees
from catalog import require
import compose
from export_graphics import OUTPUT as TREES, fingerprint
from graphics import MODULES
import manifest
from sign_graphics import check_trees

TRUST = ROOT / 'files/sysext-trust'
BOOT_CERT = ROOT / 'files/boot-keys/modules/linux-module-cert.crt'
CATALOG = ROOT / '.build-sysext-catalog'
OUTPUT = ROOT / '.build-sysext-experimental'
CERTS = {'catalog': 'dakota-sysext', 'graphics': 'dakota-deployment-images'}
METADATA = 'F4535EC2B9E0AB58973BAAFD91B9C1526DFDB698'
REPART = ('systemd-repart', '--offline=yes', '--json=short',
          '--definitions=/usr/lib/systemd/repart/definitions/sysext.repart.d')


def run(*args, **kwargs):
    return subprocess.run(args, stdout=subprocess.PIPE, check=True, **kwargs).stdout


def trust(work):
    run('sha256sum', '--check', '--strict', 'SHA256SUMS', cwd=TRUST)
    for stem in CERTS.values():
        cert = TRUST / (stem + '.crt')
        run('openssl', 'verify', '-check_ss_sig', '-CAfile', cert, cert)
        print(stem, run('openssl', 'x509', '-in', cert, '-noout', '-sha256', '-fingerprint', '-enddate').decode().strip())
    # Only the committed public key, never the caller's default keyring.
    gpg = ['gpg', '--no-options', '--batch', '--homedir', work, '--no-autostart', '--no-auto-key-retrieve']
    run(*gpg, '--import', TRUST / 'dakota-update-metadata.asc')
    rows = [line.split(':') for line in run(*gpg, '--with-colons', '--check-sigs').decode().splitlines()]
    expiry = metadata_expiry(rows, time.time())
    print('OpenPGP', METADATA, time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime(expiry)))
    ring = work / 'metadata.gpg'
    ring.write_bytes(run(*gpg, '--export', METADATA))
    return ring


def metadata_expiry(rows, now):
    key, = [row for row in rows if row[0] == 'pub']
    require([row[9] for row in rows if row[0] == 'fpr'] == [METADATA] and 's' in key[11]
            and key[1] not in ('r', 'e', 'd', 'i') and int(key[5]) <= now < int(key[6])
            and any(row[:2] == ['sig', '!'] and row[12] == METADATA for row in rows),
            'Invalid, expired or unexpected metadata identity')
    return int(key[6])


def verify_cms(cert, signature, content, work):
    # Only accept the designated certificate, not an embedded signer or the system CA set.
    cms = work / 'signature.der'
    cms.write_bytes(signature)
    run('openssl', 'cms', '-verify', '-binary', '-inform', 'DER', '-in', cms, '-nointern',
        '-certfile', cert, '-CAfile', cert, '-no-CApath', '-no-CAstore', '-purpose', 'any',
        '-content', '/dev/stdin', '-out', os.devnull, input=content)


def verify_module(path, work):
    # Linux sign-file appends DER, a 12-byte module_signature header and the magic.
    raw = run('zstd', '-dc', path)
    magic = b'~Module signature appended~\n'
    require(raw.endswith(magic), f'Unsigned NVIDIA module: {path.name}')
    body = raw[:-len(magic)]
    size = int.from_bytes(body[-4:], 'big')
    require(body[-12:-4] == b'\0\0\x02' + bytes(5) and 0 < size < len(body) - 12,
            f'Invalid module signature: {path.name}')
    verify_cms(BOOT_CERT, body[-12-size:-12], body[:-12-size], work)


def inputs(kind, work):
    if kind == 'catalog':
        items = compose.entries()
        inspect_trees(items, CATALOG)
        return ({f"{i['id']}_{i['version']}.raw": CATALOG / i['id'] for i in items},
                dict(schema=1, entries=items))
    expected = json.loads((TREES / 'trees.json').read_bytes())
    check_trees(TREES, expected)
    trees = {'runtime.raw': TREES / 'runtime'}
    for kernel in ('standard', 'ogc'):
        tree = TREES / kernel / 'modules'
        abi = expected[kernel]['kernel']
        directory = tree / 'usr/lib/modules' / abi / 'kernel/drivers/video'
        modules = {directory / f'{name}.ko.zst' for name in MODULES}
        require(set(tree.rglob('*.ko*')) == modules, 'Unexpected NVIDIA module set')
        for path in sorted(modules):
            require(path.is_file() and not path.is_symlink(), 'Expected regular NVIDIA modules')
            verify_module(path, work)
            require(run('modinfo', '-F', 'vermagic', path).decode().split()[0] == abi, 'Wrong module ABI')
        trees[kernel + '.raw'] = tree
    return trees, dict(trees=expected)


def credentials(kind):
    # Only reference protected, externally provisioned files. No secret values
    # in arguments, environment, project paths, signing output or BuildStream.
    def external(name):
        require(os.environ.get(name), f'Set {name} to an isolated signing directory')
        path = Path(os.environ[name]).resolve(strict=True)
        require(path.is_dir() and not path.is_relative_to(ROOT) and not path.stat().st_mode & 0o077,
                f'{name} must be private and outside the checkout')
        return path
    folder = external('CREDENTIALS_DIRECTORY')
    home = external('GNUPGHOME')

    def file(name):
        path = folder / name
        require(path.is_file() and not path.is_symlink() and not path.stat().st_mode & 0o077,
                f'Missing or unsafe credential: {name}')
        return path

    return file(CERTS[kind] + '.key'), file(CERTS[kind] + '.passphrase'), home


def image(tree, raw, cert, key, password, work):
    # Reserve the signature partition using systemd's own sysext definitions.
    # OpenSSL handles the encrypted PKCS#8 file; repart sees no private input.
    env = dict(os.environ, SOURCE_DATE_EPOCH='0',
               SYSTEMD_REPART_MKFS_OPTIONS_EROFS='--all-root -zzstd,level=7 -C65536')
    # Random partition IDs would invalidate a cached revision on every CI run.
    seed = '--seed=' + fingerprint(tree)[:32]
    parts = json.loads(run(*REPART, seed, '--empty=create', '--size=auto', '--copy-source', tree,
                           '--defer-partitions=root-verity-sig', raw, env=env))
    digest = parts[0]['roothash']
    require(re.fullmatch('[0-9a-f]{64}', digest), 'Unexpected verity root hash')
    signature = work / 'root.p7s'
    run('openssl', 'smime', '-sign', '-binary', '-noattr', '-md', 'sha256', '-outform', 'DER',
        '-signer', cert, '-inkey', key, '-passin', 'file:' + str(password), '-out', signature,
        input=digest.encode('ascii'))
    root, verity, sig = json.loads(run(*REPART, seed, '--dry-run=no', '--certificate', cert,
                                      f'--join-signature={digest}:{signature}', raw, env=env))
    require([p['type'] for p in (root, verity, sig)] ==
            ['root-x86-64', 'root-x86-64-verity', 'root-x86-64-verity-sig'], 'Unexpected DDI layout')
    # Verify what will actually be served, not just the detached signature.
    data = work / 'data.erofs'
    try:
        with raw.open('rb') as stream:
            stream.seek(sig['offset'])
            embedded = json.loads(stream.read(sig['raw_size']).rstrip(b'\0'))
            require(embedded['rootHash'] == digest, 'Wrong embedded root hash')
            verify_cms(cert, base64.b64decode(embedded['signature'], validate=True), digest.encode('ascii'), work)
            stream.seek(root['offset'])
            with data.open('wb') as out:
                remaining = root['raw_size']
                while remaining > 0:
                    chunk = stream.read(min(remaining, 1024 * 1024))
                    require(chunk, 'Short DDI data partition')
                    remaining -= out.write(chunk)
        run('veritysetup', 'verify', '--hash-offset', str(verity['offset']), data, raw, digest)
    finally:
        data.unlink(missing_ok=True)
    with raw.open('rb') as stream:
        return dict(size=raw.stat().st_size, sha256=hashlib.file_digest(stream, 'sha256').hexdigest())


def sign(kind, endpoint, work, ring, *, metadata_password=None):
    compose.validate_endpoint(endpoint)
    target = OUTPUT / kind
    require(not OUTPUT.is_symlink() and not os.path.lexists(target), 'Refusing to overwrite an existing generation')
    trees, metadata = inputs(kind, work)
    key, password, home = credentials(kind)
    cert = TRUST / (CERTS[kind] + '.crt')
    OUTPUT.mkdir(mode=0o700, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=OUTPUT) as tmp:
        stage = Path(tmp) / kind
        web = stage / 'web'
        web.mkdir(parents=True)
        def sign_one(item):
            name, tree = item
            # Keep per-image scratch files (including data.erofs) off /tmp tmpfs.
            with tempfile.TemporaryDirectory(dir=tmp, prefix='img-') as scratch:
                return name, image(tree, web / name, cert, key, password, Path(scratch))

        workers = max(1, min(len(trees), os.cpu_count() or 1))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            built = dict(pool.map(sign_one, trees.items()))
        pins = {name: built[name] for name in trees}
        if kind == 'catalog':
            for item, pin in zip(metadata['entries'], pins.values(), strict=True):
                item.update(sha256=pin['sha256'], size=pin['size'])
            compose.render(metadata, endpoint)
            (stage / 'arch').write_text('x86_64\n')
            filename = 'pins.json'
        else:
            check_trees(TREES, metadata['trees'])
            metadata['pins'] = pins
            filename = 'graphics.json'
        (stage / filename).write_text(json.dumps(metadata, indent=2) + '\n')
        (stage / 'endpoint').write_text(endpoint + '\n')
        sums = web / 'SHA256SUMS'
        sums.write_bytes(manifest.listing(kind, metadata))
        unlock = [] if metadata_password is None else [
            '--pinentry-mode', 'loopback', '--passphrase-file', metadata_password]
        run('gpg', '--no-options', '--homedir', home, '--batch', '--no-auto-key-retrieve', *unlock,
            '--local-user', METADATA + '!', '--output', web / 'SHA256SUMS.gpg', '--detach-sign', sums)
        manifest.verify(kind, metadata, web, ring)
        stage.rename(target)
    print(f'Verified local generation: {target} (not published)')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kind', choices=('trust', 'catalog', 'graphics'))
    parser.add_argument('endpoint', nargs='?')
    args = parser.parse_args()
    if (args.kind == 'trust') != (args.endpoint is None):
        parser.error('Provide an HTTPS generation directory only when signing')
    os.umask(0o077)
    with tempfile.TemporaryDirectory(dir='/tmp', prefix='dakota-verify-') as tmp:
        work = Path(tmp)
        ring = trust(work)
        if args.kind != 'trust':
            require(os.getuid() != 0 and platform.machine() == 'x86_64', 'Use an unprivileged x86-64 signer')
            sign(args.kind, args.endpoint, work, ring)


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        raise SystemExit(str(error)) from None
