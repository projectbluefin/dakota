kind: manual

# Offline Bluefin documentation, opened by the logo menu's Documentation entry
# (the preinstalled Papers Flatpak gets read-only access in bluefin/common.bst).
# The documentation repository publishes every build as an immutable YY.MM.N
# release; scripts/update_sources.py advances the URL and checksum to the latest
# one.
sources:
- kind: remote
  url: github_files:projectbluefin/documentation/releases/download/26.12.1/bluefin.pdf
  ref: df128fc406ea4b65cb7cec10db34ab55d1ee5aefafe4f2b6e44c7e0ad2a2be86
  filename: bluefin.pdf

build-depends:
- core/sandbox-tools.bst

variables:
  strip-binaries: ""

config:
  install-commands:
  - install -Dm644 bluefin.pdf "%{install-root}%{datadir}/doc/bluefin/bluefin.pdf"
