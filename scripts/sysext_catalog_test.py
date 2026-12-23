#!/usr/bin/env python3
"""Run the twelve-entry catalog in a disposable live guest, never on the host."""
import argparse
from pathlib import Path
import os
import shutil
import struct
import subprocess
import tempfile

import iso_smoke_boot as smoke

ROOT = Path(__file__).resolve().parents[1]
MEDIA = ROOT / '.build-sysext'


def tiny_model():
    """A synthetic one-block GGUF v3. Constant embeddings predict X, not EOS."""
    def pack(fmt, *values):
        return struct.pack('<' + fmt, *values)

    def string(text):
        raw = text.encode()
        return pack('Q', len(raw)) + raw

    vocab = ['<unk>', '<s>', '</s>', 'X', '▁'] + [f'<0x{i:02X}>' for i in range(256)]
    metadata = {
        'general.architecture': pack('I', 8) + string('llama'),
        'llama.attention.layer_norm_rms_epsilon': pack('If', 6, 1e-5),
        'tokenizer.ggml.model': pack('I', 8) + string('llama'),
        'tokenizer.ggml.tokens': pack('IIQ', 9, 8, len(vocab)) + b''.join(map(string, vocab)),
        'tokenizer.ggml.scores': pack('IIQ', 9, 6, len(vocab)) + bytes(4 * len(vocab)),
        'tokenizer.ggml.token_type': pack('IIQ', 9, 5, len(vocab)) +
            pack(f'{len(vocab)}i', 2, 3, 3, 1, 1, *([6] * 256)),
    }
    for key, value in {'context_length': 512, 'embedding_length': 32, 'block_count': 1,
                       'feed_forward_length': 64, 'attention.head_count': 1}.items():
        metadata['llama.' + key] = pack('II', 4, value)
    headers = bytearray()
    data = bytearray()
    tensors = {'token_embd': (32, len(vocab)), 'output': (32, len(vocab)), 'output_norm': (32,),
               'blk.0.attn_norm': (32,), 'blk.0.ffn_norm': (32,),
               'blk.0.ffn_gate': (32, 64), 'blk.0.ffn_up': (32, 64), 'blk.0.ffn_down': (64, 32)}
    for key in ('q', 'k', 'v', 'output'):
        tensors['blk.0.attn_' + key] = (32, 32)
    for name, shape in tensors.items():
        headers += string(name + '.weight') + pack(f'I{len(shape)}QIQ', len(shape), *shape, 0, len(data))
        for row in range(shape[-1] if len(shape) == 2 else 1):
            one = name == 'token_embd' or name.endswith('_norm') or (name == 'output' and row == 3)
            data += pack('f', float(one)) * shape[0]
    header = pack('4sIQQ', b'GGUF', 3, len(tensors), len(metadata))
    header += b''.join(string(k) + v for k, v in metadata.items()) + headers
    return header + bytes(-len(header) % 32) + data


def test_guest(iso, work, desktop=False, graphics=None):
    if (MEDIA / 'endpoint').read_text().strip() != 'https://127.0.0.1:5188/':
        raise ValueError('The offline guest requires the loopback test catalog')
    # Attach only catalog objects and synthetic test data. No signing keys,
    # host directories, writable host devices or access to the host network.
    files = work / 'files'
    files.mkdir()
    files.chmod(0o755)
    model = files / 'tiny.gguf'
    model.write_bytes(tiny_model())
    model.chmod(0o644)
    web = files / 'web'
    web.mkdir()
    for path in (MEDIA / 'web').iterdir():
        if (path.is_symlink() or not path.is_file()
                or not (path.suffix == '.raw' or path.name in ('SHA256SUMS', 'SHA256SUMS.gpg'))):
            raise ValueError(f'Unexpected catalog object: {path.name}')
        shutil.copyfile(path, web / path.name)
    if graphics:
        # The graphics payloads must come exclusively from the ISO.
        for name in ('SHA256SUMS', 'SHA256SUMS.gpg'):
            source = ROOT / '.build-sysext-boot/web' / name
            if source.is_symlink() or not source.is_file():
                raise ValueError(f'Missing graphics listing: {name}')
            shutil.copyfile(source, files / name)
    disk = work / 'media.erofs'
    subprocess.run(['mkfs.erofs', '--all-root', '-T0', disk, files], check=True)
    unit = '''[Unit]
ConditionVirtualization=kvm
After=display-manager.service systemd-sysext.service
[Service]
Type=simple
LoadCredential=checks
StandardOutput=file:/dev/ttyS0
StandardError=inherit
Environment=SYSTEMD_PAGER=cat SYSTEMD_COLORS=0
ExecStart=/bin/bash %d/checks
'''
    if graphics:
        unit += f'Environment=GRAPHICS_EXPECTED={graphics}\n'
    if desktop:
        unit += 'Environment=CATALOG_DESKTOP=1\n'
    else:
        unit += 'ExecStopPost=/usr/bin/systemctl --no-block poweroff\n'
    items = {'systemd.extra-unit.catalog-test.service': unit,
             'systemd.unit-dropin.graphical.target': '[Unit]\nWants=catalog-test.service\n',
             'checks': Path(__file__).with_name('sysext_catalog_guest.sh').read_text()}
    code, template = smoke.firmware()
    variables = work / 'vars.fd'
    shutil.copyfile(template, variables)
    log = work / 'serial.log'
    extra = ['-drive', f'if=none,id=catalog,format=raw,readonly=on,file={disk}',
             '-device', 'virtio-blk-pci,drive=catalog,serial=catalog-test']
    if graphics == 'selected':
        # Synthetic PCI attributes only while the live selection hook runs.
        # The display stays virtio. No passthrough and no bootc override.
        extra.extend(['-vga', 'none', '-device', 'virtio-vga,addr=0x9'])
        dev = '/sys/bus/pci/devices/0000:00:09.0'
        items['systemd.unit-dropin.dakota-live-sprout.service'] = f'''[Service]
ExecStartPre=/usr/bin/bash -ec 'echo 0x10de >/run/vendor; echo 0x030200 >/run/pci-class; mount --bind /run/vendor {dev}/vendor; mount --bind /run/pci-class {dev}/class'
ExecStartPost=/usr/bin/bash -ec 'umount {dev}/vendor; umount {dev}/class'
'''
    command = smoke.command(iso, 'usb', code, variables, log, extra, items)
    if desktop:
        # Use QEMU's normal local window; never start a VNC or SPICE listener.
        command[command.index('-display') + 1] = 'gtk'
        command.extend(['-vga', 'virtio', '-device', 'qemu-xhci', '-device', 'usb-tablet'])
        print('Open Control Center → Features → System Extensions. Power off the guest to exit.', flush=True)
    try:
        subprocess.run(command, check=True, timeout=None if desktop else 720)
    finally:
        output = log.read_text(errors='replace') if log.exists() else ''
        print(output)
    marker = 'CATALOG_READY' if desktop else 'CATALOG_PASS'
    if marker not in output.splitlines():
        raise SystemExit('catalog guest failed')
    if graphics and not any(line.startswith(f'GRAPHICS_PASS {graphics} ') for line in output.splitlines()):
        raise SystemExit('missing graphics selection result')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('iso', type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--desktop', action='store_true', help='open a local guest window instead of running probes')
    mode.add_argument('--graphics', choices=['plain', 'selected'], help='test signed offline graphics selection')
    args = parser.parse_args()
    os.umask(0o077)
    if os.getuid() == 0 or not args.iso.is_file() or ',' in str(args.iso.resolve()):
        parser.error('run unprivileged with a regular test ISO file')
    with tempfile.TemporaryDirectory(dir=ROOT, prefix='.build-sysext-') as tmp:
        test_guest(args.iso.resolve(), Path(tmp), args.desktop, args.graphics)
