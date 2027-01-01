kind: cmake

# Intel NPU userspace Level Zero driver (intel/linux-npu-driver).
# Built from source with git_repo + git_module sources. The NPU compiler
# (vpux-compiler, which embeds its own LLVM+MLIR fork) is packaged separately
# in sysext/intel-npu-compiler.bst.

(?):
- arch != 'x86_64':
    (!): Intel NPU driver requires x86_64

build-depends:
- core/sandbox-tools.bst
- freedesktop-sdk.bst:public-stacks/buildsystem-cmake.bst
- gnome-build-meta.bst:freedesktop-sdk-extra.bst:components/boost.bst
- sysext/intel-level-zero.bst

depends:
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst
- freedesktop-sdk.bst:components/libdrm.bst

sources:
- kind: git_repo
  url: github:intel/linux-npu-driver.git
  track: 'v1.39.*'
  ref: v1.39.1-0-gad10c532ab076ecd89473366a8e488a2944d524b
- kind: git_module
  url: github:intel/level-zero-vpu-extensions.git
  path: third_party/level-zero-npu-extensions
  ref: ddbf8d65e2e22150e23efd383839aa80f84d4dac
- kind: git_module
  url: github:openvinotoolkit/npu_compiler_elf.git
  path: third_party/npu_compiler_elf
  ref: 5f0cf383811c2481fac8799b31bbe88d83e1562d
- kind: git_module
  url: github:google/googletest.git
  path: third_party/googletest
  ref: 063de7e9578f82b369302001269680b4b1553359
- kind: git_module
  url: github:jbeder/yaml-cpp.git
  path: third_party/yaml-cpp
  ref: f7320141120f720aecc4c32be25586e7da9eb978

variables:
  strip-binaries: ''
  # -U_FORTIFY_SOURCE: fdsdk sets =3 globally while npu-driver sets =2.
  # -Wno-error=missing-field-initializers: allows unimplemented Level Zero
  # dditable extension slots left NULL.
  cmake-local: >-
    -DENABLE_NPU_COMPILER_BUILD=OFF
    -DENABLE_NPU_TESTS=OFF
    -DCMAKE_BUILD_TYPE=Release
    -DBUILD_SHARED_LIBS=ON
    "-DCMAKE_C_FLAGS=-U_FORTIFY_SOURCE"
    "-DCMAKE_CXX_FLAGS=-U_FORTIFY_SOURCE -Wno-error=missing-field-initializers"

config:
  install-commands:
    (>):
    - install -Dm644 LICENSE.md '%{install-root}%{datadir}/licenses/intel-npu-driver/LICENSE.md'
