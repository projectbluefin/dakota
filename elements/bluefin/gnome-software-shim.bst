# Compatibility shim for xdg-desktop-portal-gnome's "Find More in Software"
# button (AppChooserDialog hardcodes spawning `gnome-software`). Dakota ships
# Bazaar (io.github.kolunmi.Bazaar) instead of GNOME Software.
kind: manual

sources:
- kind: local
  path: files/gnome-software-shim

build-depends:
- core/sandbox-tools.bst

depends:
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst

variables:
  strip-binaries: ''

config:
  install-commands:
  - |
    install -Dm755 gnome-software "%{install-root}%{bindir}/gnome-software"
  - |
    %{install-extra}
