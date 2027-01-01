# clinfo: OpenCL platform and device query utility.
kind: manual
(?):
- arch != 'x86_64':
    (!): clinfo for AMD ROCm requires x86_64

sources:
- kind: tar
  url: github_files:Oblomov/clinfo/archive/refs/tags/3.1.26.09.26.tar.gz
  ref: e944132329c6613b686ba0fcd373b15ebb553c367a01a734af8519ddb095c01f
- kind: tar
  url: github_files:KhronosGroup/OpenCL-Headers/archive/refs/tags/v2026.12.21.tar.gz
  ref: b9772a73e67dec655af06ba7f19c6b34f6f6b67f379728b5a44cf07e39eb2184
  directory: opencl-headers

build-depends:
- core/sandbox-tools.bst
- freedesktop-sdk.bst:public-stacks/buildsystem-make.bst

depends:
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst
- freedesktop-sdk.bst:components/opencl.bst

config:
  build-commands:
  - make -j"%{max-jobs}" CFLAGS="-O2 -Iopencl-headers"
  install-commands:
  - install -Dm755 clinfo '%{install-root}%{bindir}/clinfo'
  - install -Dm644 LICENSE '%{install-root}%{datadir}/licenses/clinfo/LICENSE'
