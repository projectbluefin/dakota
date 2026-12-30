# nvtop 4.0.0 live GPU process and VRAM monitor for NVIDIA DGX.
kind: manual
(?):
- arch != 'x86_64':
    (!): nvtop for NVIDIA DGX requires x86_64
build-depends:
- core/sandbox-tools.bst
- freedesktop-sdk.bst:public-stacks/buildsystem-cmake.bst
- freedesktop-sdk.bst:components/ninja.bst
- freedesktop-sdk.bst:bootstrap/ncurses.bst
- freedesktop-sdk.bst:components/libdrm.bst
- freedesktop-sdk.bst:components/systemd-libs.bst
sources:
- kind: tar
  url: https://github.com/Syllo/nvtop/archive/refs/tags/4.0.0.tar.gz
  ref: 768d0f8f0d60c01cff8bdc78d5913f3be2e0fb0ecaa65aab7386307d8def3bff
variables:
  strip-binaries: ''
config:
  build-commands:
  - |
    cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release \
      -DCMAKE_INSTALL_PREFIX=/usr \
      -DNVIDIA_SUPPORT=ON -DAMDGPU_SUPPORT=OFF -DINTEL_SUPPORT=ON \
      -DNVTOP_BUILD_AGGREGATOR=OFF -DBUILD_TESTING=OFF
    cmake --build build --parallel "%{max-jobs}"
  install-commands:
  - |
    set -euo pipefail
    install -sDm755 build/src/nvtop "%{install-root}/usr/bin/nvtop"
    install -Dm644 COPYING "%{install-root}/usr/share/licenses/nvtop/COPYING"
