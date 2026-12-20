# An opt-in test composition must also supply the immutable catalog, component
# definitions, and public trust material. Not a dependency of the base OS.
kind: manual
sources:
- kind: local
  path: files/sysext-catalog/catalog.py
- kind: local
  path: files/sysext-catalog/dakota-catalog-prepare.service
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
    # Reuse the scheduled and manual update jobs, never the boot path.
    # An optional failure must not change the outcome of an OS update.
    for service in uupd uupd-manual; do
        mkdir -p "$units/$service.service.d"
        printf '%s\n' '[Service]' 'ExecStartPost=-/usr/libexec/dakota-catalog reconcile' \
            > "$units/$service.service.d/50-dakota-catalog.conf"
    done
