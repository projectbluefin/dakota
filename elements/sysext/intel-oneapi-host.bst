# OS-owned integration for intel-oneapi: udev rules and memlock limits live on
# the host OS image rather than inside the /usr sysext DDI so payload bumps do
# not invalidate the base OS image cache key.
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
    install -Dm644 70-intel-npu.rules "$root%{indep-libdir}/udev/rules.d/70-intel-npu.rules"
    install -Dm644 99-intel-oneapi-limits.conf "$root/etc/security/limits.d/99-intel-oneapi-limits.conf"
