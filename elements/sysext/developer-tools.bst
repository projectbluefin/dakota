# Command-line developer and tracing tools. Units, D-Bus and polkit files
# stay in the OS (sysext/developer-tools-host.bst). debuginfod-find is not
# here because the base elfutils always installs that path.
kind: manual
(@): include/sysext-release.yml
(?):
- arch != 'x86_64':
    (!): The local Developer Tools catalog is for x86_64
build-depends:
  (>):
  - bluefin/nspawn.bst
  - bluefin/nicstat.bst
  - bluefin/sysstat.bst
  - bluefin/tiptop.bst
  - bluefin/trace-cmd.bst
  - freedesktop-sdk.bst:components/bpf-maybe.bst
  - freedesktop-sdk.bst:components/debuginfod.bst
  - freedesktop-sdk.bst:components/flatpak-builder.bst
  - gnome-build-meta.bst:freedesktop-sdk-extra.bst:components/numactl.bst
  - gnome-build-meta.bst:gnomeos-deps/bpftop.bst
variables:
  extension: developer-tools
  # The bundle's own revision. Raise it when any of the tools change.
  extension-version: '1.0'
config:
  install-commands:
    (>):
    - |
      usr='%{install-root}/usr'
      cd /usr
      install -Dm755 -t "$usr/bin" bin/nspawn bin/flatpak-builder bin/debuginfod \
        bin/bpftool bin/bpf_asm bin/bpf_dbg bin/bpf_jit_disasm bin/bpftop bin/trace-cmd \
        bin/sar bin/iostat bin/mpstat bin/pidstat bin/cifsiostat bin/tapestat bin/sadf \
        bin/nicstat bin/tiptop bin/numactl bin/numastat bin/numademo bin/memhog \
        bin/migspeed bin/migratepages
      ln -s tiptop "$usr/bin/ptiptop"
      # sar runs sadc, and the opt-in collection units run sa1 and sa2.
      install -Dm755 -t "$usr/lib/sa" lib/sa/sadc lib/sa/sa1 lib/sa/sa2
      install -Dm755 "%{libdir}/libnuma.so.1" "%{install-root}%{libdir}/libnuma.so.1"
      mkdir -p "$usr/share/licenses/%{extension}"
      cp -a share/licenses/bluefin/nspawn share/licenses/nicstat share/licenses/sysstat \
        share/licenses/tiptop share/licenses/trace-cmd share/licenses/freedesktop-sdk/flatpak-builder \
        share/licenses/freedesktop-sdk/debuginfod share/licenses/freedesktop-sdk-extra/numactl \
        "$usr/share/licenses/%{extension}/"
      chmod -R u=rwX,go=rX "$usr/share"
