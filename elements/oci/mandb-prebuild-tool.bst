# Build-time helper to pre-build deterministic man-db indexes into base OCI images.
kind: import

sources:
  - kind: local
    path: files/oci/prebuild-mandb.sh

config:
  target: /
