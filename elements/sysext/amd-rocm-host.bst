# OS-owned integration for amd-rocm: service units only start after the
# extension merges, and nothing here goes into the extension image. All small
# upstream unit, policy and udev definitions are vendored in files/amd-rocm/ so
# payload bumps do not invalidate the base OS image cache key.
kind: manual
sources:
- kind: local
  path: files/amd-rocm
build-depends:
- core/sandbox-tools.bst
runtime-depends:
- freedesktop-sdk.bst:components/python3.bst
variables:
  strip-binaries: ''
config:
  install-commands:
  - |
    set -euo pipefail
    root='%{install-root}'
    lib="$root%{indep-libdir}"
    units="$lib/systemd/system"
    install -Dm644 amd-ctk-cdi.service "$units/amd-ctk-cdi.service"
    install -Dm644 lactd.service "$units/lactd.service"
    for unit in amd-ctk-cdi.service lactd.service; do
      install -Dm644 10-amd-rocm.conf "$units/$unit.d/10-amd-rocm.conf"
    done
    install -Dm644 80-amd-rocm.preset "$lib/systemd/system-preset/80-amd-rocm.preset"
    install -Dm644 io.github.ilya_zlobintsev.LACT.policy \
      "$root/usr/share/polkit-1/actions/io.github.ilya_zlobintsev.LACT.policy"
    install -Dm644 71-amd-rocm-kfd.rules "$lib/udev/rules.d/71-amd-rocm-kfd.rules"
    install -Dm644 60-amd-rocm.conf "$lib/environment.d/60-amd-rocm.conf"
    install -Dm644 99-amd-rocm-limits.conf "$root/etc/security/limits.d/99-amd-rocm-limits.conf"
    install -Dm644 amdocl64.icd "$root/etc/OpenCL/vendors/amdocl64.icd"
    install -Dm644 amd-rocm.sh "$root/etc/profile.d/amd-rocm.sh"
