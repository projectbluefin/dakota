# VM host tools and daemons. Keep guest agents, policy, units and /etc in
# the OS. Never merge a setuid bridge helper or replace a running daemon.
kind: manual
(@): include/sysext-release.yml
(?):
- arch != 'x86_64':
    (!): The local QEMU catalog is for x86_64
build-depends:
  (>):
  - gnome-build-meta.bst:freedesktop-sdk-extra.bst:components/qemu.bst
  - bluefin/virtiofsd.bst
  - bluefin/libvirt.bst
  - bluefin/incus.bst
variables:
  extension: virtualization
  # Fourth component is the bundle revision, not part of QEMU's version.
  extension-version: '$(cat qemu.version).1'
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
      cd /usr
      cp -a --parents bin/virsh bin/libvirtd bin/virt-admin bin/virt-host-validate \
        bin/virt-login-shell bin/virt-pki-query-dn bin/virt-pki-validate bin/virt-qemu-* \
        bin/virt-ssh-helper bin/virt-xml-validate bin/virt*d bin/incus bin/incus-migrate \
        libexec/virt-aa-helper libexec/virt-login-shell-helper libexec/libvirt* \
        libexec/incus/incusd libexec/incus/incus-user share/libvirt lib/x86_64-linux-gnu/libvirt "$usr/"
      # Copy each SONAME as a regular file. No links to the build root.
      for lib in libvirt libvirt-admin libvirt-qemu libvirt-lxc; do
        install -Dm755 "lib/x86_64-linux-gnu/$lib.so.0" "$usr/lib/x86_64-linux-gnu/$lib.so.0"
      done
      mkdir -p "$usr/share/licenses/%{extension}"
      cp -a share/licenses/bluefin/libvirt share/licenses/bluefin/incus "$usr/share/licenses/%{extension}/"
      cp -a /usr/share/licenses/freedesktop-sdk-extra/qemu /usr/share/licenses/virtiofsd "$usr/share/licenses/%{extension}/"
      cp -a /usr/share/qemu "$usr/share/"
      rm -f "$usr/share/qemu/vhost-user/50-qemu-gpu.json"
      chmod -R u=rwX,go=rX "$usr/share"
