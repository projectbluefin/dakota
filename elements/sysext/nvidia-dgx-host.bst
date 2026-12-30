# OS-owned integration for nvidia-dgx: service units only start after the
# extension merges, and nothing here goes into the extension image. All small
# upstream unit, policy and tmpfiles definitions are vendored in
# files/nvidia-dgx/ so binary bumps to DCGM, NCT or TuneD do not
# invalidate the base OS image cache key. Docker stays in sysext/docker-host.bst.
kind: manual
sources:
- kind: local
  path: files/nvidia-dgx
build-depends:
- core/sandbox-tools.bst
runtime-depends:
- freedesktop-sdk.bst:bootstrap/coreutils.bst
- freedesktop-sdk.bst:components/elfutils.bst
- freedesktop-sdk.bst:components/libtirpc.bst
- freedesktop-sdk.bst:components/libcap.bst
- freedesktop-sdk.bst:components/libseccomp.bst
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
    install -Dm644 nvidia-cdi-refresh.service "$units/nvidia-cdi-refresh.service"
    install -Dm644 nvidia-cdi-refresh.path "$units/nvidia-cdi-refresh.path"
    install -Dm644 nvidia-dcgm.service "$units/nvidia-dcgm.service"
    install -Dm644 nvidia-persistenced.service "$units/nvidia-persistenced.service"
    install -Dm644 tuned.service "$units/tuned.service"
    install -Dm644 tuned-ppd.service "$units/tuned-ppd.service"
    install -Dm644 com.redhat.tuned.conf "$root/usr/share/dbus-1/system.d/com.redhat.tuned.conf"
    install -Dm644 com.redhat.tuned.policy "$root/usr/share/polkit-1/actions/com.redhat.tuned.policy"
    install -Dm644 tuned.tmpfiles.conf "$lib/tmpfiles.d/tuned.conf"
    for unit in nvidia-cdi-refresh.service nvidia-cdi-refresh.path \
        nvidia-dcgm.service nvidia-persistenced.service tuned.service tuned-ppd.service; do
      install -Dm644 10-nvidia-dgx.conf "$units/$unit.d/10-nvidia-dgx.conf"
    done
    for unit in nvidia-cdi-refresh.service nvidia-dcgm.service; do
      install -Dm644 20-nvidia-order.conf "$units/$unit.d/20-nvidia-order.conf"
    done
    install -Dm644 20-nvidia-cdi-chardev.conf "$units/nvidia-cdi-refresh.service.d/20-nvidia-cdi-chardev.conf"
    install -Dm644 10-disable-ppd.conf "$units/power-profiles-daemon.service.d/10-nvidia-dgx.conf"
    install -Dm644 20-tuned-conflicts.conf "$units/tuned.service.d/20-tuned-conflicts.conf"
    install -Dm644 80-nvidia-dgx.preset "$lib/systemd/system-preset/80-nvidia-dgx.preset"
    install -Dm644 nvidia-dcgm.sysusers.conf "$lib/sysusers.d/nvidia-dcgm.conf"
    install -Dm644 nvidia-persistenced.sysusers.conf "$lib/sysusers.d/nvidia-persistenced.conf"
    install -Dm644 nvidia-dgx.tmpfiles.conf "$lib/tmpfiles.d/nvidia-dgx.conf"
    install -Dm644 71-nvidia-ctk.rules "$lib/udev/rules.d/71-nvidia-ctk.rules"
    install -Dm644 60-cuda.conf "$lib/environment.d/60-cuda.conf"
    install -Dm644 99-nv-limits.conf "$root/etc/security/limits.d/99-nv-limits.conf"
    install -Dm644 nvidia-container-runtime-config.toml \
      "$root/etc/nvidia-container-runtime/config.toml"
    install -Dm644 active_profile "$root/etc/tuned/active_profile"
    install -Dm644 ppd.conf "$root/etc/tuned/ppd.conf"
    install -Dm644 ppd_base_profile "$root/etc/tuned/ppd_base_profile"
    install -Dm644 tuned-main.conf "$root/etc/tuned/tuned-main.conf"
    install -Dm644 cufile.json "$root/etc/cufile.json"
    install -Dm644 cuda.sh "$root/etc/profile.d/cuda.sh"
