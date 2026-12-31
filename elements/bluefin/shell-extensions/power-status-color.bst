kind: manual

# Published per-extension archive from bluefin-bling's YY.MM.N release.
# Tracked in scripts/update_sources.py (RELEASES); never pin a branch or main.
sources:
- kind: zip
  base-dir: ""
  url: github_files:projectbluefin/bluefin-bling/releases/download/26.12.2/power-status-color.zip
  ref: aa6f289af63138c063fb54b499e3737ee70255080c790377c48306d8c23b790c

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
