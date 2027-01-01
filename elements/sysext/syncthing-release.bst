kind: manual
(@): include/sysext-release.yml
build-depends:
  (>):
  - sysext/syncthing-files.bst
variables:
  extension: syncthing
  # Use the packaged application, not a second copy of its source pin.
  extension-version: '$(cat syncthing.version)'
config:
  build-commands:
  - |
    output=$(HOME=/tmp /usr/bin/syncthing --version)
    set -- $output
    test "$1" = syncthing
    version=${2#v}
    case "$version" in ''|*[!0-9.]*) exit 1;; esac
    printf '%s\n' "$version" >syncthing.version
