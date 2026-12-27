# Google Chrome stable from Google's official Debian package archive.
kind: manual

sources:
- kind: remote
  filename: google-chrome-stable.deb
  url: google_downloads:linux/chrome/deb/pool/main/g/google-chrome-stable/google-chrome-stable_159.0.8154.112-1_amd64.deb
  ref: 41145cd1d7b45a1e6138cb5dd57af3ceadd500693c011638c9befc8be8cede84
- kind: local
  path: files/google-chrome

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
  - mkdir -p chrome-deb
  - bsdtar --no-same-owner -xf google-chrome-stable.deb -C chrome-deb
  - bsdtar --no-same-owner -xf chrome-deb/data.tar.xz -C "%{install-root}" ./opt/google/chrome ./usr/bin/google-chrome-stable ./usr/share/applications/google-chrome.desktop
  - mkdir -p "%{install-root}/usr/lib/google-chrome"
  - mv "%{install-root}%{bindir}/google-chrome-stable" "%{install-root}/usr/lib/google-chrome/google-chrome-stable"
  - install -Dm755 launch "%{install-root}%{bindir}/google-chrome-stable"
  - chmod 4755 "%{install-root}/opt/google/chrome/chrome-sandbox"
  - install -Dm644 "%{install-root}/opt/google/chrome/product_logo_128.png" "%{install-root}%{datadir}/icons/hicolor/128x128/apps/google-chrome.png"
  - install -Dm644 LICENSE.txt "%{install-root}%{datadir}/licenses/google-chrome/LICENSE.txt"
