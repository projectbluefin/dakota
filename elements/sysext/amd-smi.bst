# AMD SMI (libamd_smi.so + amd-smi Python CLI) built against mainline libdrm
# with EPYC HSMP/ESMI disabled for desktop/workstation GPUs.
kind: cmake
(?):
- arch != 'x86_64':
    (!): amd-smi for AMD ROCm requires x86_64

sources:
- kind: tar
  url: github_files:ROCm/amdsmi/archive/refs/tags/rocm-7.2.4.tar.gz
  ref: 1075067f450860313445edc97026ba430c33e93c18a9c1b1440d71a1f210d1cb
- kind: patch
  path: patches/amdsmi/0001-drop-duplicate-drm_color_ctm_3x4.patch
- kind: patch
  path: patches/amdsmi/0002-guard-goamdsmi-shim-on-esmi.patch
- kind: patch
  path: patches/amdsmi/0003-optional-esmi-wrapper-symbols.patch

build-depends:
- freedesktop-sdk.bst:public-stacks/buildsystem-cmake.bst
- freedesktop-sdk.bst:components/pkg-config.bst
- freedesktop-sdk.bst:components/python3.bst
- freedesktop-sdk.bst:components/python3-setuptools.bst
- freedesktop-sdk.bst:components/python3-wheel.bst

depends:
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst
- freedesktop-sdk.bst:extensions/mesa/libdrm.bst
- freedesktop-sdk.bst:components/python3.bst

environment:
  PKG_CONFIG_PATH: '%{libdir}/GL/default/lib/pkgconfig:%{libdir}/pkgconfig:%{datadir}/pkgconfig'
  CMAKE_PREFIX_PATH: '%{libdir}/GL/default'

variables:
  cmake-local: >-
    -DENABLE_ESMI_LIB=OFF
    -DBUILD_SHARED_LIBS=ON
    -DBUILD_CLI=ON
    -DBUILD_TESTS=OFF
    -DBUILD_EXAMPLES=OFF
    -DBUILD_RUST_WRAPPER=OFF
    -DENABLE_LDCONFIG=OFF
    -DCMAKE_INSTALL_LIBDIR=%{lib}

config:
  install-commands:
    (>):
    - install -Dm644 LICENSE '%{install-root}%{datadir}/licenses/amd-smi/LICENSE'
