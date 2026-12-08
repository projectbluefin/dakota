kind: cmake
description: |
  Exchange Web Services and Microsoft 365 backends for evolution-data-server:
  the address books, calendars, task and memo lists GNOME Calendar and
  Contacts read for Exchange and Microsoft 365 accounts. GNOME Calendar's
  Flatpak talks to the host evolution-data-server, so the backends belong in
  the image.

  Built without the Evolution parts, this is the file set Fedora ships as
  evolution-ews-core. evolution-ews requires an evolution-data-server at
  least as new as itself: update_sources.py keeps it on the release of
  gnome-build-meta's core-deps/evolution-data-server.bst.

sources:
- kind: git_repo
  url: gnome:evolution-ews.git
  track: '3.62.1'
  ref: 3.62.1-0-g82921380d1f629b230906f800c064133bde6d6ee

build-depends:
- freedesktop-sdk.bst:public-stacks/buildsystem-cmake.bst
- freedesktop-sdk.bst:components/gettext.bst
- gnome-build-meta.bst:freedesktop-sdk-extra.bst:components/intltool.bst

depends:
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst
- gnome-build-meta.bst:core-deps/evolution-data-server.bst
- gnome-build-meta.bst:sdk/gtk+-3.bst
- gnome-build-meta.bst:sdk/json-glib.bst
- gnome-build-meta.bst:sdk/libsoup.bst
- bluefin/libmspack.bst

variables:
  cmake-local: >-
    -DLIB_INSTALL_DIR=%{libdir}
    -DSYSCONF_INSTALL_DIR=%{sysconfdir}
    -DWITH_EVOLUTION=OFF
    -DWITH_MSPACK=ON
    -DENABLE_TESTS=OFF

config:
  install-commands:
    (>):
    # Describes the Evolution add-on, which is not built here; Fedora ships
    # it outside evolution-ews-core too.
    - rm "%{install-root}%{datadir}/metainfo/org.gnome.Evolution-ews.metainfo.xml"
    - install -Dm644 COPYING "%{install-root}%{datadir}/licenses/evolution-ews/COPYING"
