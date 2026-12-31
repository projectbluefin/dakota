"""Check local catalogs and migration graphs without touching a deployment."""
import argparse
import hashlib
import json
from pathlib import Path
import platform
import re
import subprocess

from catalog import require
import compose


def check_media(output):
    data = json.loads((output / 'pins.json').read_bytes())
    compose.render(data, (output / 'endpoint').read_text().rstrip('\n'))
    compose.check_host(data, data['entries'][0]['level'])
    require((output / 'arch').read_text().strip() == platform.machine(), 'Wrong test architecture')
    web = output / 'web'
    sums = web / 'SHA256SUMS'
    subprocess.run(['gpgv', '--keyring', (output / 'import-pubring.gpg').resolve(),
                    web / 'SHA256SUMS.gpg', sums], check=True)
    expected = []
    for item in data['entries']:
        raw = web / f"{item['id']}_{item['version']}.raw"
        require(not raw.is_symlink() and raw.is_file(), f'Missing local image: {raw}')
        with raw.open('rb') as src:
            digest = hashlib.file_digest(src, 'sha256').hexdigest()
        require(digest == item['sha256'] and ('size' not in item or item['size'] == raw.stat().st_size),
                f'Image does not match pin: {raw}')
        expected.append(f'{digest} *{raw.name}\n')
    require(sums.read_bytes() == ''.join(expected).encode(), 'Signed listing does not match catalog')


def graph(target, *options, scope='all'):
    cmd = ['just', 'bst', '--no-colors', *options, 'show', '--deps', scope, '--format', '%{name}', target]
    return set(subprocess.check_output(cmd, text=True).splitlines())


QEMU = 'gnome-build-meta.bst:freedesktop-sdk-extra.bst:components/qemu.bst'
STANDARD = 'core/linux-fdsdk.bst'
OGC = 'core/linux-ogc.bst'
MODULAR_HOST = {'sysext/trust.bst', 'sysext/manager.bst', 'sysext/catalog.bst', 'sysext/chairlift.bst',
                'sysext/boot-assessment.bst', 'sysext/virtualization-host.bst', 'sysext/docker-host.bst',
                'sysext/developer-tools-host.bst', 'sysext/libnuma-host.bst', 'sysext/amd-rocm-host.bst',
                'sysext/intel-oneapi-host.bst', 'sysext/nvidia-container-host.bst',
                'sysext/cuda-development-host.bst', 'sysext/nvidia-dgx-host.bst',
                'sysext/qemu-guest.bst', 'bluefin/qemu-guest-agent.bst'}
# Native runtime elements that leave the OS, and the payload each must be
# built from. Never subtract an entire build graph: a build tool is not a
# runtime replacement.
REPLACED = {'bluefin/tailscale.bst': 'tailscale', 'bluefin/syncthing.bst': 'syncthing',
            'bluefin/libvirt.bst': 'virtualization', 'bluefin/incus.bst': 'virtualization',
            'bluefin/virtiofsd.bst': 'virtualization', QEMU: 'virtualization',
            **dict.fromkeys((
                'bluefin/nspawn.bst', 'bluefin/nicstat.bst', 'bluefin/sysstat.bst', 'bluefin/tiptop.bst',
                'bluefin/trace-cmd.bst', 'freedesktop-sdk.bst:components/bpf-maybe.bst',
                'freedesktop-sdk.bst:components/_private/bpf.bst', 'freedesktop-sdk.bst:components/debuginfod.bst',
                'freedesktop-sdk.bst:components/flatpak-builder.bst', 'gnome-build-meta.bst:gnomeos-deps/bpftop.bst',
                'gnome-build-meta.bst:freedesktop-sdk-extra.bst:components/numactl.bst'), 'developer-tools')}
NVIDIA = {'bluefin-nvidia/nvidia-drivers.bst': 'graphics', 'bluefin-nvidia/nvidia-vaapi-driver.bst': 'graphics',
          'bluefin-nvidia/nvidia-modprobe-config.bst': 'graphics', 'bluefin-nvidia/nvidia-device-nodes.bst': 'graphics',
          'bluefin-nvidia/nvidia-container-toolkit.bst': 'nvidia-container'}
# Nothing replaces these: an aggregate, the bridge itself, the packaged
# ChairLift, and what only the native developer tools pull in: the kernel's
# BPF type header and flatpak-builder's documentation converter.
DROPPED = {'bluefin/virtualization.bst', 'bluefin/chairlift.bst', 'sysext/bridge.bst',
           'freedesktop-sdk.bst:components/vmlinuxh.bst', 'freedesktop-sdk.bst:components/vmlinuxh-pregenerated.bst',
           'freedesktop-sdk.bst:components/xmlto.bst'}
# Desktop helpers for the clients stay in the OS on both sides.
HELPERS = {'bluefin/tailscale-setup.bst', 'bluefin/shell-extensions/syncthing-toggle.bst',
           'bluefin/shell-extensions/tailscale-qs.bst'}
# The edition's name, its enablement preset and boot arguments. The graphics
# profile supplies module configuration from the initrd.
NVIDIA_DROPPED = {'bluefin-nvidia/deps.bst', 'bluefin-nvidia/os-release.bst', 'bluefin-nvidia/nvidia-kargs.bst',
                  'bluefin-nvidia/nvidia-container-toolkit-preset.bst', 'oci/layers/bluefin-nvidia-stack.bst'}
GAMING_DDI = {f'gaming/{name}.bst' for name in (
    'steam-native', 'steam-libs-i686', 'gamescope', 'gamescope-session', 'gamescope-session-steam',
    'session-integration', 'sdl-gamecontrollerdb', 'mangohud', 'vkbasalt', 'flatpak-apps',
    'luajit', 'xorg-lib-xmu', 'xorg-lib-xres',
)} | {'freedesktop-sdk.bst:components/libseat.bst', 'freedesktop-sdk.bst:cross-compilers/standard-libs-i686.bst'}
GAMING_HOST = {'gaming/inputplumber.bst', 'gaming/sysctl.bst', 'gaming/session-integration.bst',
               'gaming/steam-native.bst'}
GAMING_STACKS = {'gaming/deps.bst', 'gaming/host-platform.bst'}
# Source edition, Gaming, NVIDIA, modular destination and its kernel.
ROUTES = [('dakota', False, False, 'dakota', 'standard'), ('dakota-gaming', True, False, 'dakota-ogc', 'ogc'),
          ('dakota-nvidia', False, True, 'dakota', 'standard'),
          ('dakota-nvidia-gaming', True, True, 'dakota-ogc', 'ogc')]


def bridge_flags(gaming):
    return ('-o', 'gaming', str(gaming).lower(), '-o', 'deployment_images', 'true', '-o', 'sysext_bootstrap', 'true')


# Kernel arguments cannot be waived like other edition files: nothing in the
# image acts before the initramfs loads drivers. An element that installs
# them and does not reach the modular image names the element that installs
# the same file there, for patched bootc to add to the boot entry.
KARGS = {'bluefin-nvidia/nvidia-kargs.bst': 'sysext/graphics-profile.bst'}


def kernel_arguments(lost, elements=Path(__file__).resolve().parents[2] / 'elements'):
    def read(name):
        text = (elements / name).read_text()
        return text, set(re.findall(r'^\s*path: (files/\S+)$', text, re.M))
    for name in sorted(lost):
        if ':' in name:
            continue  # A junction's elements are in both images or in neither.
        text, files = read(name)
        if 'bootc/kargs.d' not in text:
            continue
        require(name in KARGS, f'Kernel arguments are lost with {name}')
        replacement, supplied = read(KARGS[name])
        require(files and files <= supplied and 'boot-images.d/' in replacement and '.kargs.toml' in replacement,
                f'{KARGS[name]} does not install the kernel arguments of {name}')


def migration_delta(source, target, *, gaming, nvidia, payloads, integration=frozenset()):
    kept = {'core/mesa-default.bst', 'bluefin/intel-media-driver.bst',
            'freedesktop-sdk.bst:components/linux-firmware.bst',
            'freedesktop-sdk.bst:components/vulkan-icd-loader.bst'}
    require(kept <= source and kept <= target, 'Missing graphics support')
    require(('gaming/deps.bst' in source) == gaming
            and ('bluefin-nvidia/nvidia-drivers.bst' in source) == nvidia, 'Wrong source edition')
    require({'sysext/bridge.bst', 'sysext/boot-assessment.bst', 'sysext/trust.bst'} <= source,
            'The source is not a migration bridge')
    require(MODULAR_HOST | HELPERS <= target, 'Incomplete migration target')
    require({'sysext/gaming-host.bst', 'gaming/libiio.bst'} <= target, 'Missing Gaming host integration')
    replaced = REPLACED | (NVIDIA if nvidia else {})
    require(replaced.keys() <= source, f'Missing native software: {sorted(replaced.keys() - source)}')
    # Keeping a native copy in the destination is not a migration.
    left = {e for e in target if e.startswith('bluefin-nvidia/')} | target & (
        REPLACED.keys() | DROPPED | NVIDIA_DROPPED | GAMING_STACKS | GAMING_DDI | GAMING_HOST | {'sysext/gaming.bst'})
    require(not left, f'Unexpected native software in the modular image: {sorted(left)}')
    for element, entry in sorted(replaced.items()):
        require(element in payloads.get(entry, ()), f'{entry} is not built from {element}')
    missing = source - target - replaced.keys() - DROPPED - (NVIDIA_DROPPED if nvidia else set())
    if gaming:
        payload = payloads.get('gaming', frozenset())
        require(GAMING_DDI <= payload, f'Missing Gaming payload inputs: {sorted(GAMING_DDI - payload)}')
        require(GAMING_HOST <= integration, f'Missing Gaming host inputs: {sorted(GAMING_HOST - integration)}')
        missing -= GAMING_STACKS | GAMING_DDI | GAMING_HOST
    require(not missing, f'Uncovered runtime losses: {sorted(missing)}')


def audit_migrations():
    require(platform.machine() == 'x86_64', 'Migration qualification is x86-64 only')
    payloads = {entry: graph(f'sysext/{entry}.bst') for entry in sorted(set(REPLACED.values()) | {'nvidia-container'})}
    payloads['gaming'] = graph('sysext/gaming.bst', scope='build')
    for edition, gaming, nvidia, dest, kernel in ROUTES:
        linux = OGC if kernel == 'ogc' else STANDARD
        native = ('-o', 'gaming', str(gaming).lower())
        bridge = (*bridge_flags(gaming), '-o', 'sysext_experimental', 'true')
        target = ('-o', 'sysext_test', kernel, '-o', 'sysext_experimental', 'true')
        prefix = 'oci/layers/bluefin-nvidia-' if nvidia else 'oci/layers/'
        boot = prefix + 'boot-stack.bst'
        stack = 'oci/layers/bluefin-nvidia-stack.bst' if nvidia else 'oci/layers/bluefin-stack.bst'
        for element, flags in [(boot, native), (boot, bridge), ('oci/layers/boot-stack.bst', target)]:
            require(graph(element, *flags) & {STANDARD, OGC} == {linux}, f'Kernel change for {edition}')
        published = graph(stack, *native, scope='run')
        source = graph(stack, *bridge, scope='run')
        added = {'sysext/bridge.bst', 'sysext/boot-assessment.bst', 'sysext/trust.bst'}
        # The bridge must behave like the edition it replaces until the switch.
        require(published <= source and source - published == added, f'{edition} bridge differs from its edition')
        modular = graph('oci/layers/bluefin-stack.bst', *target, scope='run')
        kernel_arguments(source - modular)
        migration_delta(source, modular,
                        gaming=gaming, nvidia=nvidia,
                        payloads=payloads | ({'graphics': graph('sysext/graphics.bst', *target)} if nvidia else {}),
                        integration=graph('sysext/gaming-host.bst', *target, scope='build') if gaming else set())
        print(f'{edition}:sysext-bootstrap -> {dest}:sysext-test (graph only, not an installed migration)')


def check_graphs():
    host = {'sysext/catalog.bst', 'sysext/manager.bst', 'sysext/chairlift.bst'}
    if platform.machine() == 'x86_64':
        host.add('sysext/gaming-host.bst')
    assessment = 'sysext/boot-assessment.bst'
    nvidia = {'bluefin-nvidia/nvidia-drivers.bst', 'bluefin-nvidia/nvidia-kernel-modules.bst'}
    payloads = {f"sysext/{entry['id']}.bst" for entry in compose.entries()}
    clients = REPLACED.keys() | {'bluefin/virtualization.bst'}
    for name, kernel in [('standard', STANDARD), ('ogc', OGC)]:
        if name == 'ogc' and platform.machine() != 'x86_64':
            return
        deps = graph('oci/bluefin.bst', '-o', 'sysext_test', name)
        require(deps & {STANDARD, OGC} == {kernel}, f'Wrong kernel for {name}')
        require(host | {assessment, 'gnomeos-deps/bootc.bst'} <= deps, f'Incomplete {name} host')
        require(not deps & (nvidia | payloads | {'gaming/deps.bst', 'sysext/bridge.bst'}),
                f'Unexpected bundled payload on {name}')
        # The guest agent and host integration still build from the native
        # recipes. Check what actually reaches the image, not the build inputs.
        runtime = graph('oci/layers/bluefin-stack.bst', '-o', 'sysext_test', name, scope='run')
        require(host | HELPERS | {'sysext/qemu-guest.bst', 'bluefin/qemu-guest-agent.bst',
                                  'sysext/virtualization-host.bst', 'sysext/docker-host.bst',
                                  'sysext/developer-tools-host.bst', 'sysext/libnuma-host.bst', 'sysext/amd-rocm-host.bst',
                                  'sysext/intel-oneapi-host.bst', 'sysext/nvidia-container-host.bst',
                                  'sysext/cuda-development-host.bst', 'sysext/nvidia-dgx-host.bst'} <= runtime and not runtime & clients,
                f'Native copies of catalog software on {name}')
        print(f'{name}: catalog host and kernel graph OK')
    for edition, gaming, graphics, _, _ in ROUTES:
        element = 'oci/bluefin-nvidia.bst' if graphics else 'oci/bluefin.bst'
        bridge = graph(element, *bridge_flags(gaming))
        expected = clients | HELPERS | {assessment, 'gnomeos-deps/bootc.bst', 'sysext/bridge.bst',
                                        OGC if gaming else STANDARD}
        absent = host | payloads | {STANDARD if gaming else OGC}
        for present, elements in [(gaming, {'gaming/deps.bst'}), (graphics, nvidia)]:
            if present:
                expected |= elements
            else:
                absent |= elements
        require(expected <= bridge and not bridge & absent,
                f'The {edition} bootstrap must be that native edition plus the migration helper, without a catalog')
        print(f'{edition}: native bootstrap graph OK')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--migrations', action='store_true', help='audit all four bootstrap editions against the experimental graphs')
    if parser.parse_args().migrations:
        audit_migrations()
    else:
        check_media(Path('.build-sysext'))
        check_graphs()
