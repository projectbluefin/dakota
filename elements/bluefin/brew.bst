kind: manual

build-depends:
- core/sandbox-tools.bst

sources:
- kind: git_repo
  url: github:ublue-os/brew.git
  track: main
  ref: 15d3e6968ee007cfda0ea4704f5f97198a0ff804

depends:
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst

variables:
  strip-binaries: ""

config:
  install-commands:
  - cp -r system_files/usr/ "%{install-root}%{prefix}/"
  - cp -r system_files/etc/ "%{install-root}%{sysconfdir}/"
  - |
    # uupd owns scheduled Homebrew updates on Dakota; drop the redundant
    # ublue-os/brew timers so they cannot race uupd or Control Center.
    rm -f \
      "%{install-root}%{prefix}/lib/systemd/system/brew-update.service" \
      "%{install-root}%{prefix}/lib/systemd/system/brew-update.timer" \
      "%{install-root}%{prefix}/lib/systemd/system/brew-upgrade.service" \
      "%{install-root}%{prefix}/lib/systemd/system/brew-upgrade.timer"
    printf 'enable brew-setup.service\n' > \
      "%{install-root}%{prefix}/lib/systemd/system-preset/01-homebrew.preset"
  - "%{install-extra}"
