# OS-owned integration for cuda-development: the profile script, which does
# nothing until the extension is merged, and the cuFile config live on the
# host so CUDA bumps do not invalidate the base OS image cache key.
kind: manual
sources:
- kind: local
  path: files/cuda-development
build-depends:
- core/sandbox-tools.bst
variables:
  strip-binaries: ''
config:
  install-commands:
  - |
    set -euo pipefail
    root='%{install-root}'
    install -Dm644 cufile.json "$root/etc/cufile.json"
    install -Dm644 cuda.sh "$root/etc/profile.d/cuda.sh"
