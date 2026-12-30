# ROCm Runtime (ROCR-Runtime + merged libhsakmt thunk interface).
kind: cmake
(?):
- arch != 'x86_64':
    (!): hsa-rocr for AMD ROCm requires x86_64

sources:
- kind: tar
  url: github_files:ROCm/ROCR-Runtime/archive/refs/tags/rocm-7.2.4.tar.gz
  ref: 60532cd86edce5a603aa18df406ec1f5a3d18f0663d79b3b7822ff721c5a04ec
- kind: patch
  path: patches/hsa-rocr/0001-rocm-device-lib-path.patch

build-depends:
- freedesktop-sdk.bst:public-stacks/buildsystem-cmake.bst
- freedesktop-sdk.bst:components/pkg-config.bst
- freedesktop-sdk.bst:components/vim.bst
- sysext/rocm-llvm.bst
- sysext/rocm-device-libs.bst

depends:
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst
- freedesktop-sdk.bst:components/elfutils.bst
- freedesktop-sdk.bst:extensions/mesa/libdrm.bst
- gnome-build-meta.bst:freedesktop-sdk-extra.bst:components/numactl.bst

environment:
  PKG_CONFIG_PATH: '%{libdir}/GL/default/lib/pkgconfig:%{libdir}/pkgconfig:%{datadir}/pkgconfig'
  CMAKE_PREFIX_PATH: '/usr/lib/rocm-llvm:%{libdir}/GL/default'
  LIBRARY_PATH: '%{libdir}/GL/default/lib'
  DEVICE_LIB_PATH: '%{libdir}/amdgcn/bitcode'

variables:
  cmake-local: >-
    -DCMAKE_BUILD_TYPE=Release
    -DCMAKE_INSTALL_PREFIX=/usr
    -DCMAKE_INSTALL_LIBDIR=%{lib}
    -DBUILD_SHARED_LIBS=ON
    -DPC_SAMPLING_SUPPORT=ON
    -DCMAKE_SHARED_LINKER_FLAGS="-L%{libdir}/GL/default/lib -Wl,-rpath-link,%{libdir}/GL/default/lib"

config:
  install-commands:
    (>):
    - |
      if [ -f LICENSE.txt ]; then
        install -Dm644 LICENSE.txt '%{install-root}%{datadir}/licenses/hsa-rocr/LICENSE.txt'
      fi
