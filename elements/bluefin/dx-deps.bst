# Developer Experience stack: virtualization, Incus, tracing, and packaging
# tools exported into the standalone developer-experience systemd-sysext.
kind: stack

depends:
  - bluefin/virtualization.bst
  - bluefin/incus.bst
  - bluefin/nspawn.bst

  - freedesktop-sdk.bst:components/flatpak-builder.bst
  - freedesktop-sdk.bst:components/debuginfod.bst

  - freedesktop-sdk.bst:components/bpf-maybe.bst
  - gnome-build-meta.bst:gnomeos-deps/bpftop.bst
  - gnome-build-meta.bst:core/sysprof-app.bst

  - bluefin/nicstat.bst
  - bluefin/tiptop.bst
  - gnome-build-meta.bst:freedesktop-sdk-extra.bst:components/numactl.bst
  - bluefin/sysstat.bst
  - bluefin/trace-cmd.bst
