#!/usr/bin/python3 -I
"""Select pinned optional systemd images. Only installed on catalog test images
and the native editions that migrate to them."""
import contextlib
import fcntl
import hashlib
import json
import os
import platform
from pathlib import Path
import re
import selectors
import socket
import stat
import subprocess
import sys
import tempfile
import time

LIB = Path('/usr/lib/dakota-catalog')
STATE = Path('/var/lib/dakota-catalog')
LINKS = Path('/run/extensions')
RELEASES = Path('/usr/lib/extension-release.d')
BINDIR = Path('/usr/bin')
POLICY = 'root=signed+absent:usr=signed+absent'
STREAM = re.compile(r'https://projectbluefin\.dev/sysext-test/[0-9a-f]{40}-[0-9]+-[0-9]+/catalog/')
DEPLOYMENTS = Path('/sysroot/state/deploy')
# Patched bootc requires this profile's images for the next deployment.
GRAPHICS = Path('/var/lib/bootc/boot-images')
PCI = Path('/sys/bus/pci/devices')
DEVICES = Path('/usr/lib/bootc/boot-images.d/graphics.devices')
NVIDIA_VERSION = Path('/sys/module/nvidia/version')
IMAGES = Path('/run/bootc/images')
# Written by the bridge's switch unit, which exists only in a native edition.
SWITCHED = Path('/var/lib/dakota-bridge/switched')
# A failed transfer restarts from nothing, so allow for a slow connection.
# systemd-pull itself gives up on one that stalls, and Control Center can
# cancel. Its own limit is only a backstop: see patches/chairlift.
SHORTEST_LIMIT = 30 * 60       # seconds
SLOWEST_DOWNLOAD = 128 * 1024  # bytes per second
# An OS update waits this long for its extensions, then goes ahead without
# them. The clock starts at the first failed download and only stops when
# everything is there, so newer images cannot extend the wait.
LONGEST_WAIT = 3 * 60 * 60     # seconds
WAITING = STATE / 'waiting.json'
EX_TEMPFAIL = 75               # the one exit status that makes patched bootc wait
DEPLOYMENT = re.compile('[0-9a-f]{128}')
ID = re.compile(r'[a-z][a-z0-9-]{0,46}')
BINARY = re.compile(r'[a-z][a-z0-9_-]{0,62}')
VERSION = re.compile(r'[0-9]+(?:\.[0-9]+){1,3}')

# The catalog supplies no paths, glob patterns or service names. Only these
# packages can install files outside the ordinary single-client profile.
LIB64 = 'usr/lib/x86_64-linux-gnu'
TREES = {
    'gaming': ('usr/lib/i386-linux-gnu', 'usr/lib/steam', 'usr/share/gamescope',
               'usr/share/doc/steam', 'usr/share/doc/steam-launcher'),
    'amd-rocm': ('usr/share/amd_smi', 'usr/libexec/amdsmi_cli', 'usr/lib/amdgcn', 'usr/share/amd-rocm'),
    'intel-oneapi': ('usr/share/intel-oneapi',),
    'cuda-development': ('usr/lib/cuda',),
    'nvidia-dgx': ('usr/lib/cuda', 'usr/libexec/datacenter-gpu-manager-4',
                   'usr/share/datacenter-gpu-manager-4',
                   'usr/share/nvidia-mig-manager', 'usr/share/nvidia-dgx'),
    'virtualization': ('usr/share/qemu', 'usr/share/libvirt', f'{LIB64}/libvirt'),
    'developer-tools': ('usr/lib/sa',),
}
VM_HELPERS = ('usr/libexec/virtiofsd', 'usr/libexec/incus/incusd', 'usr/libexec/incus/incus-user',
              'usr/libexec/libvirt-guests.sh', 'usr/libexec/libvirt-ssh-proxy', 'usr/libexec/libvirt_iohelper',
              'usr/libexec/libvirt_leaseshelper', 'usr/libexec/libvirt_parthelper', 'usr/libexec/virt-aa-helper',
              'usr/libexec/virt-login-shell-helper')
DOCKER_PLUGINS = ('usr/libexec/docker/cli-plugins/docker-compose', 'usr/libexec/docker/cli-plugins/docker-buildx')
GAMING_EXECUTABLES = (
    'usr/libexec/os-session-select', 'usr/share/gamescope-session-plus/gamescope-session-plus',
    f'{LIB64}/vkbasalt/libvkbasalt.so',
    *(f'usr/lib/mangohud/lib{bits}/libMangoHud{suffix}.so'
      for bits in (32, 64) for suffix in ('', '_opengl', '_shim')),
)
NVIDIA_CUDA_LIBS = (
    'libcudart.so', 'libcudart.so.13',
    'libcublas.so.13', 'libcublasLt.so.13', 'libnvblas.so.13',
    'libcufft.so.12', 'libcufftw.so.12',
    'libcufile.so.0', 'libcufile_rdma.so.1',
    'libcupti.so.13', 'libcurand.so.10',
    'libcusolver.so.12', 'libcusolverMg.so.12', 'libcusparse.so.12',
    'libnvfatbin.so.13', 'libnvJitLink.so.13', 'libnvrtc.so.13',
    'libnvtx3interop.so.1',
)
NVIDIA_DGX_LIBS = (
    'libcudnn.so', 'libcudnn.so.9',
    'libcudnn_adv.so', 'libcudnn_adv.so.9',
    'libcudnn_cnn.so', 'libcudnn_cnn.so.9',
    'libcudnn_engines_precompiled.so', 'libcudnn_engines_precompiled.so.9',
    'libcudnn_engines_runtime_compiled.so', 'libcudnn_engines_runtime_compiled.so.9',
    'libcudnn_engines_tensor_ir.so', 'libcudnn_engines_tensor_ir.so.9',
    'libcudnn_ext.so', 'libcudnn_ext.so.9',
    'libcudnn_graph.so', 'libcudnn_graph.so.9',
    'libcudnn_heuristic.so', 'libcudnn_heuristic.so.9',
    'libcudnn_ops.so', 'libcudnn_ops.so.9',
    'libnccl.so', 'libnccl.so.2',
    'libdcgm.so.4', 'libdcgm.so.4.8.0',
)
EXTRA = {
    'gaming': (*GAMING_EXECUTABLES, 'usr/lib/ld-linux.so.2', 'usr/share/applications/steam.desktop',
               'usr/share/wayland-sessions/gamescope-session-steam.desktop',
               'usr/share/wayland-sessions/gamescope-session.desktop',
               'usr/share/applications/io.projectbluefin.dakota.ReturnToGamingMode.desktop',
               'usr/share/applications/gamescope-mimeapps.list', 'usr/share/applications/steam_http_loader.desktop',
               'usr/share/gamescope-session-plus/device-quirks', 'usr/share/gamescope-session-plus/sessions.d/steam',
               'usr/lib/systemd/user/gamescope-session-plus@.service', 'usr/lib/systemd/user/gamescope-session.target',
               'usr/lib/systemd/user/gamescope-session-plus@.service.d/10-stop-graphical-session.conf',
               'usr/share/doc/mangohud/MangoHud.conf.example', 'usr/share/doc/mangohud/presets.conf.example',
               'usr/share/icons/hicolor/scalable/apps/io.github.flightlessmango.mangohud.svg',
               'usr/share/metainfo/io.github.flightlessmango.mangohud.metainfo.xml',
               *(f'usr/share/flatpak/preinstall.d/{app}.preinstall' for app in (
                   'com.github.Matoking.protontricks', 'com.heroicgameslauncher.hgl', 'com.usebottles.bottles',
                   'com.vysp3r.ProtonPlus', 'io.github.benjamimgois.goverlay', 'net.lutris.Lutris')),
               *(f'{LIB64}/GL/default/share/vulkan/implicit_layer.d/{layer}.json'
                 for layer in ('MangoHud.x86', 'MangoHud.x86_64', 'vkBasalt')),
               'usr/share/metainfo/com.valvesoftware.Steam.metainfo.xml',
               'usr/share/pixmaps/steam.png', 'usr/share/pixmaps/steam_tray_mono.png',
               'usr/share/sdl/gamecontrollerdb.txt',
               *(f'usr/share/icons/hicolor/{n}x{n}/apps/steam.png' for n in (16, 24, 32, 48, 256)),
               *(f'{LIB64}/{lib}' for lib in ('libseat.so.1', 'libXmu.so.6', 'libXRes.so.1', 'libluajit-5.1.so.2',
                                              'libVkLayer_FROG_gamescope_wsi_x86_64.so')),
               f'{LIB64}/GL/default/share/vulkan/implicit_layer.d/VkLayer_FROG_gamescope_wsi.x86_64.json',
               *(f'{LIB64}/GL/default/lib/vulkan/icd.d/{icd}_icd.i686.json'
                 for icd in ('intel', 'intel_hasvk', 'lvp', 'nouveau', 'radeon', 'virtio'))),
    'amd-rocm': (
        f'{LIB64}/libamd_comgr.so', f'{LIB64}/libamd_comgr.so.3', f'{LIB64}/libamd_comgr.so.3.0.0',
        f'{LIB64}/libamd_smi.so', f'{LIB64}/libamd_smi.so.26', f'{LIB64}/libamd_smi.so.26.2.2',
        f'{LIB64}/libamdhip64.so', f'{LIB64}/libamdhip64.so.7', f'{LIB64}/libamdhip64.so.7.2.53211',
        f'{LIB64}/libhiprtc.so', f'{LIB64}/libhiprtc.so.7', f'{LIB64}/libhiprtc.so.7.2.53211',
        f'{LIB64}/libhiprtc-builtins.so', f'{LIB64}/libhiprtc-builtins.so.7',
        f'{LIB64}/libhiprtc-builtins.so.7.2.53211',
        f'{LIB64}/libamdocl64.so', f'{LIB64}/libamdocl64.so.2', f'{LIB64}/libamdocl64.so.',
        f'{LIB64}/libhsa-runtime64.so', f'{LIB64}/libhsa-runtime64.so.1',
        f'{LIB64}/libhsa-runtime64.so.1.18.0',
        # Where the host's OpenCL loader looks. It ignores /etc/OpenCL/vendors.
        f'{LIB64}/GL/default/lib/OpenCL/vendors/amdocl64.icd',
    ),
    'intel-oneapi': (
        *(f'{LIB64}/{lib}' for lib in (
            'libopenvino.so', 'libopenvino.so.2651', 'libopenvino.so.2026.5.1',
            'libopenvino_auto_batch_plugin.so', 'libopenvino_auto_plugin.so', 'libopenvino_hetero_plugin.so',
            'libopenvino_intel_cpu_plugin.so', 'libopenvino_intel_npu_plugin.so',
            'libopenvino_intel_npu_compiler.so', 'libopenvino_intel_npu_compiler_loader.so',
            'libopenvino_c.so', 'libopenvino_c.so.2651', 'libopenvino_c.so.2026.5.1',
            'libopenvino_gguf_frontend.so', 'libopenvino_gguf_frontend.so.2651', 'libopenvino_gguf_frontend.so.2026.5.1',
            'libopenvino_ir_frontend.so.2651', 'libopenvino_ir_frontend.so.2026.5.1',
            'libopenvino_onnx_frontend.so', 'libopenvino_onnx_frontend.so.2651', 'libopenvino_onnx_frontend.so.2026.5.1',
            'libopenvino_paddle_frontend.so', 'libopenvino_paddle_frontend.so.2651', 'libopenvino_paddle_frontend.so.2026.5.1',
            'libopenvino_pytorch_frontend.so', 'libopenvino_pytorch_frontend.so.2651', 'libopenvino_pytorch_frontend.so.2026.5.1',
            'libopenvino_tensorflow_frontend.so', 'libopenvino_tensorflow_frontend.so.2651', 'libopenvino_tensorflow_frontend.so.2026.5.1',
            'libopenvino_tensorflow_lite_frontend.so', 'libopenvino_tensorflow_lite_frontend.so.2651', 'libopenvino_tensorflow_lite_frontend.so.2026.5.1',
            'libtbb.so', 'libtbb.so.12', 'libtbb.so.12.20',
            'libtbbmalloc.so', 'libtbbmalloc.so.2', 'libtbbmalloc.so.2.20',
            'libtbbmalloc_proxy.so', 'libtbbmalloc_proxy.so.2', 'libtbbmalloc_proxy.so.2.20',
            'libze_intel_npu.so', 'libze_intel_npu.so.1', 'libze_intel_npu.so.1.39.1',
            'libze_loader.so', 'libze_loader.so.1', 'libze_loader.so.1.34.0',
            'libze_tracing_layer.so', 'libze_tracing_layer.so.1', 'libze_tracing_layer.so.1.34.0',
            'libze_validation_layer.so', 'libze_validation_layer.so.1', 'libze_validation_layer.so.1.34.0',
        )),
    ),
    'nvidia-container': (
        f'{LIB64}/libnvidia-container.so.1', f'{LIB64}/libnvidia-container.so.1.20.2',
        f'{LIB64}/libnvidia-container-go.so.1', f'{LIB64}/libnvidia-container-go.so.1.20.2',
    ),
    'cuda-development': ('usr/bin/nvcc.profile', 'usr/bin/crt/link.stub', 'usr/bin/crt/prelink.stub',
                         *(f'{LIB64}/{lib}' for lib in NVIDIA_CUDA_LIBS)),
    'nvidia-dgx': tuple(f'{LIB64}/{lib}' for lib in NVIDIA_DGX_LIBS),
    'virtualization': (*VM_HELPERS, *(f'{LIB64}/{lib}.so.0' for lib in (
        'libvirt', 'libvirt-admin', 'libvirt-lxc', 'libvirt-qemu')),
        f'{LIB64}/libvirt/connection-driver/libvirt_driver_qemu.so', 'usr/share/libvirt/schemas/domain.rng'),
    'docker': DOCKER_PLUGINS,
    # tiptop's second name is a link, so the tree above also admits it.
    'developer-tools': ('usr/lib/sa/sadc', 'usr/lib/sa/sa1', 'usr/lib/sa/sa2'),
}
# The only system services an extension may supply, by catalog entry.
SERVICES = {'tailscale': 'tailscaled', 'netbird': 'netbird', 'nebula': 'nebula'}
# Services the OS supplies for an extension. Its switch enables and starts them,
# and stops them first when turned off, because a running one uses its files.
# Docker is not here: stopping it would end running containers.
HOST_SERVICES = {'amd-rocm': ('amd-ctk-cdi.service', 'lactd.service'),
                 'nvidia-dgx': ('nvidia-persistenced.service', 'nvidia-dcgm.service')}
# Units the OS starts at each boot, which skip themselves while their extension
# is missing. Start them again when it arrives later. Each checks its hardware.
BOOT_UNITS = {'nvidia-container': ('nvidia-cdi-refresh.service', 'nvidia-cdi-refresh.path')}
# Extensions whose services the user starts and stops.
MANUAL_SERVICES = (*SERVICES, 'docker', 'developer-tools', 'syncthing', 'virtualization')
# Dependency edges stay out of catalog.json and prefetch.json, which keep the
# strict schema-1 wire format older images validate. downloads.json has them.
REQUIRES = {'nvidia-dgx': ('nvidia-container', 'cuda-development')}
# How Control Center arranges the rows. Entries in no group stand on their own.
GROUPS = {'NVIDIA': ('nvidia-container', 'cuda-development', 'nvidia-dgx'),
          'AI': ('machine-learning', 'amd-rocm', 'intel-oneapi'),
          'VPN': ('tailscale', 'netbird', 'nebula')}
OTHER_HARDWARE = 'For other hardware'
# PCI vendor IDs, and the classes of device these entries can use.
NVIDIA, AMD, INTEL = '0x10de', '0x1002', '0x8086'
DISPLAY, ACCELERATOR = '0x03', '0x12'
# An entry for hardware this computer lacks moves to that group.
VENDORS = {**dict.fromkeys(GROUPS['NVIDIA'], NVIDIA), 'amd-rocm': AMD, 'intel-oneapi': INTEL}
ENV = {'PATH': '/usr/bin:/usr/sbin', 'LANG': 'C', 'SYSTEMD_PAGER': 'cat'}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def validate_identity(entry):
    require(isinstance(entry['id'], str) and ID.fullmatch(entry['id']), 'Invalid catalog ID')
    require(isinstance(entry['name'], str) and 0 < len(entry['name']) <= 64 and entry['name'].isprintable(),
            'Invalid display name')
    require(isinstance(entry['binaries'], list) and entry['binaries']
            and all(isinstance(name, str) and BINARY.fullmatch(name) for name in entry['binaries'])
            and len(set(entry['binaries'])) == len(entry['binaries']), 'Invalid binary names')


def validate_graph(entries, requires=None):
    deps = REQUIRES if requires is None else requires
    for name in entries:
        if name in deps:
            reqs = deps[name]
            require(isinstance(reqs, (list, tuple)) and reqs
                    and all(isinstance(r, str) and ID.fullmatch(r) for r in reqs)
                    and len(set(reqs)) == len(reqs) and name not in reqs,
                    'Invalid catalog requires')
    visiting, visited = set(), set()

    def visit(name):
        if name in visited:
            return
        require(name not in visiting, f'Cyclic catalog dependency: {name}')
        visiting.add(name)
        for req in deps.get(name, ()):
            require(req in entries, f'Unknown catalog dependency {req} for {name}')
            visit(req)
        visiting.remove(name)
        visited.add(name)

    for name in entries:
        visit(name)


def dependency_order(entries, target, requires=None):
    deps = REQUIRES if requires is None else requires
    order, seen = [], set()

    def visit(name):
        if name in seen:
            return
        seen.add(name)
        for req in deps.get(name, ()):
            visit(req)
        order.append(name)

    visit(target)
    return order


def topo_order(entries, requires=None):
    deps = REQUIRES if requires is None else requires
    order, seen = [], set()

    def visit(name):
        if name in seen:
            return
        seen.add(name)
        for req in deps.get(name, ()):
            visit(req)
        order.append(name)

    for name in entries:
        visit(name)
    return [entries[name] for name in order]


def dependents(entries, target, requires=None):
    deps = REQUIRES if requires is None else requires
    result = set()
    for name in entries:
        if name != target and target in dependency_order(entries, name, deps):
            result.add(name)
    return sorted(result)


FIELDS = {'id', 'name', 'level', 'version', 'sha256', 'binaries'}


def validate(entry):
    require(set(entry) - {'size'} == FIELDS, 'Invalid catalog fields')
    if 'size' in entry:
        require(type(entry['size']) is int and 0 < entry['size'] <= 2**33, 'Invalid image size')
    validate_identity(entry)
    require(VERSION.fullmatch(entry['version']) and VERSION.fullmatch(entry['level'])
            and re.fullmatch('[0-9a-f]{64}', entry['sha256']), 'Invalid catalog identity')


def load():
    data = json.loads((LIB / 'catalog.json').read_bytes())
    require(data.keys() == {'schema', 'entries'} and data['schema'] == 1, 'Unsupported catalog version')
    host = platform.freedesktop_os_release()
    require(host.get('ID') == 'bluefin-dakota', 'Unsupported host')
    level = host.get('SYSEXT_LEVEL')
    result = {}
    for entry in data['entries']:
        validate(entry)
        require(entry['id'] not in result and entry['level'] == level, 'Duplicate or incompatible entry')
        result[entry['id']] = entry
    validate_graph(result)
    return result


def run(*args, expect_empty=False, timeout=180):
    result = subprocess.run(args, check=True, stdout=subprocess.PIPE if expect_empty else sys.stderr,
                            timeout=timeout, env=ENV)
    if expect_empty:
        require(not result.stdout.strip(), 'Extension is still mounted. Retry after restart.')


def unit_is(verb, unit):
    # "static" and "disabled" also exit successfully or print nothing useful.
    result = subprocess.run(['/usr/bin/systemctl', 'is-' + verb, unit], stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, text=True, timeout=30, env=ENV)
    return result.stdout.strip() == verb


def unit_enabled(unit):
    return unit_is('enabled', unit)


def unit_failed(unit):
    return unit_is('failed', unit)


class Waiting(ValueError):
    """The OS update should be tried again later."""


class Busy(ValueError):
    """Another change holds the lock."""


class Damaged(ValueError):
    """The file is not the pinned image."""


class Cancelled(ValueError):
    """Control Center cancelled the download, or is gone."""
    def __init__(self):
        super().__init__('Download cancelled')


class Reporter:
    """One JSON object per line for Control Center, when it asks for progress.

    It holds the other end of our standard input. Closing that end cancels a
    download, and Control Center exiting closes it too. Nothing else can be
    cancelled: a merge always finishes or is undone.
    """
    def __init__(self, enabled=False):
        self.enabled = enabled
        self.last = None

    def send(self, **fields):
        if not self.enabled or fields == self.last:
            return
        self.last = fields
        try:
            os.write(1, json.dumps(fields).encode() + b'\n')
        except OSError:
            pass  # Control Center is gone. Its closed input says so where that matters.

    def cancelled(self):
        if not self.enabled:
            return False
        with selectors.PollSelector() as selector:
            selector.register(0, selectors.EVENT_READ)
            return bool(selector.select(0))


def transfer(args, reporter, progress, timeout):
    """Run systemd-sysupdate, pass on its own progress and stop it on request."""
    with tempfile.TemporaryDirectory(dir=LINKS.parent) as tmp, \
            socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as notify, selectors.PollSelector() as selector:
        address = str(Path(tmp) / 'notify')
        notify.bind(address)
        proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=sys.stderr,
                                env=ENV | {'NOTIFY_SOCKET': address})
        try:
            pidfd = os.pidfd_open(proc.pid)
            try:
                selector.register(pidfd, selectors.EVENT_READ, 'exit')
                selector.register(notify, selectors.EVENT_READ, 'notify')
                if reporter.enabled:
                    selector.register(0, selectors.EVENT_READ, 'cancel')
                deadline = time.monotonic() + timeout
                while True:
                    ready = {key.data for key, _ in selector.select(max(0, deadline - time.monotonic()))}
                    if 'notify' in ready:
                        percent = re.search(rb'^X_SYSUPDATE_PROGRESS=([0-9]{1,3})$', notify.recv(65536), re.M)
                        if percent:
                            progress(min(int(percent[1]), 100))
                    if 'exit' in ready:
                        if proc.wait():
                            raise subprocess.CalledProcessError(proc.returncode, args)
                        return
                    if 'cancel' in ready:
                        raise Cancelled
                    if time.monotonic() >= deadline:
                        raise subprocess.TimeoutExpired(args, timeout)
            finally:
                os.close(pidfd)
        finally:
            if proc.poll() is None:
                # sysupdate stops its own downloader when it is asked to stop.
                proc.terminate()
                try:
                    proc.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


def owned(path, directory=False):
    st = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    require(kind(st.st_mode) and st.st_uid == 0 and not st.st_mode & 0o022, f'Unsafe object: {path}')


def secure_dir(path):
    # Do not follow a pre-existing link at any managed directory boundary.
    for part in [*reversed(path.parents), path]:
        part.mkdir(exist_ok=True, mode=0o755)
        owned(part, directory=True)


def sync_dir(path):
    fd = os.open(path, os.O_DIRECTORY | os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class Selection:
    def __init__(self, entry):
        self.entry = entry
        self.name = entry['id']
        self.wanted = STATE / 'enabled' / self.name
        self.directory = STATE / 'cache' / self.name / entry['level']
        self.image = self.directory / f"{self.name}_{entry['version']}.raw"
        self.link = LINKS / f'{self.name}.raw'
        self.release = RELEASES / f'extension-release.{self.name}'
        self.binaries = [BINDIR / n for n in entry['binaries']]
        self.service = SERVICES.get(self.name)
        # Set by a native edition whose own copy of the service was enabled.
        self.carried = STATE / 'services' / self.name

    def state(self):
        if self.release.exists():
            return 'active' if (self.link.is_symlink() and self.link.readlink() == self.image
                                and all(p.is_file() for p in self.binaries)) else 'conflict'
        if any(os.path.lexists(p) for p in self.binaries):
            return 'built-in'
        if self.wanted.exists():
            return 'unavailable'
        return 'cached' if self.image.is_file() else 'absent'

    def missing_until_restart(self):
        return (self.name == 'virtualization' and self.state() == 'unavailable'
                and (LINKS.parent / 'dakota-virtualization-pending').exists())

    def describe(self, incoming=None):
        state = self.state()
        if self.name == 'virtualization':
            if state == 'active' and not self.wanted.exists():
                state = 'pending-disable'
            elif self.missing_until_restart():
                state = 'pending-enable'
        result = dict(id=self.name, name=self.entry['name'], version=self.entry['version'], state=state,
                      size=self.entry.get('size', 0))
        if self.name in REQUIRES:
            result['requires'] = list(REQUIRES[self.name])
        if (incoming and state in ('active', 'pending-enable', 'unavailable')
                and incoming['version'] != result['version']):
            result['stagedVersion'] = incoming['version']
        # Control Center shows these as they are and knows no states itself.
        result.update(summary=self.summary(result), requested=state in ('active', 'unavailable', 'pending-enable'),
                      changeable=state not in ('built-in', 'conflict'))
        return result

    def summary(self, row):
        state = row['state']
        if state == 'built-in':
            return 'Included in the OS image. Cannot be uninstalled here.'
        if state == 'conflict':
            return 'Another installation is present'
        text = {
            'active': 'Installed',
            'cached': 'Disabled · Download kept for offline use',
            'absent': 'Downloads when enabled',
            'unavailable': 'Unavailable · Retries by itself, or switch off and on to retry now',
            'pending-enable': 'Restart to enable virtualization',
            'pending-disable': 'Still active until restart. Shut down guests first.',
        }[state]
        if state == 'active' and self.name == 'gaming':
            text = 'Restart after changes for Gaming Mode and controllers'
        if state == 'active' and self.name in MANUAL_SERVICES:
            text = 'Installed · Services are managed separately'
        if state == 'active' and self.name in HOST_SERVICES:
            failed = [unit.removesuffix('.service') for unit in HOST_SERVICES[self.name] if unit_failed(unit)]
            text = ('Installed · Failed to start: ' + ', '.join(failed) if failed
                    else 'Installed · Its services start and stop with it')
        if state == 'absent' and self.name in ('gaming', 'virtualization'):
            text = 'Download and restart to enable all features'
        parts = [row['version']]
        if row['size']:
            parts.append(f"{row['size'] / 2**20:.1f} MiB")
        if 'stagedVersion' in row:
            parts.append('After OS update: ' + row['stagedVersion'])
        elif self.name in waiting_for():
            parts.append('The next OS update is waiting for a download')
        return ' · '.join([*parts, text])

    def inspect(self, root, seen, *, checkout=False):
        marker = self.release.relative_to('/')
        allowed = {p.relative_to('/') for p in self.binaries}
        unit = Path('usr/lib/systemd/system') / (SERVICES.get(self.name, self.name) + '.service')
        optional = {unit, Path(f'usr/lib/systemd/user/{self.name}.service'),
                    Path(f'usr/lib/systemd/user-preset/80-{self.name}.preset')}
        licenses = (Path('usr/share/licenses') / self.name, Path('usr/share/licenses/bluefin') / self.name)
        trees = tuple(map(Path, TREES.get(self.name, ())))
        extra = set(map(Path, EXTRA.get(self.name, ())))
        required = allowed | extra | {marker}
        executables = allowed.copy()
        if self.name == 'virtualization':
            # System services, sockets, authorization and guest agents belong to the host.
            optional.clear()
            executables.update(map(Path, VM_HELPERS))
        if self.name in ('docker', 'developer-tools', 'amd-rocm', 'intel-oneapi',
                         'nvidia-container', 'cuda-development', 'nvidia-dgx'):
            # Their units and authorization belong to the host too.
            optional.clear()
        if self.name == 'docker':
            executables.update(map(Path, DOCKER_PLUGINS))
        if self.name == 'gaming':
            # Only the named session units, never system units or presets.
            optional.clear()
            executables.update(map(Path, GAMING_EXECUTABLES))
        if self.service:
            required.add(unit)
        parents = {p for f in required | optional | {*trees, *licenses} for p in f.parents}
        links = []
        # A rootless BuildStream checkout belongs to the builder. Repart
        # normalizes it to root:root. Mounted DDIs must already be root-owned.
        owner = (os.getuid(), os.getgid()) if checkout else (0, 0)
        found = set()
        for path in sorted(root.rglob('*')):
            rel = path.relative_to(root)
            st = path.lstat()
            mode = stat.S_IMODE(st.st_mode)
            require((st.st_uid, st.st_gid) == owner and not os.listxattr(path, follow_symlinks=False),
                    f'Unexpected ownership or attributes: {rel}')
            dest = Path('/') / rel
            license_file = any(rel.is_relative_to(p) for p in licenses)
            subtree = any(rel.is_relative_to(p) for p in trees)
            if stat.S_ISDIR(st.st_mode):
                require(mode == 0o755 and (rel in parents or license_file or subtree), f'Unsafe directory: {rel}')
                require(rel not in seen, f'Collision: {rel}')
                if not checkout and os.path.lexists(dest):
                    owned(dest, directory=True)
                    base = dest.lstat()
                    require(base.st_gid == 0 and stat.S_IMODE(base.st_mode) == mode, f'Ancestor mismatch: {rel}')
            else:
                if stat.S_ISLNK(st.st_mode):
                    if self.name == 'gaming' and rel in extra:
                        require(str(rel) in ('usr/lib/ld-linux.so.2', 'usr/share/wayland-sessions/gamescope-session.desktop'),
                                f'Unexpected Gaming link: {rel}')
                    require(((trees and (subtree or rel in allowed)) or rel in extra)
                            and not path.readlink().is_absolute(), f'Unsafe file: {rel}')
                    # Never allow a relative target to walk above the image's
                    # /usr, even if it would happen to walk back in at checkout.
                    depth = len(rel.parts) - 2
                    for part in path.readlink().parts:
                        depth += -1 if part == '..' else 1
                        require(depth >= 0, f'Escaping extension link: {rel}')
                    links.append(path)
                else:
                    executable = rel in executables or rel == Path('usr/libexec/virtiofsd')
                    if subtree or (rel in extra and str(rel).startswith(LIB64 + '/lib')):
                        valid_mode = mode in (0o644, 0o755)
                    else:
                        valid_mode = mode == (0o755 if executable else 0o644)
                    require(stat.S_ISREG(st.st_mode) and valid_mode, f'Unsafe file: {rel}')
                require(rel in required or rel in optional or license_file or subtree, f'Unexpected path: {rel}')
                require(rel not in seen and (checkout or not os.path.lexists(dest)), f'Collision: {rel}')
                found.add(rel)
        require(required <= found, 'Missing extension files')
        for path in links:
            # No external, dangling or cyclic targets. Check after admitting all
            # files so another extension cannot supply the target of a link.
            try:
                target = path.resolve(strict=True)
            except (OSError, RuntimeError) as error:
                raise ValueError(f'Invalid extension link: {path}') from error
            require(target.is_relative_to(root / 'usr'), f'Escaping extension link: {path}')
        for rel in executables:
            binary = root / rel
            require(binary.is_file() and stat.S_IMODE(binary.stat().st_mode) == 0o755, f'Invalid executable: {rel}')
        arch = {'x86_64': 'x86-64', 'aarch64': 'arm64'}[platform.machine()]
        expected = (f"ID=bluefin-dakota\nSYSEXT_LEVEL={self.entry['level']}\nSYSEXT_ID={self.name}\n"
                    f"SYSEXT_VERSION_ID={self.entry['version']}\nARCHITECTURE={arch}\n")
        if unit in found:
            expected += 'EXTENSION_RELOAD_MANAGER=1\n'
        require((root / marker).read_text() == expected, 'Wrong extension identity')
        return found

    def verify_file(self, image):
        # The pins name one exact file, whatever is inside it.
        owned(image)
        if 'size' in self.entry and image.stat().st_size != self.entry['size']:
            raise Damaged(f'Unexpected image size for {self.name}')
        with image.open('rb') as src:
            if hashlib.file_digest(src, 'sha256').hexdigest() != self.entry['sha256']:
                raise Damaged(f'Unexpected image for {self.name}')

    def verify(self, seen):
        image = self.image
        self.verify_file(image)
        with tempfile.TemporaryDirectory(dir='/run') as tmp:
            run('/usr/bin/systemd-dissect', '--read-only', '--image-policy=' + POLICY, '--mount', image, tmp)
            try:
                found = self.inspect(Path(tmp), seen)
            finally:
                run('/usr/bin/systemd-dissect', '--umount', tmp)
        seen.update(found)

    def timeout(self):
        return max(SHORTEST_LIMIT, self.entry.get('size', 0) // SLOWEST_DOWNLOAD)

    def drop_partial(self):
        # Only this component's exact incomplete transfer can be retried.
        partial = self.directory / ('.sysupdate.partial.' + self.image.name)
        if os.path.lexists(partial):
            owned(partial)
            partial.unlink()

    def download(self, reporter=Reporter(), progress=lambda percent: None):
        secure_dir(self.directory)
        if self.image.exists():
            return
        self.drop_partial()
        # --cleanup=no does not disable sysupdate's implicit vacuum.
        # Leave room for this acquisition without evicting any revision:
        # a rollback can still pin even the oldest image in the directory.
        slots = max(6, 2 + sum(1 for _ in self.directory.iterdir()))
        try:
            transfer(['/usr/lib/systemd/systemd-sysupdate', '--component=dakota-'+self.name,
                      '--verify=yes', '--cleanup=no', f'--instances-max={slots}', 'update', self.entry['version']],
                     reporter, progress, self.timeout())
        except subprocess.SubprocessError as error:
            raise ValueError(f"Could not download {self.entry['name']}. "
                             'Check the network connection and free space, then try again.') from error
        finally:
            self.drop_partial()

    def fetch(self):
        self.download()
        try:
            self.verify(set())
        except Damaged:
            # Otherwise every later attempt finds the same bad file.
            self.image.unlink()
            raise

    def prefetch(self, endpoint):
        # Do not run the candidate's sysupdate definitions on the booted OS.
        # Use the same signed transfer and size cap as bootc's graphics path.
        # Check only that this is the pinned file. What it may contain is for
        # the OS that uses it to say, at its first boot: this one is older, and
        # refusing what it does not know would leave the extension missing.
        secure_dir(self.directory)
        if os.path.lexists(self.image):
            try:
                self.verify_file(self.image)
                return
            except Damaged:
                self.image.unlink()
        with tempfile.TemporaryDirectory(dir=self.directory) as tmp:
            raw = Path(tmp) / self.image.name
            run('/usr/lib/systemd/systemd-pull', '--direct', '--verify=signature', '--convert-qcow2=no',
                f"--size-max={self.entry['size']}", 'raw', endpoint + raw.name, raw,
                timeout=self.timeout())
            self.verify_file(raw)
            with raw.open('rb') as stream:
                os.fsync(stream.fileno())
            # Never overwrite a previously published revision, even after a race.
            os.link(raw, self.image)
        sync_dir(self.directory)

    def busy(self):
        paths = {str(path) for p in self.binaries for path in (p, p.resolve())}
        if self.name == 'virtualization':
            paths.update('/' + path for path in VM_HELPERS)
        if self.name == 'docker':
            paths.update('/' + path for path in DOCKER_PLUGINS)
        for exe in Path('/proc').glob('[0-9]*/exe'):
            try:
                if str(exe.readlink()).removesuffix(' (deleted)') in paths:
                    return True
            except (FileNotFoundError, ProcessLookupError):
                continue
        return False

    def remove(self):
        # Explicit uninstall of a disabled revision only. Never vacuum all
        # versions or touch another deployment's intent or user data.
        require(not os.path.lexists(self.wanted) and not os.path.lexists(self.link)
                and self.state() == 'cached', 'Disable the extension first')
        secure_dir(self.directory)
        owned(self.image)
        require(self.image.stat().st_nlink == 1 and not self.busy(), 'Extension is in use')
        run('/usr/bin/losetup', '--list', '--noheadings', '--output', 'NAME',
            '--associated', self.image, expect_empty=True)
        self.image.unlink()
        sync_dir(self.directory)

    def link_to(self, target):
        if target is None:
            self.link.unlink(missing_ok=True)
        else:
            with tempfile.TemporaryDirectory(dir=LINKS.parent) as d:
                tmp = Path(d) / self.link.name
                tmp.symlink_to(target)
                tmp.replace(self.link)

    def check(self):
        require(self.state() not in ('built-in', 'conflict'), 'Already supplied by the host or another extension')
        require(not os.path.lexists(LINKS / self.name) and not any(
            os.path.lexists(p / self.link.name) or os.path.lexists(p / self.name)
            for p in (Path('/etc/extensions'), Path('/var/lib/extensions'))), 'Unmanaged extension')

    def start_host_services(self, units):
        # The extension works without them. Its row reports one that failed.
        for unit in units:
            try:
                run('/usr/bin/systemctl', 'enable', '--now', unit)
            except (OSError, subprocess.SubprocessError) as error:
                print(f'Not starting {unit}: {error}', file=sys.stderr)

    def start_boot_units(self):
        for unit in BOOT_UNITS.get(self.name, ()):
            try:
                run('/usr/bin/systemctl', 'start', '--no-block', unit)
            except (OSError, subprocess.SubprocessError) as error:
                print(f'Not starting {unit}: {error}', file=sys.stderr)

    def apply(self, enable, seen=None):
        self.check()
        secure_dir(LINKS)
        secure_dir(self.wanted.parent)
        old = None
        if os.path.lexists(self.link):
            require(self.link.is_symlink() and self.link.readlink() == self.image, 'Unmanaged selection')
            old = self.image
        if seen is not None:
            if self.wanted.exists():
                owned(self.wanted)
                secure_dir(self.directory)
                self.verify(seen)
                self.link_to(self.image)
            return
        if self.name == 'virtualization':
            # A live unmerge can strand guests and leave PID 1 or PolicyKit
            # seeing a different filesystem. Only change the next boot's intent.
            if enable and self.state() != 'active':
                self.fetch()
            self.save_intent(enable)
            pending = LINKS.parent / 'dakota-virtualization-pending'
            if enable and self.state() != 'active':
                pending.touch()
            else:
                pending.unlink(missing_ok=True)
            return
        previously_wanted = self.wanted.exists()
        services = HOST_SERVICES.get(self.name, ())
        enabled = [unit for unit in services if unit_enabled(unit)]
        if enable:
            if self.state() != 'active':
                self.fetch()
        else:
            try:
                if services:
                    run('/usr/bin/systemctl', 'disable', '--now', *services)
                require(not self.busy(), 'Stop the running application before disabling it')
            except Exception:
                self.start_host_services(enabled)
                raise
        target = self.image if enable else None
        refresh = old != target or (enable and self.state() != 'active')
        try:
            if refresh:
                self.link_to(target)
                run('/usr/bin/systemd-sysext', 'refresh')
                if enable:
                    require(self.state() == 'active', 'Extension was not merged')
                else:
                    require(not self.release.exists() and not any(p.exists() for p in self.binaries),
                            'Extension is still visible')
            self.save_intent(enable)
        except Exception:
            if refresh:
                self.link_to(old)
                run('/usr/bin/systemd-sysext', 'refresh')
            if previously_wanted != self.wanted.exists():
                self.save_intent(previously_wanted)
            if not enable:
                self.start_host_services(enabled)
            raise
        if enable:
            # A retry after an update keeps what "systemctl disable" chose.
            self.start_host_services(enabled if previously_wanted else services)
            self.start_boot_units()

    def save_intent(self, enable):
        if enable:
            if not self.wanted.exists():
                with self.wanted.open('xb') as marker:
                    os.fsync(marker.fileno())
        else:
            self.wanted.unlink(missing_ok=True)
            self.carried.unlink(missing_ok=True)
        sync_dir(self.wanted.parent)

    def start(self):
        # The boot transaction is computed before extensions merge, so PID 1
        # skips an enabled unit that only an extension supplies.
        unit = self.service + '.service'
        if os.path.lexists(self.carried):
            owned(self.carried)
            # This unit has no [Install] section. Create the same link the
            # native preset made, so "systemctl disable" still removes it.
            run('/usr/bin/systemctl', 'add-wants', 'multi-user.target', unit)
            self.carried.unlink()
            sync_dir(self.carried.parent)
        if unit_enabled(unit):
            run('/usr/bin/systemctl', 'start', '--no-block', unit)


def record_deployment(digest, entries):
    require(DEPLOYMENT.fullmatch(digest), 'Invalid deployment digest')
    folder = STATE / 'deployments'
    secure_dir(folder)
    receipt = folder / digest
    if os.path.lexists(receipt):
        owned(receipt)
        require(json.loads(receipt.read_bytes()) == entries, 'Deployment catalog changed')
        return
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        path = Path(tmp) / 'pins'
        with path.open('x') as stream:
            json.dump(entries, stream)
            stream.flush()
            os.fsync(stream.fileno())
        path.rename(receipt)
    sync_dir(folder)


def read_receipt(path):
    owned(path)
    entries = json.loads(path.read_bytes())
    require(isinstance(entries, list) and entries, 'Empty deployment catalog')
    for entry in entries:
        validate(entry)
    require(len({e['id'] for e in entries}) == len(entries), 'Duplicate deployment entry')
    return entries


def deployment_status(timeout=5):
    return json.loads(subprocess.check_output(['/usr/bin/bootc', 'status', '--json'], timeout=timeout,
                                              stderr=subprocess.DEVNULL))['status']


def staged_catalog():
    # A candidate can fail staging, be replaced, or be cancelled. Never
    # present a downloaded revision alone as an impending change.
    folder = STATE / 'deployments'
    if folder.is_dir():
        try:
            staged = deployment_status().get('staged')
            if staged:
                digest = staged['composefs']['verity']
                require(DEPLOYMENT.fullmatch(digest), 'Unknown staged deployment')
                return {e['id']: e for e in read_receipt(folder / digest)}
        except (KeyError, ValueError, TypeError, OSError, subprocess.SubprocessError):
            pass  # Status is optional for local list and unavailable on live media.
    return {}


def incoming_entries(plan):
    # The plan comes from a newer OS. Read what downloading needs and leave out
    # anything unknown, or a new field would cost users their extensions.
    require(isinstance(plan, dict) and plan.get('schema') == 1 and STREAM.fullmatch(plan['endpoint']),
            'Unexpected prefetch source')
    require(isinstance(plan['entries'], list) and plan['entries'], 'Empty catalog plan')
    candidates = {}
    for source in plan['entries']:
        entry = {key: value for key, value in source.items() if key in FIELDS | {'size'}}
        validate(entry)
        name = entry['id']
        require(name not in candidates and 'size' in entry, 'Missing size or duplicate candidate')
        candidates[name] = entry
    # Images from before downloads.json do not say. Assume nothing changed.
    requires = plan.get('requires', REQUIRES)
    require(isinstance(requires, dict), 'Invalid catalog requires')
    validate_graph(candidates, requires)
    return candidates, requires


def write_waiting(**fields):
    with tempfile.TemporaryDirectory(dir=STATE) as tmp:
        path = Path(tmp) / WAITING.name
        path.write_text(json.dumps(fields))
        path.replace(WAITING)


def read_waiting():
    try:
        owned(WAITING)
        data = json.loads(WAITING.read_bytes())
        return dict(since=float(data['since']), names=list(data['names']), waiting=data['waiting'] is True)
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f'Ignoring {WAITING}: {error}', file=sys.stderr)
        return None


def waiting_for():
    data = read_waiting()
    return data['names'] if data and data['waiting'] else []


def wait(names, reason):
    # Never veto an update for good: only a wait that is known to end counts.
    # A clock that went backwards ends it too, and so does any error here.
    now = time.time()
    since = (read_waiting() or {'since': now})['since']
    waiting = 0 <= now - since < LONGEST_WAIT
    write_waiting(since=since, names=names, waiting=waiting)
    if waiting:
        raise Waiting(f'{reason} Trying again for up to {(LONGEST_WAIT - (now - since)) / 60:.0f} minutes, '
                      'then updating anyway.')
    print(f'{reason} Updating anyway.', file=sys.stderr)


def pci_devices(vendor, *classes):
    for device in PCI.iterdir():
        try:
            if ((device / 'vendor').read_text().strip().lower() == vendor
                    and (device / 'class').read_text().strip().startswith(classes)):
                yield device
        except OSError:
            continue


def nvidia_display():
    # The same test as the live installer: any NVIDIA display controller,
    # including the secondary one on a hybrid laptop, but not its audio.
    return any(pci_devices(NVIDIA, DISPLAY))


def nvidia_status():
    cards = list(pci_devices(NVIDIA, DISPLAY))
    if not cards:
        return 'No NVIDIA card found'
    if any(os.path.basename(os.path.realpath(card / 'driver')) == 'nvidia' for card in cards):
        try:
            return f'Card found · Driver {NVIDIA_VERSION.read_text().strip()} in use'
        except OSError:
            return 'Card found · Driver in use'
    return 'Card found · NVIDIA driver not in use. CUDA programs and GPU containers need it.'


def select_graphics():
    # Hardware decides, not the edition, so a migration ends where a fresh
    # install on this machine would. Never replace an existing selection.
    if os.path.lexists(GRAPHICS) or not nvidia_display():
        return
    secure_dir(GRAPHICS.parent)
    with tempfile.TemporaryDirectory(dir=GRAPHICS.parent) as tmp:
        path = Path(tmp) / GRAPHICS.name
        with path.open('x') as stream:
            stream.write('graphics\n')
            stream.flush()
            os.fsync(stream.fileno())
        path.rename(GRAPHICS)
    sync_dir(GRAPHICS.parent)
    print('Selecting NVIDIA graphics where the next deployment supports this card', file=sys.stderr)


def check_graphics():
    # bootc staged this deployment for a card on the driver's list. If
    # another driver still has that card, say so: the desktop comes up
    # either way and nothing else reports it. A card that is not on the
    # list, or was unplugged, is not this deployment's to drive.
    supported = set(DEVICES.read_text().split())
    wrong = []
    for device in sorted(PCI.iterdir()):
        try:
            pair = ':'.join((device / name).read_text().strip().lower().removeprefix('0x')
                            for name in ('vendor', 'device'))
        except OSError:
            continue
        if pair in supported:
            driver = device / 'driver'
            name = os.path.basename(os.readlink(driver)) if driver.is_symlink() else 'no driver'
            if name != 'nvidia':
                wrong.append(f'{device.name} ({pair}) has {name}')
    require(not wrong, 'NVIDIA graphics are selected but not in use: ' + ', '.join(wrong))
    # The desktop loads the driver's libraries through these directories as
    # an ordinary user. Root can read them regardless, so check the modes.
    closed = [str(path) for image in sorted(IMAGES.iterdir()) for path in (IMAGES, image, image / 'usr')
              if not path.is_dir() or path.stat().st_mode & 0o005 != 0o005]
    require(not closed, 'NVIDIA libraries are not readable by users: ' + ', '.join(sorted(set(closed))))


def migration_pending():
    # Staging is not installing: power loss before a clean shutdown drops the
    # staged image and leaves the marker. migrate() keeps a receipt for each
    # modular image, so one in the rollback slot shows that it was installed
    # and that this edition was entered again, by hand or by a fallback.
    # Remember that, because the slot changes with the next update.
    # Earlier bootstraps left an empty marker, which cannot tell a lost update
    # from a deliberate return. Leave those machines where they are.
    if not os.path.lexists(SWITCHED):
        return True
    owned(SWITCHED)
    if SWITCHED.read_text().strip() != 'staged':
        return False
    folder = STATE / 'deployments'
    receipts = {path.name for path in folder.iterdir()} if folder.is_dir() else set()
    status = deployment_status(timeout=60)
    def prepared(role):
        return bool(status.get(role)) and status[role]['composefs']['verity'] in receipts
    if prepared('rollback'):
        with SWITCHED.open('w') as stream:
            stream.write('installed\n')
            stream.flush()
            os.fsync(stream.fileno())
        return False
    return not prepared('staged')


def migrate(plan, target):
    # A native edition has no catalog of its own. Software it ships itself
    # and the incoming OS offers only as an extension must be verified on
    # disk before that OS is staged. Nothing here is optional: any error
    # stops the switch and leaves the running edition as it was.
    candidates, _ = incoming_entries(plan)
    require('systemd.sysext=0' not in Path('/proc/cmdline').read_text().split(),
            'Extensions are disabled on the kernel command line')
    replaced = [item for item in map(Selection, candidates.values()) if item.state() == 'built-in']
    for item in replaced:
        item.prefetch(plan['endpoint'])
    record_deployment(target, list(candidates.values()))
    # Record intent only once every replacement is present. Availability
    # carries over; a service that was not enabled here stays that way.
    for item in replaced:
        secure_dir(item.wanted.parent)
        item.save_intent(True)
        if item.service and unit_enabled(item.service + '.service'):
            secure_dir(item.carried.parent)
            with item.carried.open('wb') as marker:
                os.fsync(marker.fileno())
            sync_dir(item.carried.parent)
        print(f'Carrying {item.name} into the next deployment', file=sys.stderr)
    # bootc reads the selection once this helper returns. If the incoming
    # driver supports this card it fails the switch unless it can acquire
    # and verify the driver images. Otherwise it leaves the card to nouveau.
    select_graphics()


def prefetch(catalog, plan, target):
    # Only fetch what the incoming OS lists for the extensions in use. It
    # decides at its first boot whether and how to turn them on.
    candidates, requires = incoming_entries(plan)
    record_deployment(target, list(candidates.values()))
    needed, missing = {}, []
    for name in dict.fromkeys([*candidates, *catalog]):
        if not Selection(candidates.get(name) or catalog[name]).wanted.exists():
            continue
        if name not in candidates:
            print(f'{name} is not part of the next OS version', file=sys.stderr)
            continue
        needed.update(dict.fromkeys(dependency_order(candidates, name, requires)))
    for name in needed:
        incoming = Selection(candidates[name])
        current = catalog.get(name)
        try:
            # Never reinterpret an installed revision or change the running
            # selection. Only the next OS may activate its own pins.
            if current and incoming.image == Selection(current).image:
                require(incoming.entry['sha256'] == current['sha256'], 'Reused version with different contents')
            incoming.prefetch(plan['endpoint'])
        except subprocess.SubprocessError as error:
            print(f'Could not download {name}: {error}', file=sys.stderr)
            missing.append(name)
        except (OSError, ValueError) as error:
            # Waiting would not help.
            print(f'Deferring prefetch of {name}: {error}', file=sys.stderr)
    if missing:
        wait(missing, f"Could not download {words([candidates[name]['name'] for name in missing])}.")
    else:
        WAITING.unlink(missing_ok=True)


def reclaim(catalog):
    # Booted and incoming catalogs both reserve revisions. Any deployment
    # without a receipt vetoes collection, including pinned or staged ones.
    fd = os.open(DEPLOYMENTS, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
    try:
        # Patched bootc takes the same exclusive directory lock for mutations.
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        status = deployment_status()
        current = status['booted']['composefs']['verity']
        live = {p.name for p in DEPLOYMENTS.iterdir() if p.is_dir()}
        require(current in live and all(DEPLOYMENT.fullmatch(d) for d in live), 'Unknown deployment')
        for role in ('rollback', 'staged'):
            if status.get(role):
                require(status[role]['composefs']['verity'] in live, 'Inconsistent deployment state')
        folder = STATE / 'deployments'
        record_deployment(current, list(catalog.values()))
        records = {path.name: read_receipt(path) for path in folder.iterdir() if DEPLOYMENT.fullmatch(path.name)}
        if not live <= records.keys():
            return
        protected = {Selection(e).image for key in live for e in records[key]}
        for key in records.keys() - live:
            for entry in records[key]:
                item = Selection(entry)
                if item.image in protected or not os.path.lexists(item.image):
                    continue
                secure_dir(item.directory)
                owned(item.image)
                require(item.image.stat().st_nlink == 1, 'Linked cache revision')
                with item.image.open('rb') as src:
                    require(hashlib.file_digest(src, 'sha256').hexdigest() == entry['sha256'],
                            'Unrecognized cache revision')
                if item.link.is_symlink():
                    require(item.link.resolve() != item.image, 'Active cache revision')
                run('/usr/bin/losetup', '--list', '--noheadings', '--output', 'NAME',
                    '--associated', item.image, expect_empty=True)
                item.image.unlink()
                sync_dir(item.directory)
            (folder / key).unlink()
    finally:
        os.close(fd)


def adopt_requirements(entries):
    # An update can give an extension in use a new requirement. Turn that on
    # too, as switching the extension on would have done.
    by_id = {entry['id']: entry for entry in entries}
    for name in by_id:
        if not Selection(by_id[name]).wanted.exists():
            continue
        for req in dependency_order(by_id, name):
            item = Selection(by_id[req])
            try:
                if not item.wanted.exists() and item.state() != 'built-in':
                    print(f'Turning on {req}, which {name} now needs', file=sys.stderr)
                    item.save_intent(True)
            except OSError as error:
                print(f'Cannot turn on {req}: {error}', file=sys.stderr)


def reconcile(entries):
    # /usr belongs to the running deployment, never the pending update.
    # Do not replace active selections, restart services, or infer intent
    # from a cached file. A failed transfer remains requested for next time.
    by_id = {entry['id']: entry for entry in entries}
    for entry in topo_order(by_id):
        item = Selection(entry)
        try:
            if item.state() != 'unavailable' or item.missing_until_restart():
                continue
            owned(item.wanted)
            missing = [req for req in REQUIRES.get(item.name, ()) if Selection(by_id[req]).state() != 'active']
            if missing:
                print(f"Deferring {item.name}: waiting for {', '.join(missing)}", file=sys.stderr)
                continue
            item.apply(True)
            if item.service and item.state() == 'active':
                item.start()  # as the boot would have, had the image been there
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            print(f'Deferring {item.name}: {error}', file=sys.stderr)


def retry(catalog):
    # Run by a timer. The jobs that update the OS take over after this period,
    # so a download that keeps failing is not repeated all day.
    if (time.monotonic() < LONGEST_WAIT
            and any(item.state() == 'unavailable' and not item.missing_until_restart()
                    for item in map(Selection, catalog.values()))):
        with exclusive():
            reconcile(catalog.values())
    data = read_waiting()
    if data and data['waiting'] and time.time() - data['since'] < 2 * LONGEST_WAIT:
        # bootc asks this helper again, so the lock must be free by now.
        try:
            run('/usr/bin/bootc', 'upgrade', '--quiet', timeout=None)
        except subprocess.CalledProcessError:
            print('The OS update is not ready yet', file=sys.stderr)


def start_services(entries):
    for entry in entries:
        item = Selection(entry)
        try:
            if item.service and item.state() == 'active':
                item.start()
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            print(f'Not starting {item.name}: {error}', file=sys.stderr)


def mebibytes(size):
    return f'{size / 2**20:,.0f}'


def words(names):
    return ' and '.join([', '.join(names[:-1]), names[-1]] if len(names) > 1 else names)


def parts_to_enable(catalog, target):
    # The target comes last, after what it needs and is not on yet.
    items = [Selection(catalog[name]) for name in dependency_order(catalog, target)]
    return [item for item in items if item.name == target or item.state() != 'active']


def download_text(name, number, sizes, percent):
    text = 'Downloading ' + name
    if len(sizes) > 1:
        text += f' ({number + 1} of {len(sizes)})'
    if not all(sizes):  # an unknown size: count the parts instead
        return text, (number + percent / 100) / len(sizes)
    done = sum(sizes[:number]) + sizes[number] * percent / 100
    return f'{text} · {mebibytes(done)} of {mebibytes(sum(sizes))} MiB', done / sum(sizes)


def enable(catalog, target, reporter):
    items = parts_to_enable(catalog, target)
    # Refuse before a long download, and turn nothing on until all of it is
    # here. A cancelled download keeps the parts that were complete.
    for item in items:
        item.check()
    missing = [item for item in items if item.state() != 'active' and not item.image.exists()]
    sizes = [item.entry.get('size', 0) for item in missing]
    for number, item in enumerate(missing):
        def progress(percent):
            text, fraction = download_text(item.entry['name'], number, sizes, percent)
            reporter.send(text=text, fraction=fraction, cancel=True)
        progress(0)
        item.download(reporter, progress)
    if missing and reporter.cancelled():
        raise Cancelled
    reporter.send(text='Installing…')
    for item in items:
        item.apply(True)


def blocking(catalog, target):
    # Names of the entries that are on, or requested, and need this one.
    items = [Selection(catalog[name]) for name in dependents(catalog, target)]
    return [item.entry['name'] for item in items
            if item.wanted.exists() or item.state() in ('active', 'unavailable', 'pending-enable')]


def describe(catalog, name, incoming):
    row = Selection(catalog[name]).describe(incoming)
    if row['requested']:
        users = blocking(catalog, name)
        if users and row['changeable']:
            row.update(changeable=False, summary=f"{row['summary']} · Needed by {words(users)}")
        return row
    *others, target = parts_to_enable(catalog, name)
    if others and row['changeable']:
        body = (f"This also turns on {words([item.entry['name'] for item in others])}. "
                f"Turning {row['name']} off later turns off only {row['name']}.")
        sizes = [item.entry.get('size') for item in (*others, target) if not item.image.exists()]
        if not sizes:
            body += ' Everything is already downloaded.'
        elif all(sizes):
            body += f' The total download is {mebibytes(sum(sizes))} MiB.'
        row['confirm'] = dict(title=f"Turn On {row['name']}?", body=body)
    return row


def arrange(rows):
    """Order rows for Control Center, and give each its group."""
    # Software that is on never hides, and entries for one vendor stay together.
    present = {VENDORS.get(row['id']) for row in rows if row.get('requested')}
    notes = {}
    try:
        present.update(vendor for vendor in VENDORS.values() if any(pci_devices(vendor, DISPLAY, ACCELERATOR)))
        notes['NVIDIA'] = nvidia_status()
    except OSError:
        present.update(VENDORS.values())  # cannot tell, so hide nothing
    group_of = {name: title for title, members in GROUPS.items() for name in members}
    members = {title: [] for title in (*GROUPS, None, OTHER_HARDWARE)}
    order = [*group_of, *(row['id'] for row in rows)]
    for row in sorted(rows, key=lambda row: order.index(row['id'])):
        missing = row['id'] in VENDORS and VENDORS[row['id']] not in present
        members[OTHER_HARDWARE if missing else group_of.get(row['id'])].append(row)
    for title, group in members.items():
        if title is None:
            continue
        note = notes.get(title) or ', '.join(row['name'] for row in group)
        for row in group:
            row['group'] = dict(title=title, note=note, expanded=title == 'NVIDIA')
    return [row for group in members.values() for row in group]


@contextlib.contextmanager
def exclusive():
    require(os.geteuid() == 0, 'Administrator authorization required')
    os.umask(0o022)
    secure_dir(STATE)
    fd = os.open(STATE / '.lock', os.O_CREAT | os.O_NOFOLLOW | os.O_RDWR, 0o600)
    with os.fdopen(fd, 'r+b') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise Busy('Another extension change is still running. Try again when it has finished.') from error
        yield


def read_plan():
    raw = sys.stdin.buffer.read(65537)
    require(len(raw) <= 65536, 'Oversized catalog plan')
    return json.loads(raw)


def fetch_incoming(catalog, target):
    with exclusive():
        if 'systemd.sysext=0' in Path('/proc/cmdline').read_text().split():
            return
        run('/usr/bin/systemctl', 'is-enabled', '--quiet', 'systemd-sysext.service')
        prefetch(catalog, read_plan(), target)


def main(args, reporter=Reporter()):
    incoming = len(args) == 2 and args[0] == 'prefetch' and DEPLOYMENT.fullmatch(args[1])
    if not os.path.lexists(LIB / 'catalog.json'):
        if args == ['migration-pending']:
            require(migration_pending(), 'This edition has already switched to its modular image')
            return
        # Patched bootc treats a failure of this request as fatal.
        require(incoming, 'This edition has no extension catalog')
        with exclusive():
            migrate(read_plan(), args[1])
        return
    catalog = load()
    if args == ['list']:
        staged = staged_catalog()
        rows = []
        for entry in catalog.values():
            try:
                rows.append(describe(catalog, entry['id'], staged.get(entry['id'])))
            except OSError as error:
                # Control Center shows a row without a summary as unreadable.
                print(f"Cannot read {entry['id']}: {error}", file=sys.stderr)
                rows.append(dict(id=entry['id'], name=entry['name'], version=entry['version'],
                                 state='unknown', size=entry.get('size', 0)))
        print(json.dumps(arrange(rows)))
        return
    if args == ['check-graphics']:
        check_graphics()
        return
    require(args in (['prepare'], ['reconcile'], ['start'], ['retry'], ['stop-waiting']) or incoming or
            (len(args) == 2 and args[0] in ('enable', 'disable', 'remove') and args[1] in catalog),
            'Unknown request')
    if args == ['retry']:
        require(os.geteuid() == 0, 'Administrator authorization required')
        if 'systemd.sysext=0' not in Path('/proc/cmdline').read_text().split():
            retry(catalog)
        return
    if incoming:
        try:
            fetch_incoming(catalog, args[1])
        except Busy as error:
            wait([], str(error))
        return
    with exclusive():
        if args == ['stop-waiting']:
            data = read_waiting()
            require(data and data['waiting'], 'No OS update is waiting for an extension')
            write_waiting(**data | dict(since=0))
            print('The next attempt updates the OS without waiting for extensions', file=sys.stderr)
            return
        if args == ['start']:
            start_services(catalog.values())
            return
        if args == ['reconcile']:
            if 'systemd.sysext=0' in Path('/proc/cmdline').read_text().split():
                return
            run('/usr/bin/systemctl', 'is-enabled', '--quiet', 'systemd-sysext.service')
            reconcile(catalog.values())
            try:
                reclaim(catalog)
            except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
                print(f'Deferring cache cleanup: {error}', file=sys.stderr)
            return
        if args == ['prepare']:
            adopt_requirements(catalog.values())
            seen = set()
            ready = set()
            for entry in topo_order(catalog):
                if not os.path.lexists(Selection(entry).wanted):
                    continue
                missing = [req for req in REQUIRES.get(entry['id'], ()) if req not in ready]
                if missing:
                    print(f"Skipping {entry['id']}: missing required {', '.join(missing)}", file=sys.stderr)
                    continue
                try:
                    item = Selection(entry)
                    item.apply(True, seen=seen)
                    if item.wanted.exists():
                        ready.add(entry['id'])
                except (OSError, ValueError, subprocess.SubprocessError) as error:
                    print(f"Skipping {entry['id']}: {error}", file=sys.stderr)
            return
        target = args[1]
        item = Selection(catalog[target])
        if args[0] == 'remove':
            item.remove()
        elif args[0] == 'enable':
            enable(catalog, target, reporter)
        else:
            users = blocking(catalog, target)
            require(not users, f"Turn off {words(users)} before {item.entry['name']}")
            reporter.send(text='Turning off…')
            item.apply(False)


def cli(args):
    progress = len(args) == 3 and args[0] in ('enable', 'disable') and args[2] == '--progress'
    reporter = Reporter(progress)
    try:
        main(args[:2] if progress else args, reporter)
    except Waiting as error:
        print(error, file=sys.stderr)
        sys.exit(EX_TEMPFAIL)
    except (KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError) as error:
        text = str(error)
        if isinstance(error, (subprocess.CalledProcessError, subprocess.TimeoutExpired)):
            text = f'{Path(error.cmd[0]).name} failed. The system log has the details.'
        reporter.send(error=text, cancelled=isinstance(error, Cancelled))
        sys.exit(str(error))


if __name__ == '__main__':
    cli(sys.argv[1:])
