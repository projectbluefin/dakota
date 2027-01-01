# ROCm Common Language Runtime (HIP runtime libamdhip64.so + OpenCL ICD
# libamdocl64.so).
kind: cmake
(?):
- arch != 'x86_64':
    (!): rocm-clr for AMD ROCm requires x86_64

sources:
- kind: tar
  url: github_files:ROCm/clr/archive/refs/tags/rocm-7.2.4.tar.gz
  ref: 44f1045707101438fc3dcff9d4f0abe2453af57976bbfbf429c4dd5e29aea9b8
- kind: patch
  path: patches/rocm-clr/0001-skip-etc-os-release.patch
- kind: tar
  url: github_files:ROCm/HIP/archive/refs/tags/rocm-7.2.4.tar.gz
  ref: e32bb08af5b62575d2daefa1d10edcbac2c9f200c877c6c5b0766b76febd482b
  directory: hip
- kind: tar
  url: pypi:3c/ba/d8d168a4b54cae66eaf13d1d9197ca9349c94653815e061f79e7eed86c01/CppHeaderParser-2.7.4.tar.gz
  ref: 382b30416d95b0a5e8502b214810dcac2a56432917e2651447d3abe253e3cc42
  directory: pydeps/CppHeaderParser
- kind: tar
  url: pypi:e5/69/882ee5c9d017149285cab114ebeab373308ef0f874fcdac9beb90e0ac4da/ply-3.11.tar.gz
  ref: 00c7c1aaa88358b9c765b6d3000c6eec0ba42abca5351b095321aef446081da3
  directory: pydeps/ply

build-depends:
- freedesktop-sdk.bst:public-stacks/buildsystem-cmake.bst
- freedesktop-sdk.bst:components/pkg-config.bst
- freedesktop-sdk.bst:components/python3.bst
- freedesktop-sdk.bst:components/perl.bst
- freedesktop-sdk.bst:components/opencl.bst
- freedesktop-sdk.bst:components/libglvnd.bst
- freedesktop-sdk.bst:components/mesa-headers.bst
- sysext/rocm-llvm.bst

depends:
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst
- freedesktop-sdk.bst:extensions/mesa/libdrm.bst
- freedesktop-sdk.bst:components/elfutils.bst
- gnome-build-meta.bst:freedesktop-sdk-extra.bst:components/numactl.bst
- sysext/hsa-rocr.bst
- sysext/rocm-comgr.bst
- sysext/rocm-device-libs.bst

environment:
  PKG_CONFIG_PATH: '%{libdir}/GL/default/lib/pkgconfig:%{libdir}/pkgconfig:%{datadir}/pkgconfig'
  CMAKE_PREFIX_PATH: '/usr/lib/rocm-llvm:%{libdir}/GL/default:/usr'
  LIBRARY_PATH: '%{libdir}/GL/default/lib'
  PATH: '/usr/lib/rocm-llvm/bin:/usr/bin:/bin'
  PYTHONPATH: '%{build-root}/pydeps/CppHeaderParser:%{build-root}/pydeps/ply'
  CFLAGS: '-O2 -DNDEBUG -g0'
  CXXFLAGS: '-O2 -DNDEBUG -g0'

variables:
  cmake-local: >-
    -DCMAKE_BUILD_TYPE=Release
    -DCMAKE_INSTALL_PREFIX=/usr
    -DCMAKE_INSTALL_LIBDIR=%{lib}
    -DCLR_BUILD_HIP=ON
    -DCLR_BUILD_OCL=ON
    -DHIP_COMMON_DIR=%{build-root}/hip
    -DHIP_PLATFORM=amd
    -D__HIP_ENABLE_PCH=OFF
    -DHIP_ENABLE_ROCPROFILER_REGISTER=OFF
    -DBUILD_SHARED_LIBS=ON
    -DCMAKE_SHARED_LINKER_FLAGS="-L%{libdir}/GL/default/lib -Wl,-rpath-link,%{libdir}/GL/default/lib"

config:
  install-commands:
    (>):
    - |
      if [ -f LICENSE.md ]; then
        install -Dm644 LICENSE.md '%{install-root}%{datadir}/licenses/rocm-clr/LICENSE.md'
      fi
