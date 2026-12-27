# Brave Origin's official Linux archive, installed directly into the host image.
kind: manual

sources:
- kind: remote
  url: github_files:brave/brave-browser/releases/download/v1.101.68/brave-origin-1.101.68-linux-amd64.zip
  ref: 32ceec792f30572b810dd1d7976fa3039e01117ec94e25af6a665c211812177f
- kind: local
  path: files/brave-origin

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
  license-files-extra: "LICENSE"

config:
  install-commands:
  - mkdir -p "%{install-root}%{libdir}/brave-origin"
  - bsdtar --no-same-owner -xf brave-origin-1.101.68-linux-amd64.zip -C "%{install-root}%{libdir}/brave-origin"
  - chmod 4755 "%{install-root}%{libdir}/brave-origin/chrome-sandbox"
  - install -Dm755 launch "%{install-root}%{bindir}/brave-origin-launcher"
  - install -Dm644 brave-origin.desktop "%{install-root}%{datadir}/applications/brave-origin.desktop"
  - install -Dm644 "%{install-root}%{libdir}/brave-origin/product_logo_128.png" "%{install-root}%{datadir}/icons/hicolor/128x128/apps/brave-origin.png"
  - "%{install-extra}"
