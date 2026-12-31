# OS-owned integration for nvidia-cuda: CUDA environment, profile script,
# cuFile config, and memlock limits live on the host so CUDA bumps do not
# invalidate the base OS image cache key.
kind: manual
sources:
- kind: local
  path: files/nvidia-cuda
build-depends:
- core/sandbox-tools.bst
variables:
  strip-binaries: ''
config:
  install-commands:
  - |
    set -euo pipefail
    root='%{install-root}'
    lib="$root%{indep-libdir}"
    install -Dm644 60-cuda.conf "$lib/environment.d/60-cuda.conf"
    install -Dm644 99-nv-limits.conf "$root/etc/security/limits.d/99-nv-limits.conf"
    install -Dm644 cufile.json "$root/etc/cufile.json"
    install -Dm644 cuda.sh "$root/etc/profile.d/cuda.sh"
