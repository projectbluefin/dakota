kind: manual

# Published per-extension archive from bluefin-bling's YY.MM.N release.
# Tracked in scripts/update_sources.py (RELEASES); never pin a branch or main.
sources:
- kind: zip
  base-dir: ""
  url: github_files:projectbluefin/bluefin-bling/releases/download/26.12.3/power-status-color.zip
  ref: 4a0e27fe22bc3f1c890e49145359f596dfa71db36fd5103ccd2fb5bfb7aa83ec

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
