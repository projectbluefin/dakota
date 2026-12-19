# The OS supplies the runtime, systemd and its shared libraries.
kind: filter
build-depends:
- bluefin/syncthing.bst
config:
  include-orphans: true
  exclude:
  - debug
