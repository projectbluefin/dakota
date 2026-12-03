kind: manual

# Published per-extension archive from bluefin-bling's YY.MM.N release.
# Renovate moves the tag and SHA-256 together; never pin a branch or main.
sources:
- kind: zip
  base-dir: ""
  url: github_files:projectbluefin/bluefin-bling/releases/download/26.12.0/power-status-color.zip
  ref: 9c613f8f0d109b2f7e154f2f175159b5220c6e1d27a16a5cbf9b3e931c3bf0fa

build-depends:
- core/sandbox-tools.bst
- freedesktop-sdk.bst:components/jq.bst

depends:
- gnome-build-meta.bst:core/gnome-shell.bst

variables:
  strip-binaries: ""

config:
  install-commands:
  - |
    _uuid="$(jq -r .uuid metadata.json)"
    _dest="%{install-root}%{datadir}/gnome-shell/extensions/${_uuid}"
    install -d "${_dest}"

    cp -R . "${_dest}/"
  - |
    %{install-extra}
