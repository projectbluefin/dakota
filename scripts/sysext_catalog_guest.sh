#!/bin/bash
# Test credential for scripts/sysext_catalog_test.py. Never run on the host.
set -euo pipefail
[[ $EUID == 0 && $(systemd-detect-virt) == kvm && $0 == /run/credentials/catalog-test.service/checks ]]
grep -qw dakota.live /proc/cmdline
media=/dev/disk/by-id/virtio-catalog-test
[[ $(blockdev --getro "$media") == 1 && -z $(ip route show default) ]]
trap 'echo "CATALOG_FAILED:$LINENO"; journalctl -b -u systemd-sysext.service --no-pager -n 15' ERR
manager=/usr/libexec/dakota-catalog
helper=/usr/bin/chairlift-updex-helper
unprivileged() { setpriv --reuid=65534 --regid=65534 --clear-groups -- "$@"; }
list() { unprivileged "$manager" list; }
list | tee /run/initial.json
jq -e 'length==10 and all(.state=="absent")' /run/initial.json
mapfile -t ids < <(jq -r '.[].id' /run/initial.json)
systemctl is-active display-manager.service
uname -r
mount -t erofs -o ro "$media" /mnt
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
import ssl, sys
s = ThreadingHTTPServer(('127.0.0.1', 5188), partial(SimpleHTTPRequestHandler, directory='/mnt/web'))
ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
ctx.load_cert_chain(sys.argv[1], '/run/https.key')
s.socket = ctx.wrap_socket(s.socket, server_side=True)
s.serve_forever()
PY
server=$!
curl -fsS --retry 4 --retry-connrefused https://127.0.0.1:5188/SHA256SUMS >/dev/null
if [[ ${CATALOG_DESKTOP:-0} == 1 ]]; then
  echo CATALOG_READY
  wait "$server"
  exit
fi
if unprivileged "$helper" enable-feature sysext:gaming 2>/run/denied; then exit 1; fi
grep -F 'administrator authorization required' /run/denied
if "$helper" enable-feature sysext:unknown 2>/run/unknown; then exit 1; fi
grep -F 'Unknown request' /run/unknown
for id in "${ids[@]}"; do
  echo "ACQUIRE:$id"
  "$helper" enable-feature "sysext:$id"
done
kill "$server"
wait "$server" || :
list | jq -e 'length==10 and all(.state=="active")'
systemd-sysext status
for unit in netbird nebula tailscaled nvidia-cdi-refresh; do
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
test -x /usr/bin/steam
tar -tf /usr/lib/steam/bootstraplinux_ubuntu12_32.tar.xz >steam.list
grep -E '/steam$' steam.list
/usr/lib/ld-linux.so.2 --version
qemu-img create -f qcow2 test.qcow2 8M
qemu-io -f qcow2 -c 'write -P 0x5a 0 4096' -c 'read -P 0x5a 0 4096' test.qcow2
printf 'quit\n' | qemu-system-x86_64 -machine q35,accel=tcg -nodefaults -nic none -display none -S -monitor stdio
virtiofsd --version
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
list | jq -e 'length==10 and all(.state=="active")'
for id in "${ids[@]}"; do
  echo "DISABLE:$id"
  "$helper" disable-feature "sysext:$id"
done
list | jq -e 'length==10 and all(.state=="cached")'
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
list | jq -e 'length==10 and all(.state=="cached")'
systemctl is-active display-manager.service
echo CATALOG_PASS
