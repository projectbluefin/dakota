#!/usr/bin/env python3
"""Assemble a local graphics VM ISO. Never import a registry image or overwrite a previous build."""
import argparse
import os
from pathlib import Path
import shutil
import tempfile

import live_iso

ROOT = live_iso.ROOT
MEDIA = ROOT / '.build-sysext-boot'


def build(kernel):
    if (kernel not in ('standard', 'ogc') or os.getuid() == 0 or MEDIA.is_symlink()
            or (ROOT / '.build-sysext/endpoint').read_text().strip() != 'https://127.0.0.1:5188/'):
        raise ValueError('Use an unprivileged builder and the loopback VM catalog')
    target = MEDIA / kernel
    if os.path.lexists(target):
        raise ValueError(f'Move {target} aside before building a new ISO')
    live_iso.run(['python3', '-B', 'files/sysext-catalog/sign_graphics.py', '--check'])
    flags = ('-o', 'sysext_test', kernel, '-o', 'sysext_fresh', 'true', '-o', 'sysext_graphics', 'true')
    live_iso.run(['just', 'bst', *flags, 'build', 'oci/bluefin.bst', 'iso/tools.bst'])
    with tempfile.TemporaryDirectory(dir=ROOT, prefix='.build-sysext-') as tmp:
        workspace = Path(tmp)
        live_iso.run(['just', 'bst', *flags, 'artifact', 'checkout', '--no-integrate', '--deps', 'none',
                      '--directory', f'/src/{workspace.name}/image', 'oci/bluefin.bst'])
        graphics = workspace / 'work/graphics'
        graphics.mkdir(parents=True)
        for src, dest in [(kernel, 'modules'), ('runtime', 'runtime')]:
            shutil.copyfile(MEDIA / 'web' / (src + '.raw'), graphics / (dest + '.raw'))
        out = workspace / 'out'
        out.mkdir()
        live_iso.run(live_iso.sandbox_command(f'localhost/dakota-{kernel}:offline', graphics=True,
                                              workspace=workspace, options=flags))
        out.rename(target)
    print(f'Isolated VM only: {target}/dakota-live.iso')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kernel', choices=['standard', 'ogc'])
    build(parser.parse_args().kernel)
