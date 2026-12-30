# ROCm AMDGCN device bitcode libraries (amd/device-libs), built with the
# isolated rocm-llvm toolchain and installed to /usr/lib/amdgcn/bitcode/.
kind: cmake
(?):
- arch != 'x86_64':
    (!): rocm-device-libs for AMD ROCm requires x86_64

sources:
- kind: git_repo
  url: github:ROCm/llvm-project.git
  track: rocm-7.2.*
  ref: rocm-7.2.4-0-gf58b06dce1f9c15707c5f808fd002e18c2accf7e

build-depends:
- freedesktop-sdk.bst:public-stacks/buildsystem-cmake.bst
- sysext/rocm-llvm.bst

depends:
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst

variables:
  cmake-local: >-
    -S amd/device-libs
    -DCMAKE_BUILD_TYPE=Release
    -DCMAKE_INSTALL_PREFIX=/usr
    -DCMAKE_PREFIX_PATH=/usr/lib/rocm-llvm
    -DBUILD_TESTING=OFF
    -DCMAKE_INSTALL_LIBDIR=%{lib}

config:
  install-commands:
    (>):
    - |
      if [ -f amd/device-libs/LICENSE.TXT ]; then
        install -Dm644 amd/device-libs/LICENSE.TXT '%{install-root}%{datadir}/licenses/rocm-device-libs/LICENSE.TXT'
      fi
