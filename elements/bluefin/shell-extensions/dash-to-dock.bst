kind: make

sources:
- kind: git_repo
  url: github:micheleg/dash-to-dock.git
  track: extensions.gnome.org-v*
  ref: extensions.gnome.org-v111-0-g4f3543407fa7a866cb933a114342832a17da6f91
# GNOME Shell imports every enabled extension before it enables any, so the
# dock can come up after startup-complete and disable-overview-on-startup never
# took effect (micheleg/dash-to-dock#2582). Same file as projectbluefin/utah
# patches/dash-to-dock; drop it once upstream closes the late-enable case.
- kind: patch
  path: patches/dash-to-dock/0001-close-startup-overview-when-enabled-late.patch

build-depends:
- freedesktop-sdk.bst:public-stacks/buildsystem-make.bst
- freedesktop-sdk.bst:components/jq.bst

depends:
- freedesktop-sdk.bst:components/gettext.bst
- gnome-build-meta.bst:sdk/glib.bst
- gnome-build-meta.bst:freedesktop-sdk-extra.bst:components/sassc.bst
- gnome-build-meta.bst:core/gnome-shell.bst

variables:
  strip-binaries: ""

config:
  install-commands:
  - |
    _uuid="$(jq -r .uuid metadata.json)"
    %{make-install}

    # Move the schemas from /usr/share/glib-2.0 to the extension's directory and compile it there
    mkdir -p "%{install-root}%{datadir}/gnome-shell/extensions/${_uuid}/schemas"
    mv "%{install-root}%{datadir}/glib-2.0/schemas/org.gnome.shell.extensions.dash-to-dock.gschema.xml" "%{install-root}%{datadir}/gnome-shell/extensions/${_uuid}/schemas"
    glib-compile-schemas --strict "%{install-root}%{datadir}/gnome-shell/extensions/${_uuid}/schemas"
  - |
    %{install-extra}
