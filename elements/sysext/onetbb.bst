kind: cmake

# oneAPI Threading Building Blocks (oneTBB) runtime backend used by OpenVINO.

build-depends:
- core/sandbox-tools.bst
- freedesktop-sdk.bst:public-stacks/buildsystem-cmake.bst

depends:
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst

sources:
- kind: tar
  url: github_files:oneapi-src/oneTBB/archive/refs/tags/v2023.2.0.tar.gz
  ref: 80cb62e62defeee67ea1885a6f72d97ac81404f8fde9cded62fb51524808a30c

variables:
  strip-binaries: ''
  cmake-local: >-
    -DCMAKE_BUILD_TYPE=Release
    -DBUILD_SHARED_LIBS=ON
    -DTBB_TEST=OFF
    -DTBB_EXAMPLES=OFF
    -DTBB_STRICT=OFF

config:
  install-commands:
    (>):
    - install -Dm644 LICENSE.txt '%{install-root}%{datadir}/licenses/onetbb/LICENSE.txt'
