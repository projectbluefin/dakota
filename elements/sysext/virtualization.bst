# Unprivileged QEMU/KVM, disk management and virtio-fs. Exclude the guest
# agent, setuid bridge helper, system libvirt policy and host daemons.
kind: manual
(@): include/sysext-release.yml
(?):
- arch != 'x86_64':
    (!): The local QEMU catalog is for x86_64
build-depends:
  (>):
  - gnome-build-meta.bst:freedesktop-sdk-extra.bst:components/qemu.bst
  - bluefin/virtiofsd.bst
variables:
  extension: virtualization
  extension-version: '$(cat qemu.version)'
config:
  build-commands:
  - |
    version=$(qemu-system-x86_64 --version)
    set -- $version
    test "$3" = version
    printf '%s\n' "$4" >qemu.version
  install-commands:
    (>):
    - |
      usr='%{install-root}/usr'
      install -Dm755 -t "$usr/bin" /usr/bin/qemu-system-x86_64 /usr/bin/qemu-img /usr/bin/qemu-io
      install -Dm755 /usr/libexec/virtiofsd "$usr/libexec/virtiofsd"
      ln -s ../libexec/virtiofsd "$usr/bin/virtiofsd"
      mkdir -p "$usr/share/licenses/%{extension}"
      cp -a /usr/share/licenses/freedesktop-sdk-extra/qemu /usr/share/licenses/virtiofsd "$usr/share/licenses/%{extension}/"
      cp -a /usr/share/qemu "$usr/share/"
      rm -f "$usr/share/qemu/vhost-user/50-qemu-gpu.json"
      chmod -R u=rwX,go=rX "$usr/share"
