kind: manual

# Published per-extension archive from bluefin-bling's YY.MM.N release.
# Renovate moves the tag and SHA-256 together; never pin a branch or main.
sources:
- kind: zip
  base-dir: ""
  url: github_files:projectbluefin/bluefin-bling/releases/download/26.12.1/power-status-color.zip
  ref: ca306118375b29b22f8d1b39860ea870c24a5941a9f57ff613cbc3802cf901bc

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
