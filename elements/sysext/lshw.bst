# lshw (runtime dependency of DCGM) split out from sysext/dcgm.bst so DCGM
# version bumps do not stage GCC/Make or recompile lshw.
kind: manual
(?):
- arch != 'x86_64':
    (!): lshw for NVIDIA DGX requires x86_64
build-depends:
- core/sandbox-tools.bst
- freedesktop-sdk.bst:public-stacks/buildsystem-make.bst
sources:
- kind: tar
  url: https://github.com/lyonel/lshw/archive/refs/tags/T.00.07.tar.gz
  ref: 761b7701533dbf92d46ed3a1066473939d50e303e8d454d6de346d2923142cea
  directory: lshw
- kind: patch
  path: patches/lshw/0001-remove-qualified-strip-declaration.patch
variables:
  strip-binaries: ''
config:
  build-commands:
  - |
    make -C lshw -j"%{max-jobs}" lshw CXX=g++ \
      CXXFLAGS='-O2 -g -include cstring -include cstdlib -include cstdio -include climits -Wno-write-strings' \
      LDFLAGS=-s
  install-commands:
  - |
    set -euo pipefail
    root='%{install-root}'
    install -Dm755 lshw/lshw "$root/usr/bin/lshw"
    install -Dm644 lshw/COPYING "$root/usr/share/licenses/lshw/COPYING"
