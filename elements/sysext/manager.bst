# An opt-in test composition must also supply the immutable catalog, component
# definitions, and public trust material. Not a dependency of the base OS.
kind: manual
sources:
- kind: local
  path: files/sysext-catalog/catalog.py
- kind: local
  path: files/sysext-catalog/dakota-catalog-prepare.service
- kind: local
  path: files/sysext-catalog/dakota-catalog-services.service
- kind: local
  path: files/sysext-catalog/dakota-catalog-retry.service
- kind: local
  path: files/sysext-catalog/dakota-catalog-retry.timer
- kind: local
  path: files/sysext-catalog/dakota-graphics-check.service
build-depends:
- core/sandbox-tools.bst
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst
variables:
  strip-binaries: ''
config:
  install-commands:
  - |
    install -Dm755 catalog.py "%{install-root}/usr/libexec/dakota-catalog"
    units="%{install-root}/usr/lib/systemd/system"
    install -Dm644 dakota-catalog-prepare.service "$units/dakota-catalog-prepare.service"
    mkdir -p "$units/systemd-sysext.service.wants"
    ln -s ../dakota-catalog-prepare.service "$units/systemd-sysext.service.wants/"
    # PID 1 plans the boot before extensions merge. Start their enabled units after.
    install -Dm644 dakota-catalog-services.service "$units/dakota-catalog-services.service"
    mkdir -p "$units/multi-user.target.wants"
    ln -s ../dakota-catalog-services.service "$units/multi-user.target.wants/"
    # Does nothing unless an extension is missing or an OS update waits for one.
    install -Dm644 -t "$units" dakota-catalog-retry.service dakota-catalog-retry.timer
    mkdir -p "$units/timers.target.wants"
    ln -s ../dakota-catalog-retry.timer "$units/timers.target.wants/"
    # A selected driver that lost its card to another one fails this unit.
    install -Dm644 dakota-graphics-check.service "$units/dakota-graphics-check.service"
    ln -s ../dakota-graphics-check.service "$units/multi-user.target.wants/"
    # Reuse the scheduled and manual update jobs, never the boot path.
    # An optional failure must not change the outcome of an OS update.
    for service in uupd uupd-manual; do
        mkdir -p "$units/$service.service.d"
        printf '%s\n' '[Service]' 'ExecStartPost=-/usr/libexec/dakota-catalog reconcile' \
            > "$units/$service.service.d/50-dakota-catalog.conf"
    done
