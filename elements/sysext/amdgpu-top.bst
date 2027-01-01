# amdgpu_top: lean TUI + JSON GPU telemetry tool (GUI/egui disabled).
kind: manual
(?):
- arch != 'x86_64':
    (!): amdgpu_top for AMD ROCm requires x86_64

(@): include/amdgpu-top-cargo.yml

sources:
  (<):
  - kind: tar
    url: github_files:Umio-Yasuno/amdgpu_top/archive/refs/tags/v0.11.5.tar.gz
    ref: e511ed15a6e0f3ea72321dfc97145ffb85999b37b6b304e9795978945f3f04cd

build-depends:
- freedesktop-sdk.bst:components/rust.bst
- freedesktop-sdk.bst:public-stacks/buildsystem-make.bst
- freedesktop-sdk.bst:components/pkg-config.bst

depends:
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst
- freedesktop-sdk.bst:extensions/mesa/libdrm.bst

environment:
  PKG_CONFIG_PATH: '%{libdir}/GL/default/lib/pkgconfig:%{libdir}/pkgconfig:%{datadir}/pkgconfig'
  LIBRARY_PATH: '%{libdir}/GL/default/lib'
  RUSTFLAGS: '-L native=%{libdir}/GL/default/lib'

config:
  build-commands:
  - cargo build --release --frozen --offline --no-default-features --features="libdrm_link,tui,json"
  install-commands:
  - install -Dm755 target/release/amdgpu_top '%{install-root}%{bindir}/amdgpu_top'
  - install -Dm644 LICENSE '%{install-root}%{datadir}/licenses/amdgpu_top/LICENSE'
