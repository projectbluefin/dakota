# OS-owned integration for nvidia-dgx: DCGM, persistenced, and TuneD units,
# presets, sysusers, tmpfiles, D-Bus/polkit, and /etc/tuned configs live on
# the host so payload bumps do not invalidate the base OS image cache key.
# Container Toolkit host files live in sysext/nvidia-container-host.bst;
# CUDA host files live in sysext/nvidia-cuda-host.bst; Docker stays in
# sysext/docker-host.bst.
kind: manual
sources:
- kind: local
  path: files/nvidia-dgx
build-depends:
- core/sandbox-tools.bst
runtime-depends:
- freedesktop-sdk.bst:bootstrap/coreutils.bst
- freedesktop-sdk.bst:components/python3-dbus.bst
- freedesktop-sdk.bst:components/pygobject.bst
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
    install -Dm644 tuned.service "$units/tuned.service"
    install -Dm644 tuned-ppd.service "$units/tuned-ppd.service"
    install -Dm644 com.redhat.tuned.conf "$root/usr/share/dbus-1/system.d/com.redhat.tuned.conf"
    install -Dm644 com.redhat.tuned.policy "$root/usr/share/polkit-1/actions/com.redhat.tuned.policy"
    install -Dm644 tuned.tmpfiles.conf "$lib/tmpfiles.d/tuned.conf"
    for unit in nvidia-dcgm.service nvidia-persistenced.service tuned.service tuned-ppd.service; do
      install -Dm644 10-nvidia-dgx.conf "$units/$unit.d/10-nvidia-dgx.conf"
    done
    install -Dm644 20-nvidia-order.conf "$units/nvidia-dcgm.service.d/20-nvidia-order.conf"
    install -Dm644 10-disable-ppd.conf "$units/power-profiles-daemon.service.d/10-nvidia-dgx.conf"
    install -Dm644 20-tuned-conflicts.conf "$units/tuned.service.d/20-tuned-conflicts.conf"
    install -Dm644 80-nvidia-dgx.preset "$lib/systemd/system-preset/80-nvidia-dgx.preset"
    install -Dm644 nvidia-dcgm.sysusers.conf "$lib/sysusers.d/nvidia-dcgm.conf"
    install -Dm644 nvidia-persistenced.sysusers.conf "$lib/sysusers.d/nvidia-persistenced.conf"
    install -Dm644 nvidia-dgx.tmpfiles.conf "$lib/tmpfiles.d/nvidia-dgx.conf"
    install -Dm644 active_profile "$root/etc/tuned/active_profile"
    install -Dm644 ppd.conf "$root/etc/tuned/ppd.conf"
    install -Dm644 ppd_base_profile "$root/etc/tuned/ppd_base_profile"
    install -Dm644 tuned-main.conf "$root/etc/tuned/tuned-main.conf"
