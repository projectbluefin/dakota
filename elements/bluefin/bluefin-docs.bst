kind: manual

# Offline Bluefin documentation, opened by the logo menu's Documentation entry
# (the preinstalled Papers Flatpak gets read-only access in bluefin/common.bst).
# The documentation repository publishes every build as an immutable YY.MM.N
# release; scripts/update_sources.py advances the URL and checksum to the latest
# one.
sources:
- kind: remote
  url: github_files:projectbluefin/documentation/releases/download/26.12.4/bluefin.pdf
  ref: 4f7663361b510361736ad9a976e36a41857f037c4741ff27c3f893198425977d
  filename: bluefin.pdf

build-depends:
- core/sandbox-tools.bst

variables:
  strip-binaries: ""

config:
  install-commands:
  - install -Dm644 bluefin.pdf "%{install-root}%{datadir}/doc/bluefin/bluefin.pdf"
