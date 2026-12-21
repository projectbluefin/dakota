kind: manual
description: |
  Disable the default 90-second systemd device timeout for the root filesystem
  so encrypted (LUKS) installs do not drop into emergency mode if the user takes
  more than 90 seconds to enter their passphrase or recovery key at boot.

  bootc applies the kernel arguments from /usr/lib/bootc/kargs.d/ on install,
  switch, and upgrade, so existing encrypted installations created prior to
  #2082 automatically receive this setting on their next update. It is a no-op
  on unencrypted installations.

build-depends:
- core/sandbox-tools.bst

depends:
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst

variables:
  strip-binaries: ''

config:
  install-commands:
  - |
    install -d "%{install-root}/usr/lib/bootc/kargs.d"
    cat > "%{install-root}/usr/lib/bootc/kargs.d/20-root-timeout.toml" <<'TOML'
    kargs = ["rootflags=x-systemd.device-timeout=infinity"]
    TOML
