# CDI support for Podman. Activation never loads a driver or starts a watcher.
kind: manual
(@): include/sysext-release.yml
build-depends:
  (>):
  - bluefin-nvidia/nvidia-container-toolkit.bst
  - freedesktop-sdk.bst:components/sed.bst
variables:
  extension: nvidia-container
  extension-version: '1.20.3'
  extension-reload-manager: '1'
config:
  install-commands:
    (>):
    - install -Dm755 -t '%{install-root}%{bindir}' /usr/bin/nvidia-ctk /usr/bin/nvidia-cdi-hook
    - |
      sed '/^\[Install\]/,$d' /usr/lib/systemd/system/nvidia-cdi-refresh.service >nvidia-cdi-refresh.service
      install -Dm644 -t '%{install-root}/usr/lib/systemd/system' nvidia-cdi-refresh.service
