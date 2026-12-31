# ROCm Code Object Manager (libamd_comgr.so), statically linking the isolated
# rocm-llvm archives with -Wl,--exclude-libs,ALL so host apps (Blender, Mesa,
# PyTorch) never hit LLVM cl::opt symbol collisions.
kind: cmake
(?):
- arch != 'x86_64':
    (!): rocm-comgr for AMD ROCm requires x86_64

sources:
- kind: git_repo
  url: github:ROCm/llvm-project.git
  track: rocm-7.2.*
  ref: rocm-7.2.4-0-gf58b06dce1f9c15707c5f808fd002e18c2accf7e

build-depends:
- freedesktop-sdk.bst:public-stacks/buildsystem-cmake.bst
- freedesktop-sdk.bst:components/python3.bst
- sysext/rocm-llvm.bst
- sysext/rocm-device-libs.bst

depends:
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst
- freedesktop-sdk.bst:components/zlib.bst
- freedesktop-sdk.bst:components/zstd.bst

environment:
  CFLAGS: '-O2 -DNDEBUG -g0'
  CXXFLAGS: '-O2 -DNDEBUG -g0'

variables:
  cmake-local: >-
    -S amd/comgr
    -DCMAKE_BUILD_TYPE=Release
    -DCMAKE_INSTALL_PREFIX=/usr
    -DCMAKE_INSTALL_LIBDIR=%{lib}
    -DCMAKE_PREFIX_PATH="/usr/lib/rocm-llvm;/usr"
    -DCOMGR_DISABLE_SPIRV=ON
    -DCOMGR_BUILD_SHARED_LIBS=ON
    -DBUILD_TESTING=OFF
    -DCMAKE_SHARED_LINKER_FLAGS="-Wl,--exclude-libs,ALL"

config:
  install-commands:
    (>):
    - |
      if [ -f amd/comgr/LICENSE.txt ]; then
        install -Dm644 amd/comgr/LICENSE.txt '%{install-root}%{datadir}/licenses/rocm-comgr/LICENSE.txt'
      fi
