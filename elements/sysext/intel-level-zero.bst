kind: cmake

# oneAPI Level Zero loader and headers.
# Pinned to v1.34.0 to match intel-npu-driver v1.39.1 and OpenVINO 2026.5.1.

build-depends:
- core/sandbox-tools.bst
- freedesktop-sdk.bst:public-stacks/buildsystem-cmake.bst

depends:
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst

sources:
- kind: tar
  url: github_files:oneapi-src/level-zero/archive/refs/tags/v1.34.0.tar.gz
  ref: 5856f6ff3ad465f8ea5dc7b7dc4f8b3d436d826f2751f91896d204b638fdc0d9

variables:
  strip-binaries: ''
  cmake-local: >-
    -DCMAKE_INSTALL_PREFIX=/usr
    -DCMAKE_BUILD_TYPE=Release

config:
  install-commands:
    (>):
    - install -Dm644 LICENSE '%{install-root}%{datadir}/licenses/intel-level-zero/LICENSE'
