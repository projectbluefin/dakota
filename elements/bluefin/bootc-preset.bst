kind: manual
description: |
  Disable bootc junction units that cannot run or are irrelevant on Dakota.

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
  - install -Dm644 80-bootc.preset "%{install-root}%{indep-libdir}/systemd/system-preset/80-bootc.preset"
