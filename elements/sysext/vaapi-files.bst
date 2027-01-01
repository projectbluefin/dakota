# Do not bring Mesa, GStreamer or the rest of the VA-API runtime into the DDI.
kind: filter
build-depends:
- bluefin-nvidia/nvidia-vaapi-driver.bst
config:
  include-orphans: true
  exclude: [debug, devel]
