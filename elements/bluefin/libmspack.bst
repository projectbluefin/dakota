kind: autotools
description: |
  Microsoft compression formats library. evolution-ews uses it to unpack
  Exchange offline address books (OAB), as Fedora's evolution-ews-core does.

sources:
- kind: git_repo
  url: github:kyz/libmspack.git
  track: 'v[0-9]*alpha'
  ref: v0.12alpha-0-g6bb29c71d689e30a6f9c2ab9a84db8bb3877830b

build-depends:
- freedesktop-sdk.bst:public-stacks/buildsystem-autotools.bst

depends:
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst

variables:
  # The repository also carries cabextract and test tooling; the library
  # and its pkg-config file live in this subdirectory.
  command-subdir: libmspack
  conf-local: >-
    --disable-static

config:
  install-commands:
    (>):
    - install -Dm644 COPYING.LIB "%{install-root}%{datadir}/licenses/libmspack/COPYING.LIB"

public:
  bst:
    split-rules:
      devel:
        (>):
        - '%{libdir}/libmspack.so'
