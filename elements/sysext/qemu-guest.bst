# Keep the guest agent independent of optional VM hosting. Keep the shared
# libraries needed by the SDK's QEMU build in the OS, not in a live overlay.
kind: manual
build-depends:
- core/sandbox-tools.bst
- gnome-build-meta.bst:freedesktop-sdk-extra.bst:components/qemu.bst
runtime-depends:
- freedesktop-sdk.bst:components/dtc.bst
- freedesktop-sdk.bst:components/libcap-ng.bst
- freedesktop-sdk.bst:components/libslirp.bst
- freedesktop-sdk.bst:components/liburing.bst
- freedesktop-sdk.bst:components/sdl2-compat.bst
- gnome-build-meta.bst:freedesktop-sdk-extra.bst:components/libcacard.bst
- gnome-build-meta.bst:freedesktop-sdk-extra.bst:components/spice.bst
- gnome-build-meta.bst:freedesktop-sdk-extra.bst:components/usbredir.bst
- gnome-build-meta.bst:freedesktop-sdk-extra.bst:components/virglrenderer.bst
variables:
  strip-binaries: ''
config:
  install-commands:
  - install -Dm755 /usr/bin/qemu-ga '%{install-root}/usr/bin/qemu-ga'
  - install -Dm644 -t '%{install-root}/usr/share/licenses/qemu-ga' /usr/share/licenses/freedesktop-sdk-extra/qemu/COPYING*
