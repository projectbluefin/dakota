kind: cmake

sources:
- kind: git_repo
  url: github:rime/librime.git
  track: '[0-9]*'
  ref: 1.19.2-0-g4e056fe1ee3bf55b92c53835f661919c499e98c2
- kind: git_repo
  url: github:hchunhui/librime-lua.git
  track: 'master'
  ref: lua-dev-build-17-242-g1e4707c3eeddfbdc199b75f548bb494c477dd155
  directory: plugins/lua
# librime 1.18 requires the pinned spdlog submodule for static logging.
# This is a submodule pin, so it moves with librime rather than being tracked.
- kind: git_repo
  url: github:gabime/spdlog.git
  ref: 79524ddd08a4ec981b7fea76afd08ee05f83755d
  directory: deps/spdlog

build-depends:
- freedesktop-sdk.bst:public-stacks/buildsystem-cmake.bst
- bluefin/boost.bst
- freedesktop-sdk.bst:components/xorg-proto-xorgproto.bst
- freedesktop-sdk.bst:components/lua.bst
- freedesktop-sdk.bst:components/sed.bst

depends:
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst
- bluefin/glog.bst
- bluefin/leveldb.bst
- bluefin/marisa-trie.bst
- bluefin/yaml-cpp.bst
- bluefin/opencc.bst

variables:
  cmake-local: >-
    -DBUILD_TEST=OFF
    -DBUILD_DATA=OFF
    -DENABLE_TIMESTAMP=OFF
    -DBUILD_MERGED_PLUGINS=ON

environment:
  PKG_CONFIG_PATH: '%{build-root}/pkgconfig'

config:
  configure-commands:
    (<):
    # The SDK Lua pkg-config file includes its installation staging prefix.
    - mkdir -p pkgconfig
    - sed 's|/buildstream-install||g' %{libdir}/pkgconfig/lua.pc > pkgconfig/lua.pc
  install-commands:
    (>):
    - install -Dm644 LICENSE %{install-root}%{datadir}/licenses/librime/LICENSE
    - install -Dm644 plugins/lua/LICENSE %{install-root}%{datadir}/licenses/librime-lua/LICENSE
    # The SDK provides static Lua; its header contains the full MIT notice.
    - install -Dm644 %{includedir}/lua.h %{install-root}%{datadir}/licenses/lua/lua.h
    - install -Dm644 deps/spdlog/LICENSE %{install-root}%{datadir}/licenses/spdlog/LICENSE
