kind: manual

sources:
# Docker source pins the per-architecture manifest digest from projectbluefin/artwork.
# Multi-arch index: ghcr.io/projectbluefin/bluefin-wallpapers-gnome:v20261020
- kind: docker
  url: ghcr:projectbluefin/bluefin-wallpapers-gnome
  track: latest
  (?):
  - arch == "x86_64":
      ref: 4fda15b22c9886b7e33eeebf889732d1240ab69187cb93d38cf66f789b987c07
  - arch == "aarch64":
      ref: 18637092c7c955a5d3fe58084ef0b7658a9a4903e03f2a944e6478f4825694a9

build-depends:
- core/sandbox-tools.bst
- freedesktop-sdk.bst:components/sed.bst
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst

variables:
  strip-binaries: ""

config:
  install-commands:
  - |
    sed -i 's|~\/\.local\/share|\/usr\/share|' *.xml gnome-background-properties/*.xml
    # GNOME Shell 51's Gly background loader sniffs content type; slideshow XMLs
    # without an XML declaration are classified as text/plain and fail to load.
    for f in *.xml; do
      head -n 1 "$f" | grep -q '^<?xml' || sed -i '1i <?xml version="1.0" encoding="UTF-8"?>' "$f"
    done
    mkdir -p "%{install-root}%{datadir}/backgrounds/bluefin"
    cp -r *.jxl *.svg *.xml "%{install-root}%{datadir}/backgrounds/bluefin"
    cp -r gnome-background-properties "%{install-root}%{datadir}/gnome-background-properties"
  - "%{install-extra}"
