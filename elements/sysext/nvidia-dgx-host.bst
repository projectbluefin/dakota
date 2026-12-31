# OS-owned integration for nvidia-dgx: DCGM and persistenced units,
# presets, sysusers, and tmpfiles live on the host so payload bumps do not
# invalidate the base OS image cache key. The extension's switch enables the
# units (HOST_SERVICES in files/sysext-catalog/catalog.py).
# Container Toolkit host files live in sysext/nvidia-container-host.bst;
# CUDA host files live in sysext/cuda-development-host.bst; Docker stays in
# sysext/docker-host.bst.
kind: manual
sources:
- kind: local
  path: files/nvidia-dgx
build-depends:
- core/sandbox-tools.bst
runtime-depends:
- freedesktop-sdk.bst:bootstrap/coreutils.bst
- freedesktop-sdk.bst:components/systemd.bst
variables:
  strip-binaries: ''
config:
  install-commands:
  - |
    set -euo pipefail
    root='%{install-root}'
    lib="$root%{indep-libdir}"
    units="$lib/systemd/system"
    install -Dm644 nvidia-dcgm.service "$units/nvidia-dcgm.service"
    install -Dm644 nvidia-persistenced.service "$units/nvidia-persistenced.service"
    for unit in nvidia-dcgm.service nvidia-persistenced.service; do
      install -Dm644 10-nvidia-dgx.conf "$units/$unit.d/10-nvidia-dgx.conf"
    done
    install -Dm644 20-nvidia-order.conf "$units/nvidia-dcgm.service.d/20-nvidia-order.conf"
    install -Dm644 80-nvidia-dgx.preset "$lib/systemd/system-preset/80-nvidia-dgx.preset"
    install -Dm644 nvidia-dcgm.sysusers.conf "$lib/sysusers.d/nvidia-dcgm.conf"
    install -Dm644 nvidia-persistenced.sysusers.conf "$lib/sysusers.d/nvidia-persistenced.conf"
    install -Dm644 nvidia-dgx.tmpfiles.conf "$lib/tmpfiles.d/nvidia-dgx.conf"
