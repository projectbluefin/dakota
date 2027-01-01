# What the Developer Tools extension needs from the OS: units, D-Bus and
# polkit files taken from the native builds, and the programs and libraries
# the tools call that nothing else keeps in a modular image.
kind: manual
build-depends:
- core/sandbox-tools.bst
- bluefin/nspawn.bst
- bluefin/sysstat.bst
- freedesktop-sdk.bst:components/debuginfod.bst
runtime-depends:
- bluefin/libtracefs.bst
# bpftool links libbfd and libopcodes; flatpak-builder runs debugedit.
- freedesktop-sdk.bst:bootstrap/debugedit.bst
- freedesktop-sdk.bst:bootstrap/elfutils.bst
- freedesktop-sdk.bst:components/binutils.bst
- freedesktop-sdk.bst:components/curl.bst
- freedesktop-sdk.bst:components/json-c.bst
- freedesktop-sdk.bst:components/libarchive.bst
- freedesktop-sdk.bst:components/libmicrohttpd.bst
- freedesktop-sdk.bst:components/sqlite.bst
- freedesktop-sdk.bst:components/xz.bst
variables:
  strip-binaries: ''
config:
  install-commands:
  - |
    root='%{install-root}'
    units=usr/lib/systemd/system
    cd /
    mkdir -p "$root"
    cp -a --parents etc/sysconfig/sysstat etc/sysconfig/sysstat.ioconf \
      usr/lib/systemd/system-preset/80-sysstat.preset usr/lib/tmpfiles.d/sysstat.conf \
      usr/share/dbus-1/system-services/org.nspawn.service usr/share/dbus-1/system.d/org.nspawn.conf \
      usr/share/polkit-1/actions/org.nspawn.policy "$root/"
    for unit in "$units"/nspawn.service "$units"/sysstat*.service "$units"/sysstat*.timer; do
      cp -a --parents "$unit" "$root/"
      mkdir -p "$root/$unit.d"
      printf '%s\n' '[Unit]' 'After=systemd-sysext.service' 'ConditionKernelCommandLine=!systemd.sysext=0' \
        'ConditionPathIsSymbolicLink=/run/extensions/developer-tools.raw' \
        'ConditionPathExists=/usr/lib/extension-release.d/extension-release.developer-tools' \
        > "$root/$unit.d/50-dakota-developer-tools.conf"
    done
    # The base elfutils has a stub in place of the debuginfod client library.
    # Keep the working client that the native image gets from debuginfod.bst.
    cp -a --parents usr/bin/debuginfod-find "%{libdir}"/libdebuginfod-*.so "%{libdir}/libdebuginfod.so.1" "$root/"
public:
  bst:
    overlap-whitelist:
    - "%{bindir}/debuginfod-find"
    - "%{libdir}/libdebuginfod-*.so"
    - "%{libdir}/libdebuginfod.so.1"
