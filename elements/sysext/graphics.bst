# Build-only inputs for two deployment-owned DDIs and their OS integration.
# Never depend on this whole artifact at runtime or include it in the catalog.
kind: manual
(?):
- arch != 'x86_64' or sysext_test == 'off':
    (!): Select an x86_64 sysext-test kernel for the graphics inputs
sources:
- kind: local
  path: files/sysext-catalog/graphics.py
build-depends:
- core/sandbox-tools.bst
- freedesktop-sdk.bst:components/python3.bst
- freedesktop-sdk.bst:components/kmod.bst
- filename: sysext/driver-files.bst
  config:
    location: /driver
- filename: sysext/vaapi-files.bst
  config:
    location: /driver
- filename: sysext/device-files.bst
  config:
    location: /driver
- filename: bluefin-nvidia/nvidia-modprobe-config.bst
  config:
    location: /config
- filename: oci/layers/bluefin-nvidia-boot.bst
  config:
    location: /native-boot
variables:
  (@): include/sysext-variables.yml
  strip-binaries: ''
config:
  install-commands:
  - python3 -B graphics.py /driver /config /native-boot "%{install-root}" "%{sysext-level}"
