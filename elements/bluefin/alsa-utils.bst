kind: autotools
description: |
  ALSA utilities (alsamixer, alsactl, amixer, aplay/arecord, speaker-test, and MIDI/IEC tools) and mixer state save/restore.

  freedesktop-sdk ships alsa-lib (libasound) but no alsa-utils, so the image
  has no alsactl, no alsa-restore/alsa-state systemd units and no
  90-alsa-restore.rules. Nothing restores the kernel mixer state across
  reboots, and the /usr/share/alsa/init initialisation database is absent.
  On hardware whose power-on mixer defaults are muted or mis-routed
  (auto-mute, amp-enable, IEC958, output selection) this surfaces as
  "boots with broken sound" (projectbluefin/dakota#1027).

  We build alsa-utils to provide standard ALSA userland tools (alsamixer,
  amixer, aplay/arecord, speaker-test, aconnect/aseqnet, iecset) along with the
  mixer-state machinery: alsactl, its systemd units (statically enabled via
  sound.target.wants/ by `make install`), the udev rule that restores per-card
  state on hotplug, and the init database.

sources:
- kind: tar
  # Canonical upstream release tarball (alsa-project.org).
  #
  # LOCKSTEP CONSTRAINT: alsa-utils and alsa-lib release together and the utils
  # require the matching libasound ABI/API (1.2.16 needs snd_lib_log_* from
  # alsa-lib 1.2.16). This follows fdsdk's alsa-lib
  # (freedesktop-sdk.bst:components/alsa-lib.bst): the core-junctions update
  # selects the alsa-utils release of the same series and re-pins it.
  url: alsa_project:utils/alsa-utils-1.2.16.tar.bz2
  ref: 092399d5e8749a1d5e188e393157521cec4b75693b60ebb79bbce728cff2232c

build-depends:
- freedesktop-sdk.bst:public-stacks/buildsystem-autotools.bst
- freedesktop-sdk.bst:components/alsa-lib.bst
- freedesktop-sdk.bst:bootstrap/ncurses.bst
- freedesktop-sdk.bst:components/systemd.bst
- freedesktop-sdk.bst:components/pkg-config.bst

depends:
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst
- freedesktop-sdk.bst:components/alsa-lib.bst
- freedesktop-sdk.bst:bootstrap/ncurses.bst
variables:
  # alsactl is a sbin_PROGRAM and the units/udev rule bake in @sbindir@. This
  # is a merged-usr image (/usr/sbin -> bin), so installing into a real
  # /usr/sbin directory would collide with that symlink at compose time. Point
  # sbindir at /usr/bin: the binary lands in /usr/bin/alsactl and every
  # @sbindir@ token resolves to /usr/bin/alsactl.
  #
  # systemdsystemunitdir and udev-rules-dir are pinned to the image layout
  # (/usr/lib/...) rather than left to pkg-config auto-detection.
  #
  # The asound.state dir defaults to /var/lib/alsa (machine-local /var on this
  # image-based OS). Because bluefin-stack.bst wipes /var, install-commands
  # below ships a tmpfiles.d rule to recreate /var/lib/alsa at boot. The
  # optional tools are disabled to keep build-deps and footprint minimal.
  conf-local: >-
    --sbindir=%{bindir}
    --with-systemdsystemunitdir=%{indep-libdir}/systemd/system
    --with-udev-rules-dir=%{indep-libdir}/udev/rules.d
    --enable-alsamixer
    --disable-bat
    --disable-alsaloop
    --disable-alsaconf
    --disable-nhlt
    --disable-xmlto
    --disable-rst2man

config:
  install-commands:
  - '%{make-install}'
  # `make install` also runs alsa-utils' install-data-hook, which statically
  # enables the services by dropping relative symlinks into
  # %{indep-libdir}/systemd/system/sound.target.wants/ (sound.target is pulled
  # into every boot by udev's controlC*.device units). The units carry no
  # [Install] section, so a systemd-preset cannot enable them; the static
  # sound.target.wants/ symlinks are the correct, preset-all-safe mechanism.
  #
  # Strip docs/translations and remove the orphan alsatplg topology-compiler
  # plugin (which builds even with --disable-nhlt; drop alsatplg binary too).
  - rm -f "%{install-root}%{bindir}/alsatplg"
  - rm -rf "%{install-root}%{mandir}"
  - rm -rf "%{install-root}%{datadir}/locale"
  - rm -rf "%{install-root}%{libdir}/alsa-topology"
  # /var is wiped in bluefin-stack.bst; recreate /var/lib/alsa at boot so
  # `alsactl store` can persist asound.state on shutdown.
  - rm -rf "%{install-root}%{localstatedir}"
  - |
    install -Dm644 /dev/null "%{install-root}%{indep-libdir}/tmpfiles.d/alsa-utils.conf"
    cat > "%{install-root}%{indep-libdir}/tmpfiles.d/alsa-utils.conf" <<'EOF'
    d /var/lib/alsa 0755 root root -
    EOF
