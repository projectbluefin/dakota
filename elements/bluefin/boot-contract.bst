kind: manual

sources:
- kind: local
  path: files/boot-contract

build-depends:
- core/sandbox-tools.bst

variables:
  strip-binaries: ""

config:
  install-commands:
  - install -Dm755 dakota-boot-contract "%{install-root}%{prefix}/libexec/dakota-boot-contract"
  - install -Dm644 dakota-boot-contract.service "%{install-root}%{prefix}/lib/systemd/system/dakota-boot-contract.service"
  - mkdir -p "%{install-root}%{prefix}/lib/systemd/system/multi-user.target.wants"
  - ln -sf ../dakota-boot-contract.service "%{install-root}%{prefix}/lib/systemd/system/multi-user.target.wants/dakota-boot-contract.service"
  - "%{install-extra}"
