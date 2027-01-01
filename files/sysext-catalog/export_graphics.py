"""Export reviewed graphics build inputs, never signing or publishing them."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / '.build-sysext-graphics'
TARGET = 'sysext/graphics.bst'


def fingerprint(root):
    # Include paths, modes and link destinations. Do not follow /run targets
    # or include checkout times, local uid/gid, or absolute checkout paths.
    if root.is_symlink() or not root.is_dir():
        raise ValueError(f'Missing graphics tree: {root}')
    digest = hashlib.sha256()
    for path in sorted(root.rglob('*')):
        mode = path.lstat().st_mode
        if stat.S_ISLNK(mode):
            content = os.readlink(path)
        elif stat.S_ISREG(mode):
            with path.open('rb') as stream:
                content = hashlib.file_digest(stream, 'sha256').hexdigest()
        elif stat.S_ISDIR(mode):
            content = None
        else:
            raise ValueError(f'Unexpected file: {path}')
        record = [str(path.relative_to(root)), mode, content]
        digest.update((json.dumps(record) + '\n').encode())
    return digest.hexdigest()


def describe(root):
    result = {}
    for variant in ('standard', 'ogc'):
        path = root / variant
        abi = (path / 'modules/usr/lib/kernel-abi').read_text().strip()
        if not abi or ('-ogc' in abi) != (variant == 'ogc'):
            raise ValueError(f'Wrong kernel for {variant}: {abi}')
        for part in ('modules', 'boot'):
            kernel, = (path / part / 'usr/lib/modules').iterdir()
            if kernel.name != abi:
                raise ValueError(f'Inconsistent {variant} {part} ABI')
        runtime = fingerprint(path / 'runtime')
        if variant == 'ogc' and runtime != result['runtime']:
            raise ValueError('The two kernel builds produced different NVIDIA runtimes')
        result['runtime'] = runtime
        result[variant] = dict(kernel=abi, **{part: fingerprint(path / part)
                                            for part in ('modules', 'boot', 'host')})
    return result


def export(*, signed=False):
    if os.path.lexists(OUTPUT):
        raise ValueError(f'Move {OUTPUT} aside before exporting another set')
    from build import run
    with tempfile.TemporaryDirectory(dir=ROOT, prefix='.build-sysext-') as tmp:
        root = Path(tmp)
        result = root / 'inputs'
        result.mkdir(mode=0o700)
        for variant in ('standard', 'ogc'):
            flags = ['just', 'bst', '-o', 'sysext_test', variant]
            if signed:
                # Checkout only. The protected Secure Boot pass owns module signing.
                flags += ['-o', 'sysext_experimental', 'true', '-o', 'secure_boot_signing', 'true']
            else:
                run(*flags, 'build', TARGET)
            run(*flags, 'artifact', 'checkout', '--no-integrate', '--deps', 'none', '--directory',
                '/src/' + str((result / variant).relative_to(ROOT)), TARGET)
        data = describe(result)
        (result / 'standard/runtime').rename(result / 'runtime')
        # Only one copy leaves the private staging area.
        (result / 'ogc/runtime').rename(root / 'duplicate')
        (result / 'trees.json').write_text(json.dumps(data, indent=2) + '\n')
        result.rename(OUTPUT)
    print(f'Graphics trees for DDI signing: {OUTPUT}')


if __name__ == '__main__':
    os.umask(0o022)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--signed', action='store_true', help='check out existing Secure Boot build artifacts only')
    export(signed=parser.parse_args().signed)
