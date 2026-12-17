kind: manual
description: |
  Kernel arguments for a graphical, quiet boot: `rhgb` asks Plymouth for its
  splash (the Bluefin watermark and the graphical disk passphrase prompt), and
  `quiet` keeps kernel messages off the screen, and `loglevel=3`
  suppresses non-fatal `KERN_ERR` messages (such as `mei_me` initialization
  warnings) before Plymouth starts.

  Without them every boot prints the console log and Plymouth asks for a LUKS
  passphrase in text mode. Pressing Escape during boot still shows the log.

  bootc applies the kernel arguments from /usr/lib/bootc/kargs.d/ on install,
  switch, and upgrade, so existing systems gain them with an update. The live
  ISO reads the same directory for its own boot entry and for the system it
  installs.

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
    cat > "%{install-root}/usr/lib/bootc/kargs.d/10-boot-splash.toml" <<'EOF'
    kargs = ["rhgb", "quiet", "loglevel=3"]
    EOF
