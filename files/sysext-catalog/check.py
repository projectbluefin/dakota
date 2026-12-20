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
        require(digest == item['sha256'], f'Image does not match pin: {raw}')
        expected.append(f'{digest} *{raw.name}\n')
    require(sums.read_bytes() == ''.join(expected).encode(), 'Signed listing does not match catalog')


def graph(target, *options, scope='all'):
    cmd = ['just', 'bst', '--no-colors', *options, 'show', '--deps', scope, '--format', '%{name}', target]
    return set(subprocess.check_output(cmd, text=True).splitlines())


def migration_delta(source, target, gaming):
    # The complete Standard runtime must survive except for the replaced GUI.
    # For Gaming report the actual losses, not just the two launcher names.
    retained = {'bluefin/tailscale.bst', 'bluefin/syncthing.bst', 'bluefin/virtualization.bst',
                'bluefin/libvirt.bst', 'bluefin/incus.bst', 'core/mesa-default.bst',
                'bluefin/intel-media-driver.bst', 'freedesktop-sdk.bst:components/linux-firmware.bst',
                'freedesktop-sdk.bst:components/vulkan-icd-loader.bst'}
    require(retained <= source and retained <= target, 'Missing native software or graphics support')
    require(('gaming/deps.bst' in source) == gaming, 'Wrong source edition')
    require({'sysext/trust.bst', 'sysext/manager.bst', 'sysext/catalog.bst', 'sysext/chairlift.bst',
             'sysext/boot-assessment.bst'} <= target, 'Incomplete migration target')
    require(not any(e.startswith('bluefin-nvidia/') for e in source | target)
            and 'gaming/deps.bst' not in target, 'Unexpected native edition in non-NVIDIA migration')
    missing = source - target - {'bluefin/chairlift.bst'}
    require(gaming or not missing, f'Standard runtime losses: {sorted(missing)}')
    return sorted(missing)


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
        missing = migration_delta(graph(stack, *source, scope='run'), graph(stack, *target, scope='run'), gaming)
        print(f'{edition}:testing -> {dest}:sysext-test (graph only, not an installed migration)')
        if missing:
            print('HOLD: native Gaming parity requires review. Dependencies absent from target:')
            print(*missing, sep='\n')
        else:
            print('Native runtime retained; ChairLift replaced by catalog-aware build.')


def check_graphs():
    standard = 'core/linux-fdsdk.bst'
    ogc = 'core/linux-ogc.bst'
    host = {'sysext/catalog.bst', 'sysext/manager.bst', 'sysext/chairlift.bst'}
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
        require(retained <= graph(*stack, scope='run'), f'Missing native software on {name}')
        if platform.machine() == 'x86_64':
            fresh = graph(*stack, '-o', 'sysext_fresh', 'true', scope='run')
            require(host | {'sysext/qemu-guest.bst', 'bluefin/qemu-guest-agent.bst'} <= fresh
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
