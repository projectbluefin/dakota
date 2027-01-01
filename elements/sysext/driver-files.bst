# Exclude the driver's runtime dependencies. Modules come from the same
# checked boot layer as the native edition, not from this userspace tree.
kind: filter
build-depends:
- bluefin-nvidia/nvidia-drivers.bst
config:
  include-orphans: true
  exclude: [kernel-modules, debug, devel]
