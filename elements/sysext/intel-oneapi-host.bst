# OS-owned integration for intel-oneapi: memlock limits live on the host OS
# image because an extension carries no /etc. systemd already gives every user
# access to NPU nodes.
kind: manual
sources:
- kind: local
  path: files/intel-oneapi
build-depends:
- core/sandbox-tools.bst
variables:
  strip-binaries: ''
config:
  install-commands:
  - |
    set -euo pipefail
    root='%{install-root}'
    install -Dm644 99-intel-oneapi-limits.conf "$root/etc/security/limits.d/99-intel-oneapi-limits.conf"
