# Historical path note: despite the directory name, this is Dakota's package
# manifest. Add or remove image content via `.bst` elements here — never via
# dnf/RPM/Containerfile overlay logic.
kind: stack

depends:
  - gnome-build-meta.bst:gnomeos-deps/deps.bst

  - bluefin/gnome-shell-extensions.bst

  # IBus Rime; users select their own input sources in GNOME.
  - bluefin/ibus-rime.bst

  - bluefin/brew.bst
  - bluefin/brew-tarball.bst

  - bluefin/uupd.bst
  - filename: bluefin/chairlift.bst
    (?):
    - sysext_catalog or sysext_test != 'off':
        filename: sysext/chairlift.bst

  - bluefin/ghostty.bst

  - bluefin/fastfetch.bst
  - bluefin/nerd-fonts-symbols.bst
  - bluefin/gum.bst
  - bluefin/tealdeer.bst
  - bluefin/ydotool.bst
  - bluefin/kanata.bst
  - bluefin/umotd.bst
  - bluefin/uwelcome.bst

  - bluefin/common.bst
  - bluefin/bluefin-docs.bst
  - bluefin/user-avatars.bst
  - bluefin/just-overrides.bst
  - bluefin/boot-splash-kargs.bst
  - bluefin/zswap-config.bst
  - bluefin/kexec-disable.bst
  - bluefin/swapfile.bst
  - bluefin/fstrim.bst
  - bluefin/btrfs-compression.bst
  - bluefin/firstboot-date.bst
  - bluefin/firstboot-services.bst
  - bluefin/bootc-install-config.bst
  # Disable junction units that Dakota does not want enabled.
  - bluefin/systemd-presets.bst
  - bluefin/composefs-loop-udisks-ignore.bst
  - bluefin/udev-groups.bst
  - bluefin/gnome-epub-thumbnailer.bst
  # Papers is preinstalled from Flathub as org.gnome.Papers instead of built
  # from gnome-build-meta. common.bst grants that Flatpak read access to the
  # Documentation PDF for the logo menu entry.
  - bluefin/wallpapers.bst

  - bluefin/uutils-coreutils.bst
  - bluefin/sudo-rs.bst
  - bluefin/sudo-linuxbrew-path.bst
  - bluefin/fprintd-system-auth.bst
  - bluefin/password-auth.bst
  - bluefin/fprintd-fingerprint-auth.bst
  - bluefin/oo7-passwd-pam.bst
  - bluefin/pam-u2f.bst
  # User units for the p11-kit server Flatpak apps use to reach smart cards.
  - bluefin/p11-kit-server-units.bst
  # efibootmgr and mokutil stay in every image: the Secure Boot tools in
  # the boot layer (oci/layers/boot-stack.bst) run them but cannot carry them.
  - bluefin/efibootmgr.bst
  - gnome-build-meta.bst:freedesktop-sdk-extra.bst:components/mokutil.bst
  - bluefin/xdg-terminal-exec.bst
  - bluefin/xdg-utils.bst
  - bluefin/gnome-software-shim.bst
  - bluefin/xdg-native-messaging-proxy.bst
  - bluefin/nautilus-python.bst
  - bluefin/gnome-ponytail-daemon.bst
  # Restores the VTE typelibs the app-drop strips out (dakota#1022)
  - bluefin/vte.bst
  - bluefin/network.bst
  - bluefin/nfs-utils.bst
  - bluefin/networkmanager-polkit.bst
  # GVfs already supplies AFC/MTP backends; AFC also needs the USB daemon.
  - bluefin/usbmuxd.bst
  # Exchange and Microsoft 365 backends for evolution-data-server, which
  # GNOME Calendar's Flatpak uses from the host (Fedora: evolution-ews-core).
  - bluefin/evolution-ews.bst
  - bluefin/ifuse.bst
  - bluefin/alsa-utils.bst
  - bluefin/brlaser.bst
  - bluefin/powertop.bst
  # - bluefin/lsp-plugins-lv2.bst

  # Include things missing from the gnomeos base image
  - gnome-build-meta.bst:core-deps/fwupd.bst

  # system-monitor shell extension needs GTop-2.0.typelib; only reaches the image
  # transitively via gnome-control-center otherwise (projectbluefin/dakota#1163)
  - gnome-build-meta.bst:core-deps/libgtop.bst

  - freedesktop-sdk.bst:components/containers-common.bst
  - freedesktop-sdk.bst:components/dmidecode.bst
  - freedesktop-sdk.bst:components/git-lfs.bst
  - freedesktop-sdk.bst:components/git.bst
  - freedesktop-sdk.bst:components/podman.bst
  - gnome-build-meta.bst:freedesktop-sdk-extra.bst:components/qemu-user.bst
  - freedesktop-sdk.bst:components/skopeo.bst

  - gnome-build-meta.bst:core/sysprof-app.bst

  - bluefin/distrobox.bst
  - gnome-build-meta.bst:freedesktop-sdk-extra.bst:components/just.bst
  - gnome-build-meta.bst:freedesktop-sdk-extra.bst:components/wl-clipboard.bst
  - bluefin/waypipe.bst

  - bluefin/bindmounts.bst
  - bluefin/migrate-var-home-passwd.bst

  # VM guest agents; each starts only on its own hypervisor.
  - bluefin/qemu-guest-agent.bst
  - bluefin/hyperv-daemons.bst

  - bluefin/nethogs.bst
  - bluefin/lm-sensors.bst
  - freedesktop-sdk.bst:components/which.bst
  # Expose /usr/share/vulkan/{icd.d,implicit_layer.d,explicit_layer.d} on
  # stock images so external/AppImage Vulkan loaders discover host ICDs.
  - freedesktop-sdk.bst:components/compat-vulkan-link.bst
  - bluefin/ddcutil.bst

# A sysext-test host is modular: it delivers these as extensions and keeps
# only their OS integration. Native editions, including the bootstrap
# that migrates to it, ship them directly.
(?):
- sysext_test != 'off':
    depends:
      (>):
      - sysext/virtualization-host.bst
      - sysext/docker-host.bst
      - sysext/developer-tools-host.bst
      - sysext/libnuma-host.bst
      - sysext/amd-rocm-host.bst
      - sysext/intel-oneapi-host.bst
      - sysext/nvidia-container-host.bst
      - sysext/cuda-development-host.bst
      - sysext/nvidia-dgx-host.bst
- sysext_test == 'off':
    depends:
      (>):
      - bluefin/tailscale.bst
      - bluefin/virtualization.bst
      - bluefin/incus.bst
      - bluefin/nspawn.bst
      - freedesktop-sdk.bst:components/debuginfod.bst
      - freedesktop-sdk.bst:components/flatpak-builder.bst
      - freedesktop-sdk.bst:components/bpf-maybe.bst
      - gnome-build-meta.bst:gnomeos-deps/bpftop.bst
      - bluefin/nicstat.bst
      - bluefin/tiptop.bst
      - gnome-build-meta.bst:freedesktop-sdk-extra.bst:components/numactl.bst
      - bluefin/sysstat.bst
      - bluefin/trace-cmd.bst
- sysext_bootstrap:
    depends:
      (>):
      - sysext/bridge.bst
- sysext_bootstrap or sysext_test != 'off':
    depends:
      (>):
      - sysext/boot-assessment.bst
- sysext_experimental:
    depends:
      (>):
      - sysext/trust.bst
- sysext_test != 'off':
    depends:
      (>):
      - sysext/manager.bst
      - sysext/catalog.bst
- sysext_test != 'off' and arch == 'x86_64':
    depends:
      (>):
      - sysext/gaming-host.bst
- arch == "x86_64":
    depends:
      (>):
      - bluefin/intel-media-driver.bst
      # x86_64 only: the aarch64 kernel enables neither vmwgfx nor VMCI, so
      # display auto-resize, the reason to ship it, cannot work there yet.
      - bluefin/open-vm-tools.bst
