# LACT (Linux AMDGPU Controller): headless daemon + CLI (GUI stays a Flathub
# Flatpak). Built without GTK4/libadwaita or the nvidia feature; systemd unit,
# polkit policy and /etc config live in sysext/amd-rocm-host.bst.
kind: manual
(?):
- arch != 'x86_64':
    (!): LACT for AMD ROCm requires x86_64

(@): include/lact-cargo.yml

sources:
  (<):
  - kind: tar
    url: github_files:ilya-zlobintsev/LACT/archive/refs/tags/v0.10.2.tar.gz
    ref: 42f25c62e78d68437757c7e4df62e146abbaa5587fdfb92c8207cd9f43461f76

build-depends:
- freedesktop-sdk.bst:components/rust.bst
- freedesktop-sdk.bst:public-stacks/buildsystem-make.bst
- freedesktop-sdk.bst:components/pkg-config.bst
- freedesktop-sdk.bst:components/llvm.bst

depends:
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst
- freedesktop-sdk.bst:extensions/mesa/libdrm.bst
- freedesktop-sdk.bst:components/hwdata.bst

environment:
  PKG_CONFIG_PATH: '%{libdir}/GL/default/lib/pkgconfig:%{libdir}/pkgconfig:%{datadir}/pkgconfig'
  LIBRARY_PATH: '%{libdir}/GL/default/lib'
  RUSTFLAGS: '-L native=%{libdir}/GL/default/lib'

config:
  build-commands:
  - cargo build -p lact --release --frozen --offline --no-default-features
  install-commands:
  - install -Dm755 target/release/lact '%{install-root}%{bindir}/lact'
  - install -Dm644 LICENSE '%{install-root}%{datadir}/licenses/lact/LICENSE'
