kind: manual
description: |
  One-shot, idempotent boot-time migration enabling Avahi mDNS (.local)
  resolution in /etc/nsswitch.conf on existing installs that copied systemd's
  stock factory template at first boot (projectbluefin/dakota#2292).

  Leaves customized hosts: lines untouched. Ships the migration script, its
  oneshot unit, and a preset to enable it.

sources:
- kind: local
  path: files/migrate-nsswitch-mdns

build-depends:
- core/sandbox-tools.bst
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst

variables:
  strip-binaries: ""

config:
  install-commands:
  - |
    install -Dm755 bluefin-migrate-nsswitch-mdns \
            "%{install-root}/usr/libexec/bluefin-migrate-nsswitch-mdns"
  - |
    install -Dm644 bluefin-migrate-nsswitch-mdns.service \
            "%{install-root}%{indep-libdir}/systemd/system/bluefin-migrate-nsswitch-mdns.service"
  - |
    install -Dm644 /dev/null "%{install-root}%{indep-libdir}/systemd/system-preset/80-bluefin-migrate-nsswitch-mdns.preset"
    cat > "%{install-root}%{indep-libdir}/systemd/system-preset/80-bluefin-migrate-nsswitch-mdns.preset" <<'PRESET'
    enable bluefin-migrate-nsswitch-mdns.service
    PRESET
