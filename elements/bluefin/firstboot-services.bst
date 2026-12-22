kind: manual

sources:
- kind: local
  path: files/firstboot
- kind: local
  path: files/service-overrides

build-depends:
- core/sandbox-tools.bst
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst

variables:
  strip-binaries: ""

config:
  install-commands:
  - install -Dm644 ublue-boot-timeout.service "%{install-root}/usr/lib/systemd/system/ublue-boot-timeout.service"
  - install -d "%{install-root}/usr/lib/systemd/system/multi-user.target.wants"
  - ln -sf ../ublue-boot-timeout.service "%{install-root}/usr/lib/systemd/system/multi-user.target.wants/ublue-boot-timeout.service"
  - install -Dm644 "flatpak-preinstall.service.d/condition-check.conf" "%{install-root}/usr/lib/systemd/system/flatpak-preinstall.service.d/condition-check.conf"
  - install -Dm644 "gvfs-daemon.service.d/10-ssh-agent.conf" "%{install-root}/usr/lib/systemd/user/gvfs-daemon.service.d/10-ssh-agent.conf"
  # Pin ConfigurationDirectoryMode to the 0755 mode of /etc/bluetooth shipped by
  # freedesktop-sdk's bluez-base.bst so bluetoothd does not warn on boot.
  - install -Dm644 "bluetooth.service.d/10-configuration-directory-mode.conf" "%{install-root}/usr/lib/systemd/system/bluetooth.service.d/10-configuration-directory-mode.conf"
  - "%{install-extra}"
