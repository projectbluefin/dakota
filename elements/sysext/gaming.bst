# Desktop gaming userspace only. No device rules, daemons, GDM sessions or
# privileged update helpers. The OGC kernel is an independent image choice.
kind: manual
(@): include/sysext-release.yml
(?):
- arch != 'x86_64':
    (!): Steam requires the x86_64 host and i686 runtime
build-depends:
  (>):
  - gaming/steam-native.bst
  - gaming/gamescope.bst
  - gaming/sdl-gamecontrollerdb.bst
variables:
  extension: gaming
  extension-version: '1.1'
config:
  install-commands:
    (>):
    - |
      usr='%{install-root}/usr'
      lib='%{install-root}%{libdir}'
      mkdir -p "$usr/bin" "$lib" "$usr/share"
      cp -a /usr/bin/steam /usr/bin/steamdeps /usr/bin/gamescope* "$usr/bin/"
      cp -a /usr/lib/steam /usr/lib/i386-linux-gnu "$usr/lib/"
      ln -s i386-linux-gnu/ld-linux.so.2 "$usr/lib/ld-linux.so.2"
      ln -sfn libkeyutils.so.1 "$usr/lib/i386-linux-gnu/libkeyutils.so"
      cp -a /usr/share/gamescope "$usr/share/"
      mkdir -p "$usr/share/doc"
      cp -a /usr/share/doc/steam* "$usr/share/doc/"
      cd /usr/share
      cp --parents sdl/gamecontrollerdb.txt applications/steam.desktop icons/hicolor/*/apps/steam.png \
        pixmaps/steam*.png metainfo/com.valvesoftware.Steam.metainfo.xml "$usr/share/"
      # Install SONAMEs only. Xmu is in the build graph but not the OS.
      for so in libseat.so.1 libluajit-5.1.so.2 libXmu.so.6 libXRes.so.1 libVkLayer_FROG_gamescope_wsi_x86_64.so; do
        install -m755 "%{libdir}/$so" "$lib/$so"
      done
      # /usr/share/vulkan/* are OS symlinks. Populate their real destinations.
      install -Dm644 -t "$lib/GL/default/share/vulkan/implicit_layer.d" \
        /usr/share/vulkan/implicit_layer.d/VkLayer_FROG_gamescope_wsi.x86_64.json
      install -Dm644 -t "$lib/GL/default/lib/vulkan/icd.d" \
        /usr/lib/i386-linux-gnu/GL/default/lib/vulkan/icd.d/*.i686.json
      chmod -R u=rwX,go=rX "$usr"
