# The NUMA library that ROCm and the Developer Tools commands both link. Only
# the library: numactl and the other commands stay in Developer Tools.
kind: manual
build-depends:
- core/sandbox-tools.bst
- gnome-build-meta.bst:freedesktop-sdk-extra.bst:components/numactl.bst
runtime-depends:
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst
variables:
  strip-binaries: ''
config:
  install-commands:
  - |
    root='%{install-root}'
    cd /
    mkdir -p "$root"
    cp -a --parents "%{libdir}"/libnuma.so.1* usr/share/licenses/freedesktop-sdk-extra/numactl "$root/"
