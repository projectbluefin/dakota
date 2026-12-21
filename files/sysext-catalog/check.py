"""Check local catalogs and migration graphs without touching a deployment."""
import argparse
import hashlib
import json
from pathlib import Path
import platform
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


# Only these native runtime elements have reviewed replacements. Never
# subtract the entire build graph: a build tool isn't a runtime replacement.
GAMING_DDI = {f'gaming/{name}.bst' for name in (
    'steam-native', 'steam-libs-i686', 'gamescope', 'gamescope-session', 'gamescope-session-steam',
    'session-integration', 'sdl-gamecontrollerdb', 'mangohud', 'vkbasalt', 'flatpak-apps',
    'luajit', 'xorg-lib-xmu', 'xorg-lib-xres',
)} | {'freedesktop-sdk.bst:components/libseat.bst', 'freedesktop-sdk.bst:cross-compilers/standard-libs-i686.bst'}
GAMING_HOST = {'gaming/inputplumber.bst', 'gaming/sysctl.bst', 'gaming/session-integration.bst',
               'gaming/steam-native.bst'}
GAMING_STACKS = {'gaming/deps.bst', 'gaming/host-platform.bst'}


def migration_delta(source, target, gaming, *, payload=frozenset(), integration=frozenset()):
    retained = {'bluefin/tailscale.bst', 'bluefin/syncthing.bst', 'bluefin/virtualization.bst',
                'bluefin/libvirt.bst', 'bluefin/incus.bst', 'core/mesa-default.bst',
                'bluefin/intel-media-driver.bst', 'freedesktop-sdk.bst:components/linux-firmware.bst',
                'freedesktop-sdk.bst:components/vulkan-icd-loader.bst'}
    require(retained <= source and retained <= target, 'Missing native software or graphics support')
    require(('gaming/deps.bst' in source) == gaming, 'Wrong source edition')
    require({'sysext/trust.bst', 'sysext/manager.bst', 'sysext/catalog.bst', 'sysext/chairlift.bst',
             'sysext/boot-assessment.bst'} <= target, 'Incomplete migration target')
    require(not any(e.startswith('bluefin-nvidia/') for e in source | target)
            and not target & (GAMING_STACKS | GAMING_DDI | GAMING_HOST | {'sysext/gaming.bst'}),
            'Unexpected native edition in non-NVIDIA migration')
    require({'sysext/gaming-host.bst', 'gaming/libiio.bst'} <= target, 'Missing Gaming host integration')
    missing = source - target - {'bluefin/chairlift.bst'}
    if gaming:
        require(GAMING_DDI <= payload, f'Missing Gaming payload inputs: {sorted(GAMING_DDI - payload)}')
        require(GAMING_HOST <= integration, f'Missing Gaming host inputs: {sorted(GAMING_HOST - integration)}')
        missing -= GAMING_STACKS | GAMING_DDI | GAMING_HOST
    require(not missing, f'Uncovered runtime losses: {sorted(missing)}')


def audit_migrations():
    require(platform.machine() == 'x86_64', 'Migration qualification is x86-64 only')
    stack = 'oci/layers/bluefin-stack.bst'
    for edition, dest, kernel, linux in [('dakota', 'dakota', 'standard', 'core/linux-fdsdk.bst'),
                                          ('dakota-gaming', 'dakota-ogc', 'ogc', 'core/linux-ogc.bst')]:
        gaming = kernel == 'ogc'
        source = ('-o', 'gaming', str(gaming).lower())
        target = ('-o', 'sysext_test', kernel, '-o', 'sysext_experimental', 'true')
        for flags in (source, target):
            deps = graph('oci/layers/boot-stack.bst', *flags)
            require(deps & {'core/linux-fdsdk.bst', 'core/linux-ogc.bst'} == {linux}, 'Kernel change')
        migration_delta(graph(stack, *source, scope='run'), graph(stack, *target, scope='run'), gaming,
                        payload=graph('sysext/gaming.bst', scope='build') if gaming else set(),
                        integration=graph('sysext/gaming-host.bst', *target, scope='build') if gaming else set())
        print(f'{edition}:testing -> {dest}:sysext-test (graph only, not an installed migration)')
        if gaming:
            print('Gaming requires the enabled extension and a reboot; use Dakota for OS updates.')


def check_graphs():
    standard = 'core/linux-fdsdk.bst'
    ogc = 'core/linux-ogc.bst'
    host = {'sysext/catalog.bst', 'sysext/manager.bst', 'sysext/chairlift.bst'}
    if platform.machine() == 'x86_64':
        host.add('sysext/gaming-host.bst')
    assessment = 'sysext/boot-assessment.bst'
    native = {'gaming/deps.bst', 'bluefin-nvidia/nvidia-drivers.bst',
              'bluefin-nvidia/nvidia-kernel-modules.bst'}
    payloads = {f"sysext/{entry['id']}.bst" for entry in compose.entries()}
    retained = {'bluefin/syncthing.bst', 'bluefin/tailscale.bst', 'bluefin/virtualization.bst',
                'bluefin/incus.bst', 'bluefin/libvirt.bst', 'bluefin/virtiofsd.bst',
                'bluefin/shell-extensions/syncthing-toggle.bst', 'bluefin/shell-extensions/tailscale-qs.bst',
                'gnome-build-meta.bst:freedesktop-sdk-extra.bst:components/qemu.bst'}
    for name, kernel in [('standard', standard), ('ogc', ogc)]:
        if name == 'ogc' and platform.machine() != 'x86_64':
            return
        deps = graph('oci/bluefin.bst', '-o', 'sysext_test', name)
        require(deps & {standard, ogc} == {kernel}, f'Wrong kernel for {name}')
        require(host | {assessment, 'gnomeos-deps/bootc.bst'} <= deps, f'Incomplete {name} host')
        require(not deps & (native | payloads), f'Unexpected bundled payload on {name}')
        # The guest agent still builds from QEMU. Check actual runtime
        # dependencies in both directions, not just the set of build inputs.
        stack = ('oci/layers/bluefin-stack.bst', '-o', 'sysext_test', name)
        runtime = graph(*stack, scope='run')
        require(retained <= runtime, f'Missing native software on {name}')
        if platform.machine() == 'x86_64':
            fresh = graph(*stack, '-o', 'sysext_fresh', 'true', scope='run')
            # Catch drift in the host's shared runtime closure as the native
            # libvirt, Incus and QEMU recipes evolve. Build inputs do not count.
            lost = runtime - fresh - retained - {'bluefin/tailscale-setup.bst'}
            require(not lost, f'Unexpected runtime losses on {name}: {sorted(lost)}')
            require(host | {'sysext/qemu-guest.bst', 'bluefin/qemu-guest-agent.bst',
                            'sysext/virtualization-host.bst'} <= fresh
                    and not fresh & (retained | native | payloads), f'Unexpected fresh guest software on {name}')
        print(f'{name}: catalog host and kernel graph OK')
    bridge = graph('oci/bluefin-nvidia.bst', '-o', 'gaming', 'true', '-o', 'deployment_images', 'true',
                   '-o', 'sysext_bootstrap', 'true')
    require(native | retained | {ogc, assessment, 'gnomeos-deps/bootc.bst'} <= bridge
            and not bridge & (host | payloads | {standard}),
            'NVIDIA Gaming bootstrap must retain the native stack without the test catalog')
    print('NVIDIA Gaming: native bootstrap graph OK')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--migrations', action='store_true', help='audit non-NVIDIA sources against experimental graphs')
    if parser.parse_args().migrations:
        audit_migrations()
    else:
        check_media(Path('.build-sysext'))
        check_graphs()
