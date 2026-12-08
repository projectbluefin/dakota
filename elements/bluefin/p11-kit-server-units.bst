kind: manual
description: |
  p11-kit's per-user PKCS#11 server units. Flatpak apps (PJeOffice Pro,
  Tessera) reach host smart cards and USB tokens only through the socket
  this server listens on, %t/p11-kit/pkcs11.

  freedesktop-sdk builds p11-kit before systemd with -Dsystemd=disabled, so
  its artifact ships the p11-kit server but not these units. Adding the units
  there would change p11-kit's cache key and rebuild most of the image, so
  this element installs only the two unit files, from the same p11-kit
  commit the SDK builds. update_sources.py keeps that pin in step with the
  SDK.

  The socket is left disabled, as on Fedora and Bluefin Classic. Enable it
  per user with `systemctl --user enable --now p11-kit-server.socket`.

sources:
- kind: git_repo
  url: github:p11-glue/p11-kit.git
  ref: 0.26.6-0-gf9813f90a51761dc75b5dcd8d9766466b8904f5c

build-depends:
- core/sandbox-tools.bst
- freedesktop-sdk.bst:components/sed.bst
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst

runtime-depends:
- freedesktop-sdk.bst:components/p11-kit.bst

variables:
  strip-binaries: ""

config:
  install-commands:
  - install -Dm644 p11-kit/p11-kit-server.socket "%{install-root}%{indep-libdir}/systemd/user/p11-kit-server.socket"
  # Same substitution p11-kit's meson build performs on the template.
  - |
    sed 's|@bindir@|%{bindir}|g' p11-kit/p11-kit-server.service.in > p11-kit-server.service
    install -Dm644 p11-kit-server.service "%{install-root}%{indep-libdir}/systemd/user/p11-kit-server.service"
  - install -Dm644 COPYING "%{install-root}%{datadir}/licenses/p11-kit-server-units/COPYING"
