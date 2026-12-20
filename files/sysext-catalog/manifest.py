"""Check the exact systemd download listing against the OS pins at build time."""
import json
from pathlib import Path
import re
import subprocess
import sys

GRAPHICS = ('runtime.raw', 'standard.raw', 'ogc.raw')


def listing(kind, data):
    if kind == 'graphics':
        pins = data['pins']
        if set(pins) != set(GRAPHICS):
            raise ValueError('Expected one runtime and both kernel images')
        files = [(name, pins[name]['sha256']) for name in GRAPHICS]
    elif kind == 'catalog':
        files = [(f"{item['id']}_{item['version']}.raw", item['sha256']) for item in data['entries']]
    else:
        raise ValueError('Unknown manifest')
    if not files or len({name for name, _ in files}) != len(files):
        raise ValueError('Empty or duplicate manifest')
    for name, digest in files:
        if not re.fullmatch(r'[a-z][a-z0-9_.-]*\.raw', name) or not re.fullmatch('[a-f0-9]{64}', digest):
            raise ValueError('Invalid manifest entry')
    return ''.join(f'{digest} *{name}\n' for name, digest in files).encode('ascii')


def verify(kind, data, folder, keyring):
    sums = folder / 'SHA256SUMS'
    if sums.read_bytes() != listing(kind, data):
        raise ValueError('Signed listing does not match image pins')
    subprocess.run(['gpgv', '--keyring', keyring.resolve(strict=True), folder / 'SHA256SUMS.gpg', sums], check=True)


if __name__ == '__main__':
    kind, metadata, ring = sys.argv[1:]
    verify(kind, json.loads(Path(metadata).read_bytes()), Path.cwd(), Path(ring))
