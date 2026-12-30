# Weekly TRIM for filesystems that support it. fstrim(8) comes from
# freedesktop-sdk's util-linux, but that builds with -Dsystemd=disabled so it
# ships no fstrim units. The static timers.target.wants symlink enables the
# timer on fresh installs and on upgrades of existing installs.
kind: manual

sources:
- kind: local
  path: files/fstrim

build-depends:
- core/sandbox-tools.bst
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst

variables:
  strip-binaries: ""

config:
  install-commands:
  - |
    install -Dm644 -t "%{install-root}%{indep-libdir}/systemd/system" fstrim.service fstrim.timer
    install -d "%{install-root}%{indep-libdir}/systemd/system/timers.target.wants"
    ln -sf ../fstrim.timer "%{install-root}%{indep-libdir}/systemd/system/timers.target.wants/fstrim.timer"
  - "%{install-extra}"
