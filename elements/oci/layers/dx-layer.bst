# Delta filesystem layer containing only the /usr additions from
# bluefin/dx-deps.bst relative to oci/layers/bluefin.bst, plus seeded /etc
# config templates under /usr/share/developer-experience/etc/.
kind: script

build-depends:
  - gnome-build-meta.bst:gnomeos/make-layer.bst
  - gnome-build-meta.bst:freedesktop-sdk.bst:components/fakecap.bst
  - filename: oci/layers/bluefin.bst
    config:
      location: /sysroot
  - filename: oci/layers/dx-filesystem.bst
    config:
      location: /sysroot-dx

environment:
  LD_PRELOAD: /usr/libexec/fakecap/fakecap.so
  FAKECAP_DB: /fakecap

config:
  commands:
    - mkdir -p /fakecap "%{install-root}/usr"
    - make-layer /sysroot/usr /sysroot-dx/usr "%{install-root}/usr"
    - |
      seed_dir="%{install-root}/usr/share/developer-experience/etc"
      if [ -f /sysroot-dx/etc/default/incus ]; then
        install -Dm644 /sysroot-dx/etc/default/incus "${seed_dir}/default/incus"
      fi
      if [ -d /sysroot-dx/etc/libvirt ]; then
        mkdir -p "${seed_dir}/libvirt"
        for conf in /sysroot-dx/etc/libvirt/*.conf; do
          [ -f "$conf" ] && install -Dm644 "$conf" "${seed_dir}/libvirt/$(basename "$conf")"
        done
      fi
    - |
      if [ -e "%{install-root}/usr/sbin" ]; then
        echo "FATAL: dx-layer must not contain /usr/sbin (Dakota symlinks /usr/sbin -> bin)" >&2
        exit 1
      fi
