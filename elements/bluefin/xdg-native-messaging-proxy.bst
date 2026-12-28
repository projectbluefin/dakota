kind: meson
description: >-
  Session D-Bus service that lets sandboxed browsers start native messaging
  hosts installed on the host. Flatpak Firefox is configured by common to use
  it; without the service, browser extensions cannot reach their host helpers.

sources:
- kind: git_repo
  url: github:flatpak/xdg-native-messaging-proxy.git
  track: '[0-9]*.[0-9]*.[0-9]*'
  exclude:
  - '*rc*'
  - '*beta*'
  ref: 0.1.0-0-g6ed8dc156702494471e7dab4c03b9bdbe48d4573

variables:
  meson-local: >-
    -Dsystemd-user-unit-dir=/usr/lib/systemd/user

build-depends:
- freedesktop-sdk.bst:public-stacks/buildsystem-meson.bst

depends:
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst
- gnome-build-meta.bst:sdk/glib.bst
- gnome-build-meta.bst:sdk/json-glib.bst
- gnome-build-meta.bst:sdk/libdex.bst
