# Reuse Dakota's client, but never its automatic enablement preset.
kind: manual
(@): include/sysext-release.yml
build-depends:
  (>):
  - bluefin/tailscale.bst
  - freedesktop-sdk.bst:components/sed.bst
variables:
  extension: tailscale
  extension-version: '$(cat tailscale.version)'
  extension-reload-manager: '1'
config:
  build-commands:
  - tailscale version >version && head -n1 version >tailscale.version
  install-commands:
    (>):
    - install -Dm755 -t '%{install-root}%{bindir}' /usr/bin/tailscale /usr/bin/tailscaled
    - |
      sed '/^\[Install\]/,$d' /usr/lib/systemd/system/tailscaled.service >tailscaled.service
      install -Dm644 -t '%{install-root}/usr/lib/systemd/system' tailscaled.service
