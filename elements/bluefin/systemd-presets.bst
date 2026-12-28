kind: manual
description: |
  Disable junction units that Dakota does not want enabled. Dakota's presets
  have no catch-all `disable *`, so `systemctl preset-all` would otherwise
  enable them. Add a files/systemd-presets/*.preset file per upstream package.

build-depends:
- core/sandbox-tools.bst
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst

sources:
- kind: local
  path: files/systemd-presets

variables:
  strip-binaries: ""

config:
  install-commands:
  - install -Dm644 -t "%{install-root}%{indep-libdir}/systemd/system-preset" *.preset
