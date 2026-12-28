kind: manual

sources:
- kind: git_repo
  url: github:StorageB/custom-command-menu.git
  track: 'v[0-9]*'
  ref: v16-0-g66e5d62a6b71f1b38c4d170d6c6244f7609e563f
  directory: src
- kind: local
  path: files/dconf
  directory: dconf

build-depends:
- freedesktop-sdk.bst:public-stacks/buildsystem-make.bst
- freedesktop-sdk.bst:components/jq.bst

depends:
- freedesktop-sdk.bst:components/gettext.bst
- gnome-build-meta.bst:sdk/glib.bst
- gnome-build-meta.bst:core/gnome-shell.bst

variables:
  strip-binaries: ""

config:
  install-commands:
  - |
    _uuid="$(jq -r .uuid src/metadata.json)"

    glib-compile-schemas --strict src/schemas/
    install -d "%{install-root}/usr/share/gnome-shell/extensions/${_uuid}"
    cp -R src/* "%{install-root}/usr/share/gnome-shell/extensions/${_uuid}/"

    # Install schema to system dir so gschema overrides (e.g. menuicon-setting) apply
    install -Dm644 src/schemas/org.gnome.shell.extensions.custom-command-list.gschema.xml \
      "%{install-root}/usr/share/glib-2.0/schemas/org.gnome.shell.extensions.custom-command-list.gschema.xml"

    # Override bluefin-common's ptyxis keybindings with xdg-terminal-exec (Ghostty in dakota)
    install -Dm644 dconf/06-dakota-keybindings \
      "%{install-root}%{sysconfdir}/dconf/db/distro.d/06-dakota-keybindings"
    # Extension defaults that must go through the dconf db (bundled schemas
    # ignore gschema overrides); see the keyfile header.
    install -Dm644 dconf/08-dakota-extension-defaults \
      "%{install-root}%{sysconfdir}/dconf/db/distro.d/08-dakota-extension-defaults"
  - |
    %{install-extra}
