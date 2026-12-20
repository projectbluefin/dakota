# The boot layer: oci/layers/boot-stack.bst plus the depmod output for the
# complete module set, checked by include/boot-layer.yml. Staged at
# /boot-set and copied out whole, so the artifact holds only boot files and
# no runtime dependencies.
kind: script

(@):
  - include/boot-layer.yml

build-depends:
  # Shell, coreutils and sed for the commands in include/boot-layer.yml;
  # runtime-minimal carries no shell since freedesktop-sdk 26.08.
  - core/sandbox-tools.bst
  - freedesktop-sdk.bst:components/sed.bst
  - freedesktop-sdk.bst:components/kmod.bst
  - freedesktop-sdk.bst:components/openssl.bst
  - freedesktop-sdk.bst:components/findutils.bst
  - filename: oci/layers/boot-stack.bst
    config:
      location: /boot-set

(?):
- sysext_graphics or (sysext_experimental and not sysext_bootstrap):
    build-depends:
      (>):
      - filename: sysext/graphics-profile.bst
        config:
          location: /graphics
    config:
      commands:
        (>):
        - |
          set -eu
          kernel="$(ls -1 '%{install-root}/usr/lib/modules')"
          test -f "/graphics/boot/usr/lib/modules/$kernel/modules.dep"
          # Replace the plain indexes only after depmod. The NVIDIA indexes
          # were made with the actual modules, not the future /run links.
          cp -a /graphics/boot/. '%{install-root}/'
          initrd="%{install-root}/usr/lib/modules/$kernel/initramfs.img"
          size=$(stat -c %s "$initrd")
          truncate -s "$(( (size + 3) / 4 * 4 ))" "$initrd"
          cat /graphics/graphics.cpio >> "$initrd"
- secure_boot_signing == true:
    build-depends:
      (>):
      - freedesktop-sdk.bst:components/sbsigntools-maybe.bst
