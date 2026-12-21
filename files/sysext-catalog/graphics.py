"""Split Dakota's native NVIDIA artifacts before DDI signing. Build time only."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

GL = 'usr/lib/x86_64-linux-gnu/GL/default'
# /usr/share/vulkan/* are SDK symlinks, not directories to overlay.
RELOCATE = {
    'usr/share/vulkan/icd.d': f'{GL}/lib/vulkan/icd.d',
    'usr/share/vulkan/implicit_layer.d': f'{GL}/share/vulkan/implicit_layer.d',
    'etc/glvnd/egl_vendor.d': f'{GL}/share/glvnd/egl_vendor.d',
    'etc/OpenCL/vendors': f'{GL}/lib/OpenCL/vendors',
}
MODULES = {'nvidia', 'nvidia-drm', 'nvidia-modeset', 'nvidia-uvm', 'nvidia-peermem'}
SUPPORTED = 'usr/share/nvidia/supported-gpus.json'
DEVICES = 'usr/lib/bootc/boot-images.d/graphics.devices'


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x') as stream:
        stream.write(text)


def copy(src, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_symlink() or dest.exists():
        raise ValueError(f'Overlapping driver paths: {dest}')
    shutil.copyfile(src, dest, follow_symlinks=False)
    if not dest.is_symlink():
        dest.chmod(0o755 if src.stat().st_mode & 0o111 else 0o644)


def files(tree):
    return (p for p in sorted(tree.rglob('*')) if p.is_symlink() or not p.is_dir())


def supported_devices(chips):
    # NVIDIA lists every card it ever supported. This build is the open
    # kernel modules of the current branch: not a card that only the closed
    # modules drive, and not one that has moved to a legacy branch.
    ids = sorted({chip['devid'].lower() for chip in chips
                  if 'kernelopen' in chip['features'] and 'legacybranch' not in chip})
    if not ids or not all(re.fullmatch('0x[0-9a-f]{4}', devid) for devid in ids):
        raise ValueError('Invalid list of supported NVIDIA devices')
    return ''.join(f'10de:{devid[2:]}\n' for devid in ids)


def split_driver(driver, config, runtime, modules):
    for src in files(driver):
        rel = src.relative_to(driver)
        if str(rel.parent) in RELOCATE:
            rel = Path(RELOCATE[str(rel.parent)]) / rel.name
        if rel.parts[0] != 'usr' or rel.is_relative_to('usr/lib/modules'):
            raise ValueError(f'Unexpected driver path: {rel}')
        target = modules if rel.is_relative_to('usr/lib/firmware') else runtime
        copy(src, target / rel)
    for name in ('modprobe.d', 'modules-load.d'):
        shutil.copytree(config / 'etc' / name, modules / 'usr/lib' / name)
    # A DDI isn't present during OS preset processing. Mirror only the
    # native driver units' declared install edges, not the CDI watcher.
    units = runtime / 'usr/lib/systemd/system'
    for unit in sorted(units.glob('nvidia-*.service')):
        for line in unit.read_text().splitlines():
            if line.startswith('WantedBy='):
                for name in line.removeprefix('WantedBy=').split():
                    if not re.fullmatch(r'[a-z-]+\.(service|target)', name):
                        raise ValueError(f'Unexpected NVIDIA unit dependency: {name}')
                    wants = units / (name + '.wants')
                    wants.mkdir(exist_ok=True)
                    (wants / unit.name).symlink_to('../' + unit.name)
    for path in ('usr/share/doc/nvidia/LICENSE', 'usr/bin/nvidia-smi',
                 'usr/lib/x86_64-linux-gnu/dri/nvidia_drv_video.so',
                 'usr/lib/systemd/system/multi-user.target.wants/nvidia-device-nodes.service',
                 'usr/lib/systemd/system/systemd-suspend.service.wants/nvidia-resume.service'):
        if not (runtime / path).is_file():
            raise ValueError(f'Missing NVIDIA runtime file: {path}')


def split_kernel(native, modules, boot):
    # Use the indexes generated *with* the five real modules present. Never
    # run depmod over links into a future initrd mount or copy an older ABI.
    kernel, = (native / 'usr/lib/modules').iterdir()
    drivers = sorted((kernel / 'kernel/drivers/video').glob('nvidia*.ko.zst'))
    if {p.name.removesuffix('.ko.zst') for p in drivers} != MODULES:
        raise ValueError(f'Unexpected NVIDIA module set for {kernel.name}')
    indexed = {row.split(':')[0] for row in (kernel / 'modules.dep').read_text().splitlines()}
    versions = set()
    for src in drivers:
        def field(key):
            return subprocess.check_output(['modinfo', '-F', key, src], text=True).strip()
        if field('vermagic').split()[0] != kernel.name or str(src.relative_to(kernel)) not in indexed:
            raise ValueError(f'Wrong ABI or missing depmod entry: {src}')
        versions.add(field('version'))
        copy(src, modules / src.relative_to(native))
    version, = versions
    if not re.fullmatch(r'[0-9]+(?:\.[0-9]+)+', version):
        raise ValueError('Invalid NVIDIA driver version')
    firmware = modules / 'usr/lib/firmware/nvidia' / version
    for name in ('gsp_ga10x.bin', 'gsp_tu10x.bin'):
        if not (firmware / name).is_file():
            raise ValueError(f'Missing {version} firmware: {name}')
    for key in ('dep', 'alias', 'symbols', 'builtin.alias.bin', 'builtin.bin', 'devname',
                'softdep', 'weakdep', 'dep.bin', 'alias.bin', 'symbols.bin'):
        src = kernel / ('modules.' + key)
        copy(src, boot / src.relative_to(native))
    write(modules / 'usr/lib/kernel-abi', kernel.name + '\n')
    write(modules / 'usr/lib/nvidia-driver', version + '\n')
    return version


def links(root, host, boot):
    for src in files(root):
        rel = src.relative_to(root)
        if src.is_symlink() and (src.readlink().is_absolute() or
                                 not src.resolve(strict=True).is_relative_to(root / 'usr')):
            raise ValueError(f'Invalid graphics link: {rel}')
        if rel.is_relative_to('usr/lib/extension-release.d') or rel.is_relative_to('usr/share/doc'):
            continue
        dest = (boot if rel.is_relative_to('usr/lib/modules') else host) / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.symlink_to(Path('/run/bootc/images') / root.name / rel)


def assemble(driver, config, native, output, level):
    runtime, modules, host, boot = (output / p for p in ('runtime', 'modules', 'host', 'boot'))
    split_driver(driver, config, runtime, modules)
    version = split_kernel(native, modules, boot)
    # A real file in the OS, not a link into an image: bootc reads it to
    # decide whether to use the images at all.
    write(host / DEVICES, supported_devices(json.loads((runtime / SUPPORTED).read_text())['chips']))
    for arch in ('x86_64', 'i386'):
        if not (runtime / f'usr/lib/{arch}-linux-gnu/libcuda.so.{version}').is_file():
            raise ValueError(f'Incompatible {arch} NVIDIA runtime')
    # Native composition creates SONAME aliases at its final ldconfig step.
    # The future /run targets are invisible to the host's build-time loader.
    subprocess.run(['ldconfig', '-n', runtime / 'usr/lib/x86_64-linux-gnu',
                    runtime / 'usr/lib/i386-linux-gnu'], check=True)
    write(runtime / 'usr/lib/nvidia.version', version + '\n')
    write(host / 'etc/ld.so.conf.d/00-i386-linux-gnu.conf',
          '/usr/lib/i386-linux-gnu/GL/default/lib\n/usr/lib/i386-linux-gnu\n')
    for tree in (runtime, modules):
        write(tree / 'usr/lib/extension-release.d' / ('extension-release.' + tree.name),
              f'ID=bluefin-dakota\nSYSEXT_LEVEL={level}\nARCHITECTURE=x86-64\n')
        links(tree, host, boot)


if __name__ == '__main__':
    assemble(*map(Path, sys.argv[1:5]), sys.argv[5])
