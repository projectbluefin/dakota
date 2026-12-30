kind: manual
description: |
  The AppArmor profiles Dakota enforces, picked from upstream's set, with the
  shared files (abi, abstractions, tunables) that every profile includes. The
  libvirt and LXC elements ship their own profiles, which need those files.

  Left out on purpose:
  - The "unconfined" stubs (flatpak, podman, steam, ...). They only exempt
    programs from Ubuntu's user namespace restriction, which the mainline
    kernel does not have.
  - zgrep. It allows /usr/bin/cat, rm and mktemp by path, but AppArmor sees
    the uutils-coreutils binary those links point to and would deny them.
  - Samba. Its profile only allows shares under home directories.
  - Profiles for programs that are not in the image.

  See docs/apparmor.md before adding one.

build-depends:
- core/sandbox-tools.bst
- freedesktop-sdk.bst:components/apparmor-profiles.bst

# apparmor_parser and apparmor.service, which load the profiles at boot.
depends:
- freedesktop-sdk.bst:components/apparmor.bst

variables:
  strip-binaries: ""
  profiles: >-
    unix-chkpwd
    usr.sbin.avahi-daemon
    usr.sbin.dnsmasq

config:
  install-commands:
  - |
    src="%{sysconfdir}/apparmor.d"
    dest="%{install-root}%{sysconfdir}/apparmor.d"
    install -d "${dest}"
    cp -r "${src}/abi" "${src}/abstractions" "${src}/local" "${src}/tunables" "${dest}/"
    for profile in %{profiles}; do
      install -Dm644 "${src}/${profile}" "${dest}/${profile}"
    done

  - |
    # Profiles name /home, /mnt, /opt and /srv, but AppArmor checks the real
    # path. Home directories can also be reached at /var/home, and the others
    # are links into /var. Without this, libvirt cannot read VM files there.
    dest="%{install-root}%{sysconfdir}/apparmor.d"
    install -d "${dest}/tunables/home.d"
    cat > "${dest}/tunables/home.d/dakota" <<'EOF'
    @{HOMEDIRS}+=/var/home/
    EOF
    cat > "${dest}/local/usr.lib.libvirt.virt-aa-helper" <<'EOF'
    /var/{mnt,opt,srv}/** r,
    EOF
    # /etc/ssl/openssl.cnf is a link to this file. swtpm reads it when a VM has
    # a virtual TPM, and libvirt's rules for VMs do not allow it.
    install -d "${dest}/abstractions/libvirt-qemu.d"
    cat > "${dest}/abstractions/libvirt-qemu.d/dakota" <<'EOF'
    /etc/pki/tls/openssl.cnf r,
    EOF

  - |
    # Compile each profile against only the files installed above, without
    # loading it, so a missing include fails here and not at boot.
    dest="%{install-root}%{sysconfdir}/apparmor.d"
    for profile in %{profiles}; do
      apparmor_parser --skip-kernel-load --skip-cache --base "${dest}" "${dest}/${profile}"
    done
