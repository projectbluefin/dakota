kind: manual

# Offline Bluefin documentation, opened by the logo menu's Documentation entry
# (the preinstalled Papers Flatpak gets read-only access in bluefin/common.bst).
# The documentation repository publishes every build as an immutable YY.MM.N
# release; scripts/update_sources.py advances the URL and checksum to the latest
# one.
sources:
- kind: remote
  url: github_files:projectbluefin/documentation/releases/download/26.12.2/bluefin.pdf
  ref: c961eddca95f8b685615432aad34b7e77432d050a9c459bd429bfc8e2692b153
  filename: bluefin.pdf

build-depends:
- core/sandbox-tools.bst

variables:
  strip-binaries: ""

config:
  install-commands:
  - install -Dm644 bluefin.pdf "%{install-root}%{datadir}/doc/bluefin/bluefin.pdf"
