kind: manual

# Published per-extension archive from bluefin-bling's YY.MM.N release.
# Renovate moves the tag and SHA-256 together; never pin a branch or main.
sources:
- kind: zip
  base-dir: ""
  url: github_files:projectbluefin/bluefin-bling/releases/download/26.12.0/syncthing-toggle.zip
  ref: 240b7d00d9a1c25486a5fda9b7b1a9e45b248328e7fc3f0c5d4d84e2fd77f876

build-depends:
- core/sandbox-tools.bst
- freedesktop-sdk.bst:components/jq.bst

runtime-depends:
- bluefin/uutils-coreutils.bst
- freedesktop-sdk.bst:bootstrap/bash.bst
- freedesktop-sdk.bst:components/podman.bst
- freedesktop-sdk.bst:components/xdg-user-dirs.bst
- gnome-build-meta.bst:sdk/gjs.bst
- gnome-build-meta.bst:sdk/libsoup.bst

depends:
# Retain the native unit for safe migration of existing, stopped services.
- bluefin/syncthing.bst
- gnome-build-meta.bst:sdk/glib.bst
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

    glib-compile-schemas --strict "${_dest}/schemas"

    install -Dm644 schemas/org.gnome.shell.extensions.syncthing-toggle.gschema.xml \
      "%{install-root}%{datadir}/glib-2.0/schemas/org.gnome.shell.extensions.syncthing-toggle.gschema.xml"
  - |
    %{install-extra}
