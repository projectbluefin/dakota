# Build-only stripped ROCm LLVM (AMDGPU;X86, clang;lld, static libs).
# Installed under /usr/lib/rocm-llvm and never copied into the amd-rocm DDI so
# it cannot collide with freedesktop-sdk's system LLVM or bloat the sysext.
# Debug info (-g0) and parallel links (1) are capped to fit cleanly inside
# CI/BuildGrid memory limits.
kind: cmake
(?):
- arch != 'x86_64':
    (!): rocm-llvm for AMD ROCm requires x86_64

sources:
- kind: git_repo
  url: github:ROCm/llvm-project.git
  track: rocm-7.2.*
  ref: rocm-7.2.4-0-gf58b06dce1f9c15707c5f808fd002e18c2accf7e

build-depends:
- freedesktop-sdk.bst:public-stacks/buildsystem-cmake.bst
- freedesktop-sdk.bst:components/python3.bst
- freedesktop-sdk.bst:components/perl.bst

depends:
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst
- freedesktop-sdk.bst:components/zlib.bst
- freedesktop-sdk.bst:components/zstd.bst

environment:
  CFLAGS: '-O2 -DNDEBUG -g0'
  CXXFLAGS: '-O2 -DNDEBUG -g0'

variables:
  cmake-local: >-
    -S llvm
    -DCMAKE_BUILD_TYPE=Release
    -DCMAKE_C_FLAGS="-O2 -DNDEBUG -g0"
    -DCMAKE_CXX_FLAGS="-O2 -DNDEBUG -g0"
    -DCMAKE_INSTALL_PREFIX=/usr/lib/rocm-llvm
    -DLLVM_ENABLE_PROJECTS="clang;lld"
    -DLLVM_TARGETS_TO_BUILD="AMDGPU;X86"
    -DLLVM_PARALLEL_LINK_JOBS=1
    -DBUILD_SHARED_LIBS=OFF
    -DLLVM_BUILD_LLVM_DYLIB=OFF
    -DLLVM_LINK_LLVM_DYLIB=OFF
    -DLLVM_BUILD_UTILS=OFF
    -DLLVM_ENABLE_ASSERTIONS=OFF
    -DLLVM_ENABLE_RTTI=ON
    -DLLVM_ENABLE_PIC=ON
    -DLLVM_INCLUDE_TESTS=OFF
    -DLLVM_INCLUDE_EXAMPLES=OFF
    -DLLVM_INCLUDE_BENCHMARKS=OFF
    -DLLVM_INCLUDE_DOCS=OFF
    -DCLANG_INCLUDE_TESTS=OFF
    -DCLANG_INCLUDE_DOCS=OFF
    -DCLANG_ENABLE_STATIC_ANALYZER=OFF
    -DCLANG_ENABLE_ARCMT=OFF
    -DLLVM_ENABLE_ZLIB=ON
    -DLLVM_ENABLE_ZSTD=ON
    -DLLVM_ENABLE_TERMINFO=OFF
    -DLLVM_ENABLE_LIBEDIT=OFF
    -DLLVM_ENABLE_LIBXML2=OFF
  strip-binaries: ''
