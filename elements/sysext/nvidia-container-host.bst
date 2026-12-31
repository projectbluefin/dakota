# OS-owned integration for nvidia-container: CDI refresh units, udev rule,
# preset, and container runtime config live on the host so toolkit bumps do
# not invalidate the base OS image cache key.
kind: manual
sources:
- kind: local
  path: files/nvidia-container
build-depends:
- core/sandbox-tools.bst
runtime-depends:
- freedesktop-sdk.bst:bootstrap/coreutils.bst
- freedesktop-sdk.bst:components/elfutils.bst
- freedesktop-sdk.bst:components/libtirpc.bst
- freedesktop-sdk.bst:components/libcap.bst
- freedesktop-sdk.bst:components/libseccomp.bst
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
    install -Dm644 nvidia-cdi-refresh.service "$units/nvidia-cdi-refresh.service"
    install -Dm644 nvidia-cdi-refresh.path "$units/nvidia-cdi-refresh.path"
    for unit in nvidia-cdi-refresh.service nvidia-cdi-refresh.path; do
      install -Dm644 10-nvidia-container.conf "$units/$unit.d/10-nvidia-container.conf"
    done
    install -Dm644 20-nvidia-order.conf "$units/nvidia-cdi-refresh.service.d/20-nvidia-order.conf"
    install -Dm644 20-nvidia-cdi-chardev.conf "$units/nvidia-cdi-refresh.service.d/20-nvidia-cdi-chardev.conf"
    install -Dm644 80-nvidia-container.preset "$lib/systemd/system-preset/80-nvidia-container.preset"
    mkdir -p "$units/multi-user.target.wants"
    ln -s ../nvidia-cdi-refresh.service ../nvidia-cdi-refresh.path "$units/multi-user.target.wants/"
    install -Dm644 71-nvidia-ctk.rules "$lib/udev/rules.d/71-nvidia-ctk.rules"
    install -Dm644 nvidia-container-runtime-config.toml \
      "$root/etc/nvidia-container-runtime/config.toml"
