#!/bin/bash
# Test credential for scripts/sysext_catalog_test.py. Never run on the host.
set -euo pipefail
[[ $EUID == 0 && $(systemd-detect-virt) == kvm && $0 == /run/credentials/catalog-test.service/checks ]]
grep -qw dakota.live /proc/cmdline
media=/dev/disk/by-id/virtio-catalog-test
[[ $(blockdev --getro "$media") == 1 && -z $(ip route show default) ]]
trap 'echo "CATALOG_FAILED:$LINENO"; journalctl -b -u systemd-sysext -u dakota-virtualization -u virtqemud -u incus -u docker -u containerd --no-pager -n 35' ERR
manager=/usr/libexec/dakota-catalog
helper=/usr/bin/chairlift-updex-helper
unprivileged() { setpriv --reuid=65534 --regid=65534 --clear-groups -- "$@"; }
list() { unprivileged "$manager" list; }
list | tee /run/initial.json
jq -e 'length==15 and all(.state=="absent" and .size > 0)' /run/initial.json
[[ ! -e /usr/bin/virsh && ! -e /usr/libexec/incus/incusd && ! -e /usr/bin/qemu-img ]]
[[ ! -e /usr/bin/dockerd && ! -e /usr/bin/nspawn && ! -e /usr/bin/sar ]]
[[ -x /usr/bin/qemu-ga && -x /usr/libexec/incus/incus-agent ]]
[[ -s /usr/share/polkit-1/actions/org.libvirt.unix.policy ]]
systemctl start dakota-virtualization.service virtqemud.socket incus.socket docker.socket
[[ ! -e /run/sysctl.d/60-libvirtd.conf ]]
[[ ! -S /run/libvirt/virtqemud-sock && ! -S /run/incus/unix.socket && ! -S /run/docker.sock ]]
mapfile -t ids < <(jq -r '.[].id' /run/initial.json)
systemctl is-active display-manager.service
# Installed host support must stay dormant without a verified selection.
systemctl start dakota-gaming.service inputplumber.service
[[ ! -e /run/dakota-gaming-ready && ! -e /run/sysctl.d/60-gaming.conf ]]
[[ ! -e /usr/share/wayland-sessions/gamescope-session-steam.desktop ]]
[[ ! -e /usr/share/polkit-1/actions/org.chimeraos.update.policy ]]
[[ ! -e /usr/bin/steamos-polkit-helpers && ! -e /usr/libexec/ogc/os-update ]]
[[ $(systemctl show -p ActiveState --value inputplumber.service) == inactive ]]
uname -r
mount -t erofs -o ro "$media" /mnt
if [[ -n ${GRAPHICS_EXPECTED:-} ]]; then
  gpgv --keyring /etc/systemd/import-pubring.gpg /mnt/SHA256SUMS.gpg /mnt/SHA256SUMS
  python3 - "$GRAPHICS_EXPECTED" <<'PY'
import hashlib, os, subprocess, sys, tomllib
from pathlib import Path

selected = sys.argv[1] == 'selected'
profile = tomllib.loads(Path('/usr/lib/bootc/boot-images.d/graphics.toml').read_text())
assert set(profile) == {'modules', 'runtime'}
listing = Path('/mnt/SHA256SUMS').read_text().splitlines()
abi = os.uname().release
root, = Path('/sysroot/state/deploy').glob('*/boot-images') if selected else [None]
preference = Path('/var/lib/bootc/boot-images')
assert Path('/usr/bin/nvidia-smi').is_file() == selected
for config in ('modprobe.d/nvidia.conf', 'modprobe.d/blacklist-nouveau.conf', 'modules-load.d/nvidia.conf',
               'systemd/system/nvidia-device-nodes.service',
               'systemd/system/multi-user.target.wants/nvidia-device-nodes.service'):
    assert not os.path.lexists(Path('/usr/lib') / config)
    path = Path('/run') / config
    assert os.path.lexists(path) == selected, path
    if selected:
        image = 'runtime' if config.startswith('systemd/') else 'modules'
        assert path.read_bytes() == (Path('/run/bootc/images') / image / 'usr/lib' / config).read_bytes()
policy = subprocess.run(['modprobe', '--showconfig'], check=True, text=True, capture_output=True)
assert 'Cannot stat directory entry' not in policy.stderr, policy.stderr
assert ('blacklist nouveau' in policy.stdout.splitlines()) == selected
if selected:
    assert preference.read_text() == 'graphics\n'
else:
    assert not preference.exists() and not list(Path('/sysroot/state/deploy').glob('*/boot-images'))
for name, pin in profile.items():
    filename = 'runtime' if name == 'runtime' else ('ogc' if '-ogc' in abi else 'standard')
    assert pin['url'] == f'https://127.0.0.1:5188/graphics/{filename}.raw'
    assert pin['sha256'] + ' *' + filename + '.raw' in listing
    mount = Path('/run/bootc/images') / name
    if not selected:
        assert not mount.exists()
        continue
    raw = root / (name + '.raw')
    assert raw.stat().st_size == pin['size']
    with raw.open('rb') as source:
        assert hashlib.file_digest(source, 'sha256').hexdigest() == pin['sha256']
    # The image's own root is private to root. Only its /usr is exposed, below
    # directories that every user can enter.
    info = subprocess.check_output(['findmnt', '-n', '-o', 'FSTYPE,OPTIONS', '--mountpoint', mount / 'usr'], text=True)
    assert info.startswith('erofs ro,'), info
    for part in (mount.parent, mount, mount / 'usr'):
        assert part.stat().st_mode & 0o005 == 0o005, part
if selected:
    assert Path('/usr/lib/kernel-abi').read_text().strip() == abi
    for module in ('nvidia', 'nvidia-drm', 'nvidia-modeset', 'nvidia-uvm', 'nvidia-peermem'):
        assert subprocess.check_output(['modinfo', '-F', 'vermagic', module], text=True).split()[0] == abi
    deps = subprocess.check_output(['modprobe', '--show-depends', 'nvidia-drm'], text=True)
    assert 'nvidia-drm.ko' in deps and 'modeset=1' in deps and 'fbdev=1' in deps, deps
    for row in deps.splitlines():
        if row.startswith('insmod '):
            assert Path(row.split()[1]).is_file(), row
    print(deps)
    # As the desktop does: this test runs as root, which can read anything.
    for lib in ('libcuda.so.1', 'libnvidia-ml.so.1', 'libGLX_nvidia.so.0', 'libEGL_nvidia.so.0'):
        subprocess.run([sys.executable, '-c', 'import ctypes,sys; ctypes.CDLL(sys.argv[1])', lib], check=True,
                       user=65534, group=65534, extra_groups=[])
print('GRAPHICS_PASS', sys.argv[1], abi)
PY
fi
# Fresh loopback TLS identity exists only in this VM's RAM. It is distinct
# from both the signed listing and the DDI trust shipped in the test OS.
mkdir -p /etc/pki/ca-trust/source/anchors
crt=/etc/pki/ca-trust/source/anchors/catalog-test.crt
openssl req -quiet -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=localhost \
  -addext subjectAltName=IP:127.0.0.1 -keyout /run/https.key -out "$crt"
update-ca-trust extract
python3 - "$crt" <<'PY' &
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from functools import partial
import os, ssl, sys, time

class Handler(SimpleHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith('/netbird_') and not os.path.exists('/run/netbird-ready'):
            self.send_error(404)
            return
        super().do_GET()

    def copyfile(self, source, outputfile):
        # Slow enough to cancel a download while it runs.
        while data := source.read(2**20):
            outputfile.write(data)
            if self.path.endswith('.raw') and os.path.exists('/run/slow'):
                time.sleep(0.05)

s = ThreadingHTTPServer(('127.0.0.1', 5188), partial(Handler, directory='/mnt/web'))
ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
ctx.load_cert_chain(sys.argv[1], '/run/https.key')
s.socket = ctx.wrap_socket(s.socket, server_side=True)
s.serve_forever()
PY
server=$!
curl -fsS --retry 4 --retry-connrefused https://127.0.0.1:5188/SHA256SUMS >/dev/null
if [[ ${CATALOG_DESKTOP:-0} == 1 ]]; then
  touch /run/netbird-ready
  echo CATALOG_READY
  wait "$server"
  exit
fi
# Run the installed post-update hooks, never an OS update on live media.
# Replace only the main command in this disposable guest. A locked catalog
# must not turn a successful update job into a failure or clear any intent.
for service in uupd uupd-manual; do
  systemctl cat "$service.service" | grep -Fx 'ExecStartPost=-/usr/libexec/dakota-catalog reconcile'
  override="/run/systemd/system/$service.service.d"
  mkdir -p "$override"
  printf '%s\n' '[Service]' 'ExecStart=' 'ExecStart=/usr/bin/true' >"$override/99-test.conf"
done
systemctl daemon-reload
for service in uupd uupd-manual; do
  [[ $(systemctl show --value -p ExecStart "$service.service") == *'path=/usr/bin/true ;'* ]]
done
# The retry timer would change states between the checks. Run its job by hand.
systemctl is-active --quiet dakota-catalog-retry.timer
systemctl stop dakota-catalog-retry.timer dakota-catalog-retry.service
state=/var/lib/dakota-catalog
mkdir -p "$state/enabled"
touch "$state/enabled/nebula" "$state/enabled/netbird"
# Force the implicit vacuum boundary. These stand-ins only exercise cache
# retention; no pin or selection points at them, and they must not be mounted.
level=$(jq -r '.entries[0].level' /usr/lib/dakota-catalog/catalog.json)
cache="$state/cache/nebula/$level"
mkdir -p "$cache"
for n in {1..6}; do echo "previous-$n" >"$cache/nebula_0.$n.raw"; done
"$manager" prepare
list | jq -e 'all(if .id=="nebula" or .id=="netbird" then .state=="unavailable" else .state=="absent" end)'
if unprivileged "$manager" reconcile 2>/run/rejected; then exit 1; fi
grep -F 'Administrator authorization required' /run/rejected
flock "$state/.lock" systemctl start uupd-manual.service
journalctl -b -u uupd-manual.service --no-pager | grep -F 'Another extension change is still running'
list | jq -e 'all(if .id=="nebula" or .id=="netbird" then .state=="unavailable" else .state=="absent" end)'
systemctl start uupd.service
journalctl -b -u uupd.service --no-pager | grep -F 'Deferring netbird:'
list | jq -e 'all(if .id=="nebula" then .state=="active" elif .id=="netbird" then .state=="unavailable" else .state=="absent" end)'
touch /run/netbird-ready
systemctl start dakota-catalog-retry.service
list | jq -e 'all(if .id=="nebula" or .id=="netbird" then .state=="active" else .state=="absent" end)'
for n in {1..6}; do grep -Fx "previous-$n" "$cache/nebula_0.$n.raw"; done
echo RECONCILE_PASS
# Ask for the extensions of a made-up update that this manager does not know:
# a new program, a new requirement and new fields. Use the real signed
# transfer. The installed CLI must still reject loopback as a production feed.
python3 - "$manager" <<'PY'
import json, re, runpy, subprocess, sys, urllib.error, urllib.request

manager = runpy.run_path(sys.argv[1])
prefetch, waiting = manager['prefetch'], manager['WAITING']
prefetch.__globals__['STREAM'] = re.compile(r'https://127\.0\.0\.1:[0-9]+/')
catalog = manager['load']()
item = manager['Selection'](catalog['network-management'])
assert item.state() == 'absent'
entries = []
for entry in catalog.values():
    request = urllib.request.Request(f"https://127.0.0.1:5188/{entry['id']}_{entry['version']}.raw", method='HEAD')
    try:
        with urllib.request.urlopen(request) as reply:
            size = int(reply.headers['Content-Length'])
    except urllib.error.HTTPError:
        continue
    entries.append(entry | dict(size=size, binaries=[*entry['binaries'], entry['id'] + '-new'], added='later'))
plan = dict(schema=1, entries=entries, requires={'nebula': ['network-management']}, added='later')

# Nothing answers: wait, then go ahead when the time is up.
offline = plan | dict(endpoint='https://127.0.0.1:5189/')
try:
    prefetch(catalog, offline, 'a' * 128)
    raise SystemExit('The update did not wait')
except ValueError as error:
    assert type(error).__name__ == 'Waiting', repr(error)
assert json.loads(waiting.read_text())['waiting']
subprocess.run([sys.argv[1], 'stop-waiting'], check=True)
prefetch(catalog, offline, 'a' * 128)
assert item.state() == 'absent' and not json.loads(waiting.read_text())['waiting']

prefetch(catalog, plan | dict(endpoint='https://127.0.0.1:5188/'), 'a' * 128)
assert not waiting.exists()
assert item.state() == 'cached' and not item.link.is_symlink() and not item.wanted.exists()
PY
echo PREFETCH_PASS
# Remove a disabled download that was never merged. A long-lived mount
# namespace can legitimately pin a previously active revision until reboot.
if unprivileged "$manager" remove network-management 2>/run/rejected; then exit 1; fi
grep -F 'Administrator authorization required' /run/rejected
udevadm settle
"$manager" remove network-management
list | jq -e 'any(.id=="network-management" and .state=="absent")'
echo UNINSTALL_PASS
if unprivileged "$helper" enable-feature sysext:gaming 2>/run/denied; then exit 1; fi
grep -F 'administrator authorization required' /run/denied
if "$helper" enable-feature sysext:unknown 2>/run/unknown; then exit 1; fi
grep -F 'Unknown request' /run/unknown
# Follow a change through the same pipes as Control Center: progress, cancel,
# a Control Center that dies, and a retry that keeps the finished part.
touch /run/slow
python3 - "$helper" <<'PY'
import json, os, signal, subprocess, sys, time
from pathlib import Path

helper = sys.argv[1]
parts = ['nvidia-container', 'cuda-development', 'nvidia-dgx']
cache = Path('/var/lib/dakota-catalog/cache')

def states():
    rows = json.loads(subprocess.check_output(['/usr/libexec/dakota-catalog', 'list']))
    return [row['state'] for name in parts for row in rows if row['id'] == name]

def start():
    return subprocess.Popen([helper, 'enable-feature', 'sysext:nvidia-dgx'], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, text=True)

def until(proc, wanted):
    for line in proc.stdout:
        row = json.loads(line)
        if row and wanted(row):
            return row
    raise SystemExit('The change ended early')

def rest(proc):
    return [row for row in map(json.loads, proc.stdout) if row]

def check_cancelled():
    for _ in range(300):
        if subprocess.run(['pgrep', '-f', 'dakota-catalog enable|systemd-sysupdate|systemd-pull']).returncode:
            break
        time.sleep(0.1)
    else:
        raise SystemExit('The download is still running')
    assert not list(cache.glob('*/*/.sysupdate.partial.*'))
    assert states() == ['cached', 'absent', 'absent'], states()

proc = start()
row = until(proc, lambda row: 'NVIDIA CUDA (2 of 3)' in row['text'] and row['fraction'] > 0.05)
assert row['cancel'] and 0 < row['fraction'] < 1, row
proc.stdin.close()
last = rest(proc)[-1]
assert proc.wait() and last == {'error': 'Download cancelled', 'cancelled': True}, last
check_cancelled()

# Nothing but the kernel closes the pipes of a Control Center that is killed.
child = os.fork()
if not child:
    until(start(), lambda row: '(1 of 2)' in row['text'] and row['fraction'] > 0.05)
    os.kill(os.getpid(), signal.SIGKILL)
assert os.WIFSIGNALED(os.waitpid(child, 0)[1])
check_cancelled()

os.unlink('/run/slow')
proc = start()
rows = rest(proc)
assert not proc.wait(), rows[-1:]
fractions = [row['fraction'] for row in rows if 'fraction' in row]
assert fractions == sorted(fractions) and fractions[-1] > 0.9, fractions
assert rows[-1] == {'text': 'Installing…'}, rows[-1]
assert states() == ['active'] * 3, states()
PY
echo PROGRESS_PASS
systemctl is-active nvidia-dcgm.service
if "$helper" disable-feature sysext:cuda-development 2>/run/needed; then exit 1; fi
grep -F 'Turn off NVIDIA DGX before NVIDIA CUDA' /run/needed
"$helper" disable-feature sysext:nvidia-dgx
[[ $(systemctl is-active nvidia-dcgm.service) == inactive ]]
[[ $(systemctl is-enabled nvidia-dcgm.service) == disabled ]]
list | jq -e 'all(if .id=="cuda-development" or .id=="nvidia-container" then .state=="active" else .state!="active" or .id=="nebula" or .id=="netbird" end)'
"$helper" disable-feature sysext:cuda-development
"$helper" disable-feature sysext:nvidia-container
# ROCm and Developer Tools both link the libnuma that the OS supplies. Try
# each alone, then both. There is no AMD GPU here, so only load the libraries.
probe_rocm() {
  unprivileged python3 -c "import ctypes; [ctypes.CDLL(lib) for lib in ('libhsa-runtime64.so.1', 'libamdhip64.so.7', 'libhiprtc.so.7', 'libamdocl64.so')]"
  unprivileged env LD_DEBUG=files clinfo >/dev/null 2>/run/clinfo.log || :
  grep -F 'calling init: /usr/lib/x86_64-linux-gnu/libamdocl64.so' /run/clinfo.log
}
[[ ! -e /usr/bin/numactl && -e /usr/lib/x86_64-linux-gnu/libnuma.so.1 ]]
"$helper" enable-feature sysext:amd-rocm
probe_rocm
systemctl is-active lactd.service
"$helper" enable-feature sysext:developer-tools
probe_rocm
unprivileged numactl --version
"$helper" disable-feature sysext:amd-rocm
[[ $(systemctl is-active lactd.service) == inactive ]]
unprivileged numactl --version
"$helper" disable-feature sysext:developer-tools
echo COMBINATIONS_PASS
for id in "${ids[@]}"; do
  echo "ACQUIRE:$id"
  "$helper" enable-feature "sysext:$id"
done
kill "$server"
wait "$server" || :
# Virtualization changes at boot; exercise the offline preparation path.
list | jq -e 'all(if .id=="virtualization" then .state=="pending-enable" else .state=="active" end)'
[[ ! -e /usr/bin/virsh && ! -e /usr/libexec/incus/incusd ]]
systemd-sysext unmerge
for id in "${ids[@]}"; do rm -f "/run/extensions/$id.raw"; done
"$manager" prepare
systemd-sysext refresh
list | jq -e 'length==15 and all(.state=="active")'
for unit in virtqemud.socket incus.socket docker.socket sysstat-collect.timer; do
  [[ $(systemctl show --value -p LoadState "$unit") == loaded ]]
  [[ $(systemctl show --value -p ActiveState "$unit") == inactive ]]
done
systemctl start dakota-virtualization.service
systemctl is-active dakota-virtualization.service
cmp /run/sysctl.d/60-libvirtd.conf /usr/lib/dakota-virtualization/60-libvirtd.conf
/usr/libexec/incus/incusd --version
virtqemud --version
# Start only in the isolated test guest. Enabling the payload itself must
# not enroll a user, expose a network listener or start persistent guests.
systemctl start virtqemud.socket
virsh -c qemu:///system list --all
# A paused, diskless transient domain exercises the driver, firmware and
# unprivileged QEMU setup without relying on nested KVM or a guest OS.
cat >/run/catalog-vm.xml <<'XML'
<domain type='qemu'>
  <name>catalog-probe</name><memory unit='MiB'>128</memory><vcpu>1</vcpu>
  <os><type arch='x86_64' machine='q35'>hvm</type></os>
  <devices><emulator>/usr/bin/qemu-system-x86_64</emulator></devices>
</domain>
XML
virsh -c qemu:///system create --paused /run/catalog-vm.xml
virsh -c qemu:///system domstate catalog-probe | grep -x paused
virsh -c qemu:///system destroy catalog-probe
systemctl stop virtqemud.service virtqemud.socket virtqemud-ro.socket virtqemud-admin.socket
systemctl stop virtlogd.service virtlogd.socket virtlogd-admin.socket virtlockd.service virtlockd.socket virtlockd-admin.socket
timeout 90 systemctl start incus.service
incus query /1.0 | jq -e '.environment.server == "incus"'
systemctl stop incus.service incus.socket
echo VIRTUALIZATION_PASS
# Build and run a container offline. The live root is an overlay, which
# cannot hold Docker's own overlay layers.
for dir in docker containerd; do
  mkdir -p "/var/lib/$dir"
  mount -t tmpfs tmpfs "/var/lib/$dir"
done
timeout 90 systemctl start docker.service
[[ $(stat -c %G /run/docker.sock) == docker ]]
build=$(mktemp -d)
cp /usr/bin/catatonit "$build/"
printf '%s\n' 'FROM scratch' 'COPY catatonit /' 'ENTRYPOINT ["/catatonit"]' >"$build/Dockerfile"
printf '%s\n' 'services:' '  probe:' '    image: catalog-probe' '    pull_policy: never' >"$build/compose.yaml"
docker buildx build --tag catalog-probe "$build"
docker run --rm --init catalog-probe --version | grep -F catatonit
docker compose --project-directory "$build" run --rm probe --version | grep -F catatonit
# A running daemon must block removal of its own files.
if "$helper" disable-feature sysext:docker 2>/run/busy; then exit 1; fi
grep -F 'Stop the running application' /run/busy
systemctl stop docker.socket docker.service containerd.service
umount /var/lib/docker /var/lib/containerd
echo DOCKER_PASS
# The daemon starts on demand through the D-Bus files the OS keeps.
busctl call org.nspawn /org/nspawn org.freedesktop.DBus.Peer Ping
systemctl stop nspawn.service
systemd-sysext status
for unit in nvidia-dcgm nvidia-persistenced amd-ctk-cdi lactd; do
  [[ $(systemctl is-enabled "$unit.service") == enabled ]]
done
# They come back with the next boot. Stop them for the offline merges below.
systemctl stop nvidia-dcgm.service lactd.service
for unit in netbird nebula tailscaled nvidia-cdi-refresh nvidia-dcgm nvidia-persistenced amd-ctk-cdi lactd; do
  [[ $(systemctl show --value -p LoadState "$unit.service") == loaded ]]
  [[ $(systemctl show --value -p ActiveState "$unit.service") == inactive ]]
done
# Exercise the payloads as an unprivileged user, without external accounts,
# models, GPU hardware, additional network interfaces or a host hypervisor.
work=$(mktemp -d)
chown 65534 "$work"
unprivileged env HOME="$work" bash -eu -o pipefail <<'PROBE'
cd "$HOME"
gamescope --version
grep -Fx 'Name=Gaming Mode' /usr/share/wayland-sessions/gamescope-session-steam.desktop
test -x /usr/libexec/dakota-session-switch
test -x /usr/libexec/os-session-select
test -x /usr/share/gamescope-session-plus/gamescope-session-plus
test -x /usr/bin/mangohud
test -s /usr/share/vulkan/implicit_layer.d/MangoHud.x86_64.json
test -s /usr/share/vulkan/implicit_layer.d/vkBasalt.json
test -s /usr/share/flatpak/preinstall.d/net.lutris.Lutris.preinstall
test -x /usr/bin/steam
tar -tf /usr/lib/steam/bootstraplinux_ubuntu12_32.tar.xz >steam.list
grep -E '/steam$' steam.list
/usr/lib/ld-linux.so.2 --version
qemu-img create -f qcow2 test.qcow2 8M
qemu-io -f qcow2 -c 'write -P 0x5a 0 4096' -c 'read -P 0x5a 0 4096' test.qcow2
printf 'quit\n' | qemu-system-x86_64 -machine q35,accel=tcg -nodefaults -nic none -display none -S -monitor stdio
virtiofsd --version
virsh --version
incus --version
docker --version
docker compose version
docker buildx version
nspawn --version
flatpak-builder --version
debuginfod --version
debuginfod-find --version
bpftool version
bpftop --version
tiptop --version
numactl --version
nicstat -v
sar 1 1
iostat
cat >test.cu <<'EOF'
#include <cuda_runtime.h>
#include <thrust/version.h>
__global__ void add_one(int *p) { (*p)++; }
int main() { int v; return cudaRuntimeGetVersion(&v) != cudaSuccess || v != CUDART_VERSION; }
EOF
nvcc -arch=sm_86 --cudart=shared test.cu -o test
cuobjdump --list-elf test | grep sm_86
./test
nvcc -arch=compute_86 --ptx test.cu -o test.ptx
grep -E '\.entry .*add_one' test.ptx
nvidia-ctk --version
nvidia-cdi-hook --help >/dev/null
nvidia-container-runtime --version
nvidia-container-cli --version
compute-sanitizer --version
dcgmi --version
nv-hostengine --version
dcgmproftester13 --help >/dev/null
nvidia-mig-parted --version
lshw -version
nvtop --version
test -f /usr/lib/cuda/include/cudnn.h
test -f /usr/lib/cuda/include/nccl.h
python3 -c "import ctypes; ctypes.CDLL('libcudnn.so.9'); ctypes.CDLL('libnccl.so.2')"
amd-ctk version
# Without a GPU it reports failure, but not a missing library.
rocminfo >rocminfo.log 2>&1 || [[ $? != 127 ]]
clinfo --version
amdgpu_top --version
lact --help >/dev/null
hello_query_device
benchmark_app --help >/dev/null
llama-completion -m /mnt/tiny.gguf -p A -n 4 --temp 0 --no-display-prompt -t 2 2>inference.log | grep -x XXXX
tailscale version
netbird version
nebula -version
nebula-cert --version
ethtool --version
ipcalc -n 192.0.2.42/24 | grep 192.0.2.0
syncthing --version
PROBE
# Recreate the volatile selection with no server, as the boot unit would.
systemd-sysext unmerge
for id in "${ids[@]}"; do rm "/run/extensions/$id.raw"; done
"$manager" prepare
systemd-sysext refresh
list | jq -e 'length==15 and all(.state=="active")'
# Replay the boot jobs after the offline merge, not during live activation.
systemctl start dakota-gaming.service inputplumber.service
systemctl is-active dakota-gaming.service
systemctl is-active inputplumber.service
[[ $(</proc/sys/vm/max_map_count) == 2147483642 ]]
for rule in 60-steam-input 60-steam-vr 60-inputplumber-uaccess 99-inputplumber-device-setup; do
  cmp "/run/udev/rules.d/$rule.rules" "/usr/lib/dakota-gaming/$rule.rules"
done
echo GAMING_PASS
# An extension that needs others goes first.
mapfile -t ids < <(list | jq -r '(map(select(.requires)) + map(select(.requires | not)))[].id')
for id in "${ids[@]}"; do
  echo "DISABLE:$id"
  "$helper" disable-feature "sysext:$id"
done
list | jq -e 'all(if .id=="virtualization" then .state=="pending-disable" else .state=="cached" end)'
# Nothing disappears underneath open users until the next boot.
[[ -x /usr/bin/virsh && -x /usr/libexec/incus/incusd ]]
systemd-sysext unmerge
rm /run/extensions/virtualization.raw
"$manager" prepare
systemd-sysext refresh
list | jq -e 'length==15 and all(.state=="cached")'
[[ ! -e /usr/bin/virsh && ! -e /usr/libexec/incus/incusd && -x /usr/bin/qemu-ga ]]
[[ ! -e /usr/share/wayland-sessions/gamescope-session-steam.desktop && ! -e /usr/bin/mangohud ]]
[[ ! -e /usr/share/flatpak/preinstall.d/net.lutris.Lutris.preinstall ]]
# Re-enable one bundle with the server down and no other extensions. A
# running unprivileged workload must block disablement without losing intent.
"$helper" enable-feature sysext:network-management
unprivileged iperf3 --server --one-off --forceflush --bind 127.0.0.1 >/run/listener.log &
listener=$!
for _ in {1..50}; do
  grep -q 'Server listening' /run/listener.log && break
  sleep 0.1
done
grep 'Server listening' /run/listener.log
if "$helper" disable-feature sysext:network-management 2>/run/busy; then exit 1; fi
grep -F 'Stop the running application' /run/busy
list | jq -e 'all(if .id=="network-management" then .state=="active" else .state=="cached" end)'
unprivileged iperf3 --client 127.0.0.1 --bytes 128K
wait "$listener"
"$helper" disable-feature sysext:network-management
list | jq -e 'length==15 and all(.state=="cached")'
if "$manager" remove network-management 2>/run/remove-result; then
  list | jq -e 'all(if .id=="network-management" then .state=="absent" else .state=="cached" end)'
else
  grep -Fx 'Extension is still mounted. Retry after restart.' /run/remove-result
  list | jq -e 'length==15 and all(.state=="cached")'
fi
systemctl is-active display-manager.service
echo CATALOG_PASS
