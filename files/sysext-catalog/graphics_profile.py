"""Bind a fresh VM's OS fragments to its own signed graphics generation."""
import json
from pathlib import Path
import re
import sys

from export_graphics import fingerprint


def render(root, kernel, manifest):
    if kernel not in ('standard', 'ogc'):
        raise ValueError('Invalid graphics kernel')
    expected = manifest['trees'][kernel]
    for part in ('host', 'boot'):
        if fingerprint(root / part) != expected[part]:
            raise ValueError(f'Wrong graphics generation for {kernel} {part}')
    abi, = (root / 'boot/usr/lib/modules').iterdir()
    if abi.name != expected['kernel'] or ('-ogc' in abi.name) != (kernel == 'ogc'):
        raise ValueError('Wrong graphics kernel ABI')
    lines = []
    for name, file in [('modules', kernel + '.raw'), ('runtime', 'runtime.raw')]:
        pin = manifest['pins'][file]
        if (type(pin['size']) is not int or pin['size'] <= 0 or
                not re.fullmatch('[a-f0-9]{64}', pin['sha256'])):
            raise ValueError(f'Invalid pin for {name}')
        lines.extend([f'[{name}]', f'url = "https://127.0.0.1:5188/graphics/{file}"',
                      f'size = {pin["size"]}', f'sha256 = "{pin["sha256"]}"'])
    return '\n'.join(lines) + '\n'


def runtime_config(host):
    # These directories are enumerated even without a GPU. Don't leave
    # dangling configuration files or service dependencies on plain boots.
    # tmpfiles C skips absent sources; /run survives the switch to real root.
    lib = host / 'usr/lib'
    rules = []
    for directory, image in [('modprobe.d', 'modules'), ('modules-load.d', 'modules'),
                             ('systemd/system', 'runtime')]:
        for path in sorted((lib / directory).rglob('*')):
            if not path.is_symlink() and path.is_dir():
                continue
            name = path.relative_to(lib)
            source = Path('/run/bootc/images') / image / 'usr/lib' / name
            if (not re.fullmatch(r'[a-zA-Z0-9_./-]+', str(name)) or not path.is_symlink()
                    or path.readlink() != source):
                raise ValueError(f'Unexpected graphics configuration: {name}')
            rules.append(f'C /run/{name} - - - - {source}\n')
            path.unlink()
    return ''.join(rules)


if __name__ == '__main__':
    print(render(Path.cwd(), sys.argv[1], json.loads(Path('graphics.json').read_bytes())), end='')
    Path('graphics.conf').write_text(runtime_config(Path('host')))
