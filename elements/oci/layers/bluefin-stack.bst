kind: stack

depends:
  - bluefin/deps.bst
  - oci/os-release.bst

  - freedesktop-sdk.bst:components/linux-firmware.bst
  - core/ntsync-modules-load.bst
  # The kernel, modules and initramfs ship in the boot layer
  # (oci/layers/boot.bst), so this stack never depends on secure_boot_signing.

  - gnome-build-meta.bst:gnomeos-deps/bootc.bst
  - gnome-build-meta.bst:oci/integration/bootc-config.bst
  - freedesktop-sdk.bst:vm/config/useradd-default.bst
  - freedesktop-sdk.bst:vm/config/sudo.bst
  - oci/var-tmpfiles-tool.bst

# Gaming host stack + Flathub preinstalls, only with `-o gaming true`.
# Covers both variants: bluefin-nvidia-stack.bst depends on this stack.
(?):
- gaming == true:
    depends:
      (>):
      - gaming/deps.bst

public:
  bst:
    integration-commands:
      # Overwrite the zram-generator config from gnomeos-deps/zram-generator.bst.
      # An element-level override loses the staging-order overlap (see
      # .agents/skills/dakota-buildstream/SKILL.md); integration commands run after all staging,
      # so this is the deterministic winner. No [zramN] section = no zram device.
      - printf '# zram disabled; Dakota swaps via zswap + /var/swap/swapfile\n' > /usr/lib/systemd/zram-generator.conf

      # Enable Avahi mDNS (.local) resolution via nss-mdns before
      # systemd-resolved (matching Fedora's nsswitch.conf), and keep /etc/hosts
      # ahead of resolve. Updating systemd's factory template fixes fresh
      # installs; bluefin/migrate-nsswitch-mdns.bst migrates existing /etc.
      - |
        sed -i 's/^hosts:[[:space:]]\+mymachines resolve \[!UNAVAIL=return\] files myhostname dns$/hosts:          files mymachines mdns4_minimal [NOTFOUND=return] resolve [!UNAVAIL=return] myhostname dns/' /usr/share/factory/etc/nsswitch.conf
        grep -q '^hosts:.*files.*mdns4_minimal \[NOTFOUND=return\] resolve \[!UNAVAIL=return\]' /usr/share/factory/etc/nsswitch.conf
      # Drop gnomeos-deps/zswap-generator.bst. Its default swap file lives on
      # the read-only root at /swap and would duplicate /var/swap/swapfile.
      # The watermark sysctls it ships live in bluefin/zswap-config.bst.
      - rm -rf /usr/lib/systemd/system-generators/zswap-generator /usr/lib/zswap-generator /usr/lib/sysctl.d/50-zswap.conf

      # freedesktop-sdk's platform.bst pulls in components/libgamemode.bst, but
      # no Dakota variant ships the gamemoded daemon. Without it the client is
      # dead weight and `gamemoderun` fails on D-Bus activation, so drop the
      # whole client set. Flatpak apps use their own runtime copy.
      - rm -fv %{bindir}/gamemoderun %{libdir}/libgamemode.so* %{libdir}/libgamemodeauto.so*
      - rm -rfv %{datadir}/licenses/freedesktop-sdk/gamemode

      - rm -rfv /boot /run

      # Required for bootc to create the image
      - mkdir /boot
      - mkdir /run
      - mkdir /sysroot
      - mkdir /sysroot/ostree

      # Generate tmpfiles.d rules for uncovered /var directories and fail the
      # build on any unaccounted non-directory entries before wiping /var.
      - python3 /usr/lib/dakota-build/var_tmpfiles.py --root / --output /usr/lib/tmpfiles.d/zz-dakota-var.conf

      # Remove link paths first: ln -s nests inside an existing directory.
      - rm -rfv /home /root /opt /mnt /srv /var /ostree /usr/local
      # Mount points for bind mounts
      - mkdir /home /root
      - mkdir -p /var/home /var/roothome /var/opt /var/mnt /var/srv /var/tmp
      # Relative targets: bootc container lint rejects absolute ones.
      - ln -sT sysroot/ostree /ostree
      - ln -sT var/opt /opt
      - ln -sT var/mnt /mnt
      - ln -sT var/srv /srv
      - ln -sT ../var/usrlocal /usr/local

      - touch /etc/machine-id
