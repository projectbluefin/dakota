# OpenGamingCollective gamescope-session-plus common session scaffolding.
#
# This is the OGC/ChimeraOS layer Bazzite uses for console/handheld-style
# sessions. It provides the common launcher, systemd user target/service,
# gamescope scripts, GPU selector helper, and session configuration search path.
kind: manual

sources:
- kind: git_repo
  url: github:OpenGamingCollective/gamescope-session.git
  track: main
  ref: 08e65a62ed3d7acc6ae17db637091d402a55ae2a
- kind: local
  path: files/gamescope-session/10-stop-graphical-session.conf

build-depends:
- freedesktop-sdk.bst:bootstrap/bash.bst
- freedesktop-sdk.bst:bootstrap/coreutils.bst

depends:
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst
- freedesktop-sdk.bst:components/systemd.bst
- freedesktop-sdk.bst:components/dbus-tools.bst
- freedesktop-sdk.bst:components/pciutils.bst
- freedesktop-sdk.bst:components/util-linux.bst
- gaming/mangohud.bst

variables:
  strip-binaries: ''

config:
  install-commands:
  - mkdir -p "%{install-root}/usr"
  - cp -a usr/. "%{install-root}/usr/"
  - install -Dm644 10-stop-graphical-session.conf "%{install-root}%{prefix}/lib/systemd/user/gamescope-session-plus@.service.d/10-stop-graphical-session.conf"
