# libuv backs the cowsql/raft stack linked by incusd.
kind: cmake

build-depends:
- freedesktop-sdk.bst:public-stacks/buildsystem-cmake.bst

depends:
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst

variables:
  cmake-local: >-
    -DCMAKE_BUILD_TYPE=Release
    -DBUILD_SHARED_LIBS=ON
    -DLIBUV_BUILD_TESTS=OFF
    -DLIBUV_BUILD_BENCH=OFF

public:
  bst:
    split-rules:
      devel:
        (>):
        - '%{libdir}/libuv.so'

config:
  install-commands:
    (>):
    - install -Dm644 LICENSE "%{install-root}%{datadir}/licenses/libuv/LICENSE"

sources:
- kind: git_repo
  url: github:libuv/libuv.git
  track: v*
  exclude:
  - '*rc*'
  ref: v1.53.0-0-g840404ce8ba7cc0204be52389a6cfff9f2c90fb6
