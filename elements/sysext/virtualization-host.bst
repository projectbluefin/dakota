# Host policy must not disappear under a running authorization daemon. Take
# the exact native integration from the pinned builds, not from a download.
kind: manual
sources:
- kind: local
  path: files/sysext-catalog/dakota-virtualization.service
build-depends:
- core/sandbox-tools.bst
- bluefin/libvirt.bst
- bluefin/incus.bst
runtime-depends:
- bluefin/incus-deps/cowsql.bst
- bluefin/incus-deps/lxc.bst
- bluefin/incus-deps/lxcfs.bst
- gnome-build-meta.bst:freedesktop-sdk-extra.bst:components/swtpm.bst
- gnome-build-meta.bst:freedesktop-sdk-extra.bst:components/dnsmasq.bst
- gnome-build-meta.bst:core-deps/ebtables.bst
- gnome-build-meta.bst:core-deps/slirp-helper.bst
- core/dnsmasq.bst
- freedesktop-sdk.bst:components/ovmf-maybe.bst
- gnome-build-meta.bst:freedesktop-sdk-extra.bst:components/libpcap.bst
- gnome-build-meta.bst:freedesktop-sdk-extra.bst:components/libssh2.bst
- freedesktop-sdk.bst:components/libtirpc.bst
- freedesktop-sdk.bst:components/libnl.bst
- freedesktop-sdk.bst:components/gnutls.bst
- freedesktop-sdk.bst:components/openssh.bst
- freedesktop-sdk.bst:components/audit.bst
- freedesktop-sdk.bst:components/polkit.bst
- freedesktop-sdk.bst:components/cyrus-sasl.bst
- freedesktop-sdk.bst:components/lvm2.bst
- freedesktop-sdk.bst:components/open-iscsi.bst
- freedesktop-sdk.bst:components/parted.bst
- freedesktop-sdk.bst:components/nftables.bst
- freedesktop-sdk.bst:components/btrfs-progs.bst
- freedesktop-sdk.bst:components/apparmor.bst
- freedesktop-sdk.bst:components/squashfs-tools.bst
- freedesktop-sdk.bst:components/rsync.bst
- freedesktop-sdk.bst:components/sdl3.bst
- freedesktop-sdk.bst:components/xorg-lib-pciaccess.bst
variables:
  strip-binaries: ''
config:
  install-commands:
  - |
    root='%{install-root}'
    units=usr/lib/systemd/system
    install -Dm644 dakota-virtualization.service "$root/$units/dakota-virtualization.service"
    mkdir -p "$root/$units/multi-user.target.wants"
    ln -s ../dakota-virtualization.service "$root/$units/multi-user.target.wants/"
    private="$root/usr/lib/dakota-virtualization"
    install -Dm644 /usr/lib/modules-load.d/incus.conf "$private/incus.conf"
    install -m644 /usr/lib/sysctl.d/60-libvirtd.conf "$private/"
    printf '%s\n' 'L /run/sysctl.d/60-libvirtd.conf - - - - /usr/lib/dakota-virtualization/60-libvirtd.conf' > "$private/boot.conf"
    cd /
    cp -a --parents etc/libvirt etc/sasl2/libvirt.conf etc/default/incus \
      etc/apparmor.d/usr.lib.libvirt.virt-aa-helper etc/apparmor.d/usr.sbin.virtqemud \
      etc/apparmor.d/usr.sbin.libvirtd etc/apparmor.d/abstractions/libvirt-* etc/apparmor.d/libvirt \
      usr/share/polkit-1/actions/org.libvirt.*.policy usr/share/polkit-1/rules.d/50-libvirt.rules \
      usr/lib/firewalld/policies/libvirt*.xml usr/lib/firewalld/zones/libvirt*.xml \
      usr/lib/sysusers.d/libvirt*.conf usr/lib/sysusers.d/incus.conf usr/lib/tmpfiles.d/libvirt.conf \
      usr/lib/tmpfiles.d/incus.conf usr/lib/systemd/system-preset/80-libvirt.preset \
      usr/lib/systemd/system-preset/80-incus.preset usr/libexec/incus/incus-agent \
      usr/share/licenses/bluefin/libvirt usr/share/licenses/bluefin/incus "$root/"
    install -Dm700 usr/libexec/incus/fuidshift "$root/usr/libexec/incus/fuidshift"
    # The native presets disable these units. Also guard locally enabled
    # sockets and services on boots where the extension is not available.
    for unit in "$units"/virt*d.service "$units"/virt*d*.socket "$units"/libvirtd*.socket \
        "$units"/libvirtd.service "$units"/libvirt-guests.service "$units"/virt-secret-init-encryption.service \
        "$units"/incus*.service "$units"/incus*.socket; do
      cp -a --parents "$unit" "$root/"
      mkdir -p "$root/$unit.d"
      printf '%s\n' '[Unit]' 'After=systemd-sysext.service' 'ConditionKernelCommandLine=!systemd.sysext=0' \
        'ConditionPathIsSymbolicLink=/run/extensions/virtualization.raw' \
        'ConditionPathExists=/usr/lib/extension-release.d/extension-release.virtualization' \
        > "$root/$unit.d/50-dakota-virtualization.conf"
    done
    cp -a --parents "$units"/virt-guest-shutdown.target "$root/"
    printf '\nuser = "qemu"\ngroup = "qemu"\n' >> "$root/etc/libvirt/qemu.conf"
public:
  bst:
    integration-commands:
    - |
      for file in /etc/subuid /etc/subgid; do
        grep -qxF 'root:1000000:1000000000' "$file" || printf '%s\n' 'root:1000000:1000000000' >> "$file"
      done
