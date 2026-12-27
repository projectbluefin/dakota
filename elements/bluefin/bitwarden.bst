# Official Bitwarden Linux desktop package.
kind: manual

sources:
- kind: remote
  filename: bitwarden-amd64.deb
  url: github_files:bitwarden/clients/releases/download/desktop-v2026.11.2/bit-Bitwarden-2026.11.2-amd64.deb
  ref: 8b74ca4a30f2e2c0def160140484bd674179e9fcaca59c4c1bd6e36d9bce814d
- kind: local
  path: files/bitwarden

build-depends:
- core/sandbox-tools.bst
- freedesktop-sdk.bst:components/libarchive.bst
- freedesktop-sdk.bst:components/bzip2.bst
- freedesktop-sdk.bst:components/xz.bst
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst

depends:
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst

variables:
  strip-binaries: ""

config:
  install-commands:
  - mkdir -p bitwarden-deb
  - bsdtar --no-same-owner -xf bitwarden-amd64.deb -C bitwarden-deb
  - bsdtar --no-same-owner -xf bitwarden-deb/data.tar.xz -C "%{install-root}" ./opt/Bitwarden ./usr/share/applications/bitwarden.desktop ./usr/share/icons/hicolor
  - chmod 4755 "%{install-root}/opt/Bitwarden/chrome-sandbox"
  - install -d "%{install-root}%{bindir}"
  - ln -s /opt/Bitwarden/bitwarden "%{install-root}%{bindir}/bitwarden"
  - install -Dm644 LICENSE.txt "%{install-root}%{datadir}/licenses/bitwarden/LICENSE.txt"
